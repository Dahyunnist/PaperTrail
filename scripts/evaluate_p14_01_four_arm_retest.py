"""Run a budget-capped four-arm live retest of frozen synthetic P14-01."""

from __future__ import annotations

import hashlib
import json
import os
import argparse
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from papertrail import qa  # noqa: E402
from papertrail.local_llm import _max_request_cost  # noqa: E402
from papertrail.s1_index import index_selection  # noqa: E402
from scripts.evaluate_p14_full_retrieval_context import PDF_ROOT, _load_inputs  # noqa: E402
from scripts.evaluate_pt15_public_four_arm_once import (  # noqa: E402
    ARMS,
    DEFAULT_LEDGER,
    PROJECT_CAP_USD,
    _json,
    _ledger_snapshot,
    _preflight,
    _sha,
)
from dotenv import load_dotenv  # noqa: E402

RESERVE_USD = 0.20
MODEL = "deepseek-flash"
OUTPUT = ROOT / "reports/p14-01-four-arm-dense-fix-live-2026-12-03.json"


def run(output: Path = OUTPUT, arm_names: tuple[str, ...] | None = None) -> dict:
    load_dotenv(ROOT / ".env", override=False)
    selected_arms = {name: ARMS[name] for name in (arm_names or tuple(ARMS))}
    if not selected_arms or len(selected_arms) != len(arm_names or tuple(ARMS)):
        raise ValueError("arm selection must be nonempty and unique")
    if not output.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("output must stay inside repository")

    ledger_before = _json(DEFAULT_LEDGER)
    current_spend = float(ledger_before["spent_upper_bound_usd"])
    cap = min(PROJECT_CAP_USD, float(ledger_before["cap_usd"]))
    if output.exists():
        report = json.loads(output.read_text(encoding="utf-8"))
        if (report.get("artifact_type") != "p14_01_four_arm_live_retest"
                or report.get("case_id") != "P14-01"
                or report.get("manifest_sha256") != _load_inputs()[2]
                or report.get("budget", {}).get("project_cap_usd") != cap):
            raise ValueError("existing report does not match this frozen evaluation")
        start = float(report["budget"]["spent_before_usd"])
        for name, row in report.get("arms", {}).items():
            if row.get("status") == "request_error" and (
                    int(row.get("request_count", 0)) != 0
                    or float(row.get("cost_upper_bound_usd", 0)) != 0):
                raise RuntimeError(f"arm {name} may have incurred charges; refusing automatic retry")
    else:
        start = current_spend
        report = None
    remaining_reserve = round(RESERVE_USD - (current_spend - start), 8)
    if remaining_reserve <= 0 or start + RESERVE_USD > cap:
        raise RuntimeError("four-arm reserve exceeds remaining project budget")

    manifest, rows, manifest_sha, gold_sha = _load_inputs()
    case = next(row for row in rows if row["id"] == "P14-01")
    if case.get("abstain") is not False or len(case.get("evidence", [])) != 3:
        raise ValueError("frozen P14-01 contract changed")
    source_hashes = manifest["documents"]
    for filename, digest in source_hashes.items():
        if _sha((PDF_ROOT / filename).read_bytes()) != digest:
            raise ValueError(f"synthetic PDF hash mismatch: {filename}")

    preflight = _preflight(DEFAULT_LEDGER, remaining_reserve)
    if preflight.get("status") != "preflight_passed" or not preflight.get("models_ok"):
        raise RuntimeError("fresh provider preflight failed")

    os.environ["PAPERTRAIL_LLM_PROVIDER"] = "openai-compatible"
    os.environ["PAPERTRAIL_LLM_MODEL"] = MODEL
    os.environ["PAPERTRAIL_LLM_BUDGET_FILE"] = str(DEFAULT_LEDGER)
    os.environ["PAPERTRAIL_LLM_BUDGET_USD"] = str(min(cap, start + RESERVE_USD))

    if report is None:
        report = {
        "schema_version": 1,
        "artifact_type": "p14_01_four_arm_live_retest",
        "status": "running",
        "synthetic_only": True,
        "private_documents_included": False,
        "gold_sent_to_provider": False,
        "model": MODEL,
        "case_id": "P14-01",
        "case_count": 1,
        "arms_selected": list(selected_arms),
        "accuracy_assessment": {
            "independent_semantic_scoring": False,
            "gold_answer_sent_to_provider": False,
            "model_reported_completeness_is_not_accuracy": True,
        },
        "manifest_sha256": manifest_sha,
        "gold_sha256_local_only": gold_sha,
        "source_pdf_sha256": source_hashes,
        "arms": {},
        "budget": {
            "project_cap_usd": cap,
            "spent_before_usd": start,
            "run_reserve_usd": RESERVE_USD,
            "provider_balance_usd": preflight["provider_balance_usd"],
            "preflight_at_utc": preflight["checked_at_utc"],
            "provider_preflight_count": 1,
            "latest_provider_balance_usd": preflight["provider_balance_usd"],
            "latest_provider_preflight_at_utc": preflight["checked_at_utc"],
            "request_upper_bound_usd_at_2400_chars": _max_request_cost(2400),
        },
        "interpretation": "One frozen synthetic bad case; diagnostic only, not a general accuracy estimate.",
        }
    else:
        report["budget"]["provider_preflight_count"] = int(
            report["budget"].get("provider_preflight_count", 1)) + 1
        report["budget"]["latest_provider_balance_usd"] = preflight["provider_balance_usd"]
        report["budget"]["latest_provider_preflight_at_utc"] = preflight["checked_at_utc"]

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    expected_pages = {(row["sha256"], int(row["pdf_page"])) for row in case["evidence"]}
    try:
        with tempfile.TemporaryDirectory(prefix="papertrail-p14-01-live-", dir=ROOT / ".tmp") as temp_name:
            temp = Path(temp_name)
            source_config = temp / "sources.yaml"
            source_config.write_text(
                "roots:\n  - id: p13-synthetic\n    path: " + json.dumps(str(PDF_ROOT)) + "\n",
                encoding="utf-8",
            )
            selection_path = temp / "selection.jsonl"
            selection = [
                {"root_id": "p13-synthetic", "file_name": name, "relative_path": name,
                 "sha256": digest, "kind": "pdf", "source_type": "original_pdf"}
                for name, digest in sorted(source_hashes.items())
            ]
            selection_path.write_text(
                "".join(json.dumps(item) + "\n" for item in selection), encoding="utf-8")
            database = temp / "p14-01.sqlite3"
            index_selection(database, source_config, selection_path)

            for arm_name, (search_mode, reflect_enabled) in selected_arms.items():
                previous = report["arms"].get(arm_name)
                if previous and previous.get("status") != "request_error":
                    continue
                before = _ledger_snapshot(DEFAULT_LEDGER)
                started = time.perf_counter()
                row: dict = {"status": "request_error"}
                try:
                    result = qa.ask(database, case["question"], conversation_id=f"p14-01-{uuid.uuid4()}",
                                    limit=8, mode=search_mode, generate=True,
                                    reflect_enabled=reflect_enabled)
                    claims = result.get("claims", [])
                    cited_pages = {
                        (claim.get("evidence", {}).get("sha256"),
                         int(claim.get("evidence", {}).get("pdf_page") or 0))
                        for claim in claims
                    }
                    row = {
                        "status": result.get("status"),
                        "completion_state": result.get("completion_state"),
                        "answered": bool(claims),
                        "correct_refusal": not bool(claims) and result.get("completion_state") in {"refused", "no_evidence"},
                        "model_reported_complete": result.get("coverage_complete"),
                        "claim_count": len(claims),
                        "all_claims_supported": bool(claims) and all(
                            claim.get("support") == "supported" for claim in claims),
                        "expected_source_pages_cited": len(expected_pages & cited_pages),
                        "expected_source_page_count": len(expected_pages),
                        "reflect_outcome": (result.get("reflect") or {}).get("outcome"),
                        "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                    }
                except Exception as exc:  # report only the class; never persist provider text
                    row.update({"error_type": type(exc).__name__,
                                "latency_ms": round((time.perf_counter() - started) * 1000, 2)})
                after = _ledger_snapshot(DEFAULT_LEDGER)
                row["request_count"] = after[0] - before[0]
                row["cost_upper_bound_usd"] = round(after[1] - before[1], 8)
                report["arms"][arm_name] = row
                report["budget"]["spent_after_usd"] = after[1]
                report["budget"]["run_cost_upper_bound_usd"] = round(after[1] - start, 8)
                output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if row.get("status") == "request_error":
                    report["status"] = "incomplete"
                    break
                if after[1] - start >= RESERVE_USD:
                    report["status"] = "incomplete_budget_stop"
                    break
        if len(report["arms"]) == len(selected_arms) and all(
                item.get("status") != "request_error" for item in report["arms"].values()):
            report["status"] = "completed"
        report["budget"]["spent_after_usd"] = _ledger_snapshot(DEFAULT_LEDGER)[1]
        report["budget"]["run_cost_upper_bound_usd"] = round(
            report["budget"]["spent_after_usd"] - start, 8)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return report
    except Exception:
        report["status"] = "incomplete"
        report["budget"]["spent_after_usd"] = _ledger_snapshot(DEFAULT_LEDGER)[1]
        report["budget"]["run_cost_upper_bound_usd"] = round(
            report["budget"]["spent_after_usd"] - start, 8)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", nargs="+", choices=list(ARMS))
    args = parser.parse_args()
    result = run(arm_names=tuple(args.arms) if args.arms else None)
    summary = {key: result[key] for key in ("status", "case_id", "model", "budget")}
    summary["arms"] = result["arms"]
    summary["report"] = str(OUTPUT)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
