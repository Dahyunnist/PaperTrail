"""Run one budget-capped four-arm generation comparison on the frozen public 15-question subset."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

from papertrail import qa
from papertrail.local_llm import _max_request_cost, provider_request_budget
from papertrail.synthetic_eval import read_deepseek_balance_usd

MANIFEST = ROOT / "evals/pt-single-person-public-dev-2026-12-03.json"
GROUPS = ("pt7", "pt8", "pt10", "pt11")
DATE = "20261023"
SELECTED_IDS = frozenset({
    "PT7-01", "PT7-02", "PT7-03", "PT7-04", "PT7-05", "PT7-06",
    "PT8-01", "PT8-02", "PT8-03", "PT8-04",
    "PT10-01", "PT10-02", "PT10-03", "PT10-04", "PT11-01",
})
ARMS = {
    "纯向量": ("vector", False),
    "BM25+BGE+RRF": ("hybrid_bge", False),
    "Rerank": ("hybrid_bge_dense_rerank", False),
    "完整Reflect": ("hybrid_bge_dense_rerank", True),
}
PROJECT_CAP_USD = 1.50
DEFAULT_LEDGER = ROOT / ".local/pt-master-usage-rebuilt-v5-20261203.json"
EVIDENCE_LIMIT = 8


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_items() -> tuple[list[dict], dict[str, str], str, dict[str, str], dict[str, str]]:
    manifest = _json(MANIFEST)
    if manifest.get("dataset_role") != "public_development_diagnostic" or manifest.get("public_license") != "CC BY 4.0":
        raise ValueError("frozen public development manifest has unexpected scope")
    if manifest.get("selected_question_count") != 15 or manifest.get("total_question_count") != 15:
        raise ValueError("frozen question count changed")
    items = []
    gold_hashes = {}
    source_manifest_hashes = {}
    source_pdf_hashes = {}
    for group in GROUPS:
        path = ROOT / "evals" / f"{group}-development-gold-{DATE}.jsonl"
        raw = path.read_bytes()
        gold_hashes[group] = _sha(raw)
        expected = manifest["public_gold_sha256_local_only"][group]
        if gold_hashes[group] != expected:
            raise ValueError(f"frozen public gold hash mismatch: {group}")
        rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
        items.extend((group, row) for row in rows if row["id"] in SELECTED_IDS)
    ids = [row["id"] for _, row in items]
    ids_sha = _sha("\n".join(sorted(ids)).encode("utf-8"))
    if len(ids) != 15 or len(set(ids)) != 15 or ids_sha != manifest["selected_question_ids_sha256"]:
        raise ValueError("frozen selected question IDs changed")
    selected_gold_sha = _sha(json.dumps(
        sorted((row for _, row in items), key=lambda row: row["id"]),
        ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8"))
    if selected_gold_sha != manifest["selected_gold_sha256_local_only"]:
        raise ValueError("frozen selected public gold hash mismatch")
    answerable = sum(not row["abstain"] for _, row in items)
    abstain = len(items) - answerable
    if (answerable, abstain) != (13, 2):
        raise ValueError("frozen answerability counts changed")
    for group in GROUPS:
        source = ROOT / "evals" / f"{group}-public-source-manifest-{DATE}.json"
        source_raw = source.read_bytes()
        source_manifest_hashes[group] = _sha(source_raw)
        if source_manifest_hashes[group] != manifest["public_source_manifest_sha256"][group]:
            raise ValueError(f"public source manifest hash mismatch: {group}")
        source_manifest = json.loads(source_raw)
        for source_row in source_manifest.get("sources", []):
            relative = Path(source_row["local_pdf"])
            pdf = (ROOT / relative).resolve()
            if ROOT.resolve() not in pdf.parents or not pdf.is_file():
                raise ValueError(f"public source PDF missing or outside the repository: {group}")
            actual = _sha_file(pdf)
            if actual != source_row.get("local_pdf_sha256"):
                raise ValueError(f"public source PDF hash mismatch: {group}")
            source_pdf_hashes[f"{group}/{relative.name}"] = actual
    return ([row | {"_group": group} for group, row in items], gold_hashes, ids_sha,
            source_manifest_hashes, source_pdf_hashes)


def _prepare_fresh_public_indexes(work_dir: Path, groups: tuple[str, ...] = GROUPS
                                  ) -> tuple[dict[str, Path], dict[str, object]]:
    """Build persistent, group-isolated indexes from manifest-hash-verified public PDFs."""
    from papertrail.retrieval import build_vector_index
    from papertrail.semantic import build_bge_index
    from papertrail.s1_index import open_database
    from scripts.evaluate_pt_public_bge_ablation import prepare_public_index

    work_dir = work_dir.resolve()
    if ROOT.resolve() not in work_dir.parents or work_dir != (ROOT / ".tmp" / work_dir.name).resolve():
        raise ValueError("PT15 index workspace must be a unique direct child of .tmp")
    if work_dir.exists():
        raise FileExistsError("PT15 index workspace already exists")
    work_dir.mkdir(parents=True, exist_ok=False)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    database_by_group: dict[str, Path] = {}
    provenance: dict[str, object] = {}
    for group in groups:
        group_dir = work_dir / group
        prepared = prepare_public_index(group_dir, groups=(group,))
        if prepared.get("selected") != 3 or prepared.get("added") != 3:
            raise RuntimeError(f"fresh public index was incomplete for {group}")
        database = group_dir / "public-development.sqlite3"
        vector_artifact = database.with_name(database.stem + ".vectors.joblib")
        bge_artifact = database.with_name(database.stem + ".bge.joblib")
        build_vector_index(database, vector_artifact)
        build_bge_index(database, bge_artifact)
        conn = open_database(database, readonly=True)
        try:
            parser_versions = sorted(row[0] for row in conn.execute(
                "SELECT DISTINCT parser_version FROM paper_versions"))
        finally:
            conn.close()
        if len(parser_versions) != 1:
            raise RuntimeError(f"fresh public index parser provenance invalid for {group}")
        database_by_group[group] = database
        provenance[group] = {
            "public_pdf_count": prepared["selected"],
            "indexed_pdf_count": prepared["added"],
            "source_manifest_sha256": prepared["source_manifest_sha256"][group],
            "sqlite_sha256": _sha_file(database),
            "vector_index_sha256": _sha_file(vector_artifact),
            "bge_index_sha256": _sha_file(bge_artifact),
            "parser_version": parser_versions[0],
        }
    return database_by_group, {
        "build_mode": "fresh_per_group_from_hash_verified_public_pdfs",
        "work_dir": work_dir.relative_to(ROOT).as_posix(),
        "groups": provenance,
    }


def _provider_models() -> bool:
    base = os.environ.get("PAPERTRAIL_OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/")
    if base != "https://api.deepseek.com":
        raise RuntimeError("provider preflight permits only api.deepseek.com")
    key_name = os.environ.get("PAPERTRAIL_OPENAI_API_KEY_ENV", "DEEPSEEK_API_KEY")
    key = os.environ.get(key_name)
    if not key:
        raise RuntimeError("provider credential unavailable")
    request = Request(base + "/models", headers={"Authorization": f"Bearer {key}"})
    with urlopen(request, timeout=10) as response:
        data = json.loads(response.read())
    return any(row.get("id") == "deepseek-flash" for row in data.get("data", []))


def _check_runtime_dependencies() -> None:
    """Fail before paid calls when this four-arm runtime lacks a required package."""
    for module_name in ("fitz", "joblib", "numpy", "sklearn", "sentence_transformers", "torch"):
        try:
            importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            missing = exc.name or module_name
            raise RuntimeError(f"required runtime dependency unavailable: {missing}") from exc


def _request_error_details(exc: Exception) -> dict[str, str | None]:
    return {"error_type": type(exc).__name__,
            "error_module": exc.name if isinstance(exc, ModuleNotFoundError) else None}


def _safe_qa_diagnostics(result: dict) -> dict:
    """Keep outcome diagnostics while excluding question, answer, and evidence text."""
    usage = result.get("usage")
    diagnostics = usage.get("_diagnostics") if isinstance(usage, dict) else None
    if not isinstance(diagnostics, dict):
        return {}
    safe: dict[str, int | bool | str] = {}
    for key in ("retrieved_pages", "screen_selected_pages", "evidence_pages",
                "reviewed_claims", "rejected_claims", "unsupported_claims"):
        value = diagnostics.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            safe[key] = value
    for key in ("coverage_complete", "generation_retry_used"):
        value = diagnostics.get(key)
        if isinstance(value, bool):
            safe[key] = value
    refusal_stages = {"exact_serial_guard", "retrieval", "evidence_organization",
                      "synthesis_or_review", "coverage_partial"}
    refusal_stage = diagnostics.get("refusal_stage")
    if isinstance(refusal_stage, str) and refusal_stage in refusal_stages:
        safe["refusal_stage"] = refusal_stage
    reflect = diagnostics.get("reflect")
    reflect_outcome = reflect.get("outcome") if isinstance(reflect, dict) else None
    if (isinstance(reflect_outcome, str)
            and reflect_outcome in {"sufficient", "insufficient", "budget_blocked", "not_run"}):
        safe["reflect_outcome"] = reflect_outcome
    for key in ("coverage_gaps", "coverage_requirements", "subquestions"):
        value = diagnostics.get(key)
        if isinstance(value, list):
            safe[key + "_count"] = len(value)
    for key in ("planning_error", "synthesis_error"):
        safe[key + "_present"] = bool(diagnostics.get(key))
    return safe


def _local_answer_record(question_id: str, arm: str, result: dict) -> dict[str, object]:
    """Keep generated text for offline scoring; never include question, gold, or source text."""
    answer = result.get("answer")
    answer_text = answer[:12000] if isinstance(answer, str) else ""
    claims = []
    raw_claims = result.get("claims")
    for claim in raw_claims[:12] if isinstance(raw_claims, list) else []:
        if not isinstance(claim, dict):
            continue
        text = claim.get("text")
        if not isinstance(text, str):
            continue
        references = claim.get("support_evidence") or [claim.get("evidence", {})]
        citations = []
        for reference in references:
            if not isinstance(reference, dict):
                continue
            sha256 = reference.get("sha256")
            page = reference.get("pdf_page")
            if isinstance(sha256, str) and len(sha256) == 64 and type(page) is int:
                citations.append({"sha256": sha256, "pdf_page": page})
        claims.append({"text": text[:4000], "citations": citations})
    return {"question_id": question_id, "arm": arm,
            "status": result.get("status"), "completion_state": result.get("completion_state"),
            "answer": answer_text, "claims": claims}


def _append_local_answer(path: Path, record: dict[str, object]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    return _sha_file(path)


def _preflight(ledger_path: Path, reserve: float) -> dict:
    ledger = _json(ledger_path)
    if ledger.get("schema_version") != 2 or ledger.get("model_calls_allowed") is not True:
        raise RuntimeError("reconciled usage ledger blocks calls")
    if ledger.get("status") not in {"reconciled", "reconciled_with_unattributed_requests"}:
        raise RuntimeError("usage ledger status is not reconciled")
    if ledger.get("unknown_cost_count") != 0 or ledger.get("unresolved_request_count", 0) != 0:
        raise RuntimeError("ledger has unknown or unresolved request costs")
    cap = min(PROJECT_CAP_USD, float(ledger["cap_usd"]))
    spent = float(ledger["spent_upper_bound_usd"])
    if reserve <= 0 or spent + reserve > cap:
        raise RuntimeError("full-run reserve exceeds remaining project cap")
    _check_runtime_dependencies()
    balance = read_deepseek_balance_usd()
    models_ok = _provider_models()
    if not models_ok:
        raise RuntimeError("provider model list does not contain deepseek-flash")
    return {"status": "preflight_passed", "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "provider_balance_usd": balance, "project_cap_usd": cap,
            "spent_before_usd": spent, "reserve_usd": reserve,
            "models_ok": models_ok, "inference_calls": 0}


def _ledger_snapshot(path: Path) -> tuple[int, float, int, int]:
    data = _json(path)
    rows = data.get("requests", [])
    return (len(rows), float(data["spent_upper_bound_usd"]),
            sum(int(row.get("prompt_tokens") or 0) for row in rows),
            sum(int(row.get("completion_tokens") or 0) for row in rows))


def _positive_request_cap(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def _classify_arm(rows: list[dict], question_count: int) -> str:
    states = {row.get("evaluation_state") for row in rows}
    if "budget_blocked" in states:
        return "budget_blocked"
    if "partial" in states:
        return "partial"
    if len(rows) == question_count and states == {"completed"}:
        return "completed"
    return "incomplete"


def _classify_question_result(completion_state: str | None, qa_status: str | None) -> str:
    if completion_state == "budget_blocked":
        return "budget_blocked"
    if completion_state == "partial" or qa_status == "generated_partial":
        return "partial"
    if completion_state in {"complete", "refused", "no_evidence", "evidence_only"}:
        return "completed"
    return "incomplete"


def _classify_run(arm_states: set[str], *, stop_reason: str | None = None,
                  incomplete: bool = False) -> str:
    if "budget_blocked" in arm_states or stop_reason == "max_provider_requests_reached":
        return "budget_blocked"
    if "partial" in arm_states:
        return "partial"
    if not incomplete and arm_states and arm_states == {"completed"}:
        return "completed"
    return "incomplete"


def _selected_run_status(arm_results: dict[str, dict], selected_names: list[str], *,
                         stop_reason: str | None = None, aborted: bool = False) -> str:
    selected = [arm_results.get(name) for name in selected_names]
    states = {arm.get("status") for arm in selected if isinstance(arm, dict)}
    incomplete = aborted or any(not isinstance(arm, dict) or not arm.get("status")
                                for arm in selected)
    return _classify_run(states, stop_reason=stop_reason, incomplete=incomplete)


def _run_budget_report(max_requests: int | None, reserved_requests: int,
                       actual_requests: int, reserved_usd: float,
                       actual_spend_usd: float) -> dict:
    return {"max_provider_requests": max_requests,
            "reserved_provider_requests": reserved_requests,
            "actual_provider_requests": actual_requests,
            "peak_cost_reserve_usd": round(reserved_usd, 8),
            "actual_spend_usd": round(actual_spend_usd, 8),
            "limit_reached": max_requests is not None and reserved_requests >= max_requests}


def _request_cap_reserve(max_requests: int | None, remaining_cap_usd: float) -> float:
    if max_requests is None:
        return round(remaining_cap_usd, 8)
    return round(max_requests * _max_request_cost(2_400), 8)


def _select_arms(requested: list[str] | None) -> dict[str, tuple[str, bool]]:
    if requested is None:
        return dict(ARMS)
    if len(requested) != len(set(requested)):
        raise ValueError("arm selection must not contain duplicates")
    return {name: ARMS[name] for name in requested}


def _resume_rows_and_pending(items: list[dict], old_rows: list[dict]) -> tuple[list[dict], list[dict]]:
    ids = [row.get("id") for row in old_rows]
    expected = [item["id"] for item in items]
    if ids != expected[:len(ids)] or len(set(ids)) != len(ids):
        raise RuntimeError("resume rows must be a unique prefix of frozen question order")
    if any(int(row.get("request_count", 0)) == 0 and row.get("status") == "request_error"
           and row.get("unresolved_usage") is not False for row in old_rows):
        raise RuntimeError("resume source has an unresolved zero-request error")
    retry_blocked = [index for index, row in enumerate(old_rows)
                     if int(row.get("request_count", 0)) == 0
                     and row.get("completion_state") == "budget_blocked"]
    if retry_blocked and retry_blocked != [len(old_rows) - 1]:
        raise RuntimeError("zero-request budget-blocked row must be the final resume row")
    preserved_rows = old_rows[:-1] if retry_blocked else old_rows
    return preserved_rows, items[len(preserved_rows):]


def _resume_pending_items(items: list[dict], old_rows: list[dict]) -> list[dict]:
    return _resume_rows_and_pending(items, old_rows)[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight-only", action="store_true")
    mode.add_argument("--plan-only", action="store_true",
                      help="print a deterministic, no-network plan and make zero provider requests")
    mode.add_argument("--execute", action="store_true")
    parser.add_argument("--max-provider-requests", type=_positive_request_cap, default=None,
                        help="hard run-level request cap; each request after the cap is blocked before transport")
    parser.add_argument("--disable-retries", action="store_true",
                        help="disable QA generation/schema repair retries for a one-shot run")
    parser.add_argument("--arms", nargs="+", choices=tuple(ARMS),
                        help="select arms for a separately budgeted run; defaults to all four")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--resume", action="store_true",
                        help="write a new continuation report; preserve prior rows and run only missing questions")
    parser.add_argument("--resume-from", type=Path,
                        help="prior budget-blocked/incomplete report to continue without repeating attempted questions")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "reports/pt15-public-four-arm-model-2026-12-03.json")
    args = parser.parse_args()
    selected_arms = _select_arms(args.arms)
    ledger_path = args.ledger if args.ledger.is_absolute() else ROOT / args.ledger
    output = args.output if args.output.is_absolute() else ROOT / args.output
    resume_from = (args.resume_from if args.resume_from is None or args.resume_from.is_absolute()
                   else ROOT / args.resume_from)
    if args.resume != (args.resume_from is not None):
        raise ValueError("--resume and --resume-from must be used together")
    if not ledger_path.is_file():
        raise FileNotFoundError("reconciled local usage ledger missing")
    if args.execute and output.exists():
        raise FileExistsError("refusing to overwrite a prior one-time evaluation report")
    if args.resume and (not (args.execute or args.preflight_only or args.plan_only) or output.exists()
                        or not resume_from.is_file()):
        raise ValueError("--resume requires a preflight/execute mode, new output path, and existing --resume-from report")

    if load_dotenv:
        load_dotenv(ROOT / ".env", override=False)
    items, gold_hashes, ids_sha, source_manifest_hashes, source_pdf_hashes = _load_items()
    ledger = _json(ledger_path)
    spent = float(ledger["spent_upper_bound_usd"])
    cap = min(PROJECT_CAP_USD, float(ledger["cap_usd"]))
    remaining = round(cap - spent, 8)
    # Preserve legacy full-remaining-cap reservation unless a run-level request cap is set.
    reserve = _request_cap_reserve(args.max_provider_requests, remaining)
    index_code = ("scripts/evaluate_pt_public_bge_ablation.py", "papertrail/s1_index.py",
                  "papertrail/retrieval.py", "papertrail/semantic.py", "papertrail/access.py",
                  "papertrail/acl_sql.py")
    plan = {"dataset_manifest_sha256": _sha(MANIFEST.read_bytes()),
            "runner_sha256": _sha(Path(__file__).read_bytes()),
            "qa_sha256": _sha((ROOT / "papertrail/qa.py").read_bytes()),
            "provider_client_sha256": _sha((ROOT / "papertrail/local_llm.py").read_bytes()),
            "question_ids_sha256": ids_sha, "public_gold_sha256": gold_hashes,
            "public_source_manifest_sha256": source_manifest_hashes,
            "public_pdf_sha256": source_pdf_hashes,
            "index_builder_code_sha256": {relative: _sha((ROOT / relative).read_bytes())
                                           for relative in index_code},
            "index_strategy": "fresh group-isolated indexes rebuilt from hash-verified public PDFs; persistent under .tmp",
            "question_count": len(items), "answerable": 13, "expected_refusal": 2,
            "evidence_limit": EVIDENCE_LIMIT,
            "arms": selected_arms, "model": "deepseek-flash", "ledger_sha256": _sha(ledger_path.read_bytes()),
            "reserve_usd": reserve, "project_cap_usd": cap,
            "max_provider_requests": args.max_provider_requests,
            "disable_retries": args.disable_retries,
            "resume_source_sha256": _sha(resume_from.read_bytes()) if args.resume else None,
            "max_request_cost_usd": round(_max_request_cost(2400), 8),
            "gold_sent_to_provider": False, "private_documents_included": False}
    plan_sha = _sha(json.dumps(plan, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":")).encode("utf-8"))
    if args.plan_only:
        if args.resume:
            prior = _json(resume_from)
            if prior.get("status") not in {"incomplete", "budget_blocked", "partial"}:
                raise RuntimeError("resume source must be incomplete, partial, or budget-blocked")
            if (prior.get("dataset_manifest_sha256") != plan["dataset_manifest_sha256"]
                    or prior.get("question_ids_sha256") != ids_sha
                    or prior.get("public_gold_sha256") != gold_hashes
                    or prior.get("question_count") != len(items)
                    or prior.get("arms") is None):
                raise RuntimeError("resume report does not match the frozen dataset")
            for arm in prior["arms"].values():
                _resume_pending_items(items, arm.get("question_results", []))
        print(json.dumps({"status": "plan_ready_no_network", "plan": plan,
                          "plan_sha256": plan_sha, "inference_calls": 0}, sort_keys=True))
        return 0
    preflight = _preflight(ledger_path, reserve)
    if args.preflight_only:
        print(json.dumps({**preflight, "plan_sha256": plan_sha,
                          "question_count": len(items), "arm_count": len(selected_arms),
                          "reserve_usd": reserve,
                          "max_provider_requests": args.max_provider_requests,
                          "disable_retries": args.disable_retries,
                          "max_request_cost_usd": round(_max_request_cost(2_400), 8),
                          "inference_calls": 0}, sort_keys=True))
        return 0

    if args.resume:
        prior = _json(resume_from)
        if prior.get("status") not in {"incomplete", "budget_blocked", "partial"}:
            raise RuntimeError("resume source must be incomplete, partial, or budget-blocked")
        if (prior.get("dataset_manifest_sha256") != plan["dataset_manifest_sha256"]
                or prior.get("question_ids_sha256") != ids_sha
                or prior.get("public_gold_sha256") != gold_hashes
                or prior.get("question_count") != len(items)
                or prior.get("arms") is None):
            raise RuntimeError("resume report does not match the frozen dataset")
        report = json.loads(json.dumps(prior))
        report.update({"status": "running", "created_at_utc": datetime.now(timezone.utc).isoformat(),
                       "continued_from_sha256": _sha(resume_from.read_bytes()),
                       "continuation_plan_sha256": plan_sha,
                       "continuation_budget_start_usd": spent,
                       "continuation_peak_cost_reserve_usd": reserve,
                       "continuation_actual_spend_usd": 0.0,
                       "continuation_inference_requests": 0})
        report.pop("stop_reason", None)
    else:
        report = {"schema_version": 1, "status": "running", "created_at_utc": datetime.now(timezone.utc).isoformat(),
                  "plan_sha256": plan_sha, "dataset_manifest_sha256": plan["dataset_manifest_sha256"],
                  "question_ids_sha256": ids_sha, "public_gold_sha256": gold_hashes,
                  "question_count": 15, "answerable_questions": 13, "expected_refusals": 2,
                  "arms": {}, "outbound_excludes_gold_and_private_documents": True,
                  "accuracy_metric": "model-reported complete-answer rate; not independent semantic accuracy",
                  "budget_start_usd": spent, "budget_cap_usd": cap,
                  "max_provider_requests": args.max_provider_requests,
                  "disable_retries": args.disable_retries,
                  "peak_cost_reserve_usd": reserve,
                  "actual_spend_usd": 0.0}
    report.setdefault("local_answer_artifacts", [])

    os.environ["PAPERTRAIL_LLM_PROVIDER"] = "openai-compatible"
    os.environ["PAPERTRAIL_LLM_MODEL"] = "deepseek-flash"
    os.environ["PAPERTRAIL_LLM_BUDGET_FILE"] = str(ledger_path)
    os.environ["PAPERTRAIL_LLM_BUDGET_USD"] = str(cap)
    initial = _ledger_snapshot(ledger_path)
    starting_spend = float(initial[1])
    request_budget = {"max_provider_requests": args.max_provider_requests,
                      "reserved_requests": 0}
    try:
        with provider_request_budget(args.max_provider_requests,
                                     disable_retries=args.disable_retries) as request_budget:
            db_root = ROOT / ".tmp" / f"pt15-four-arm-{uuid.uuid4().hex}"
            database_by_group, index_provenance = _prepare_fresh_public_indexes(db_root)
            local_answer_path = db_root / "answers-local.jsonl"
            answer_record_count = 0
            report["retrieval_index_provenance"] = index_provenance
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            abort = False
            continuation_rows: dict[str, list[dict]] = {}
            for arm_name, (search_mode, reflect_enabled) in selected_arms.items():
                previous = report["arms"].get(arm_name, {})
                old_rows = previous.get("question_results", [])
                if not args.resume and old_rows:
                    if previous.get("status") == "completed" and len(old_rows) == len(items):
                        continue
                    raise RuntimeError("prior arm is not safely resumable without --resume-from")
                if args.resume:
                    old_rows, pending_items = _resume_rows_and_pending(items, old_rows)
                else:
                    pending_items = _resume_pending_items(items, old_rows)
                arm_rows = list(old_rows)
                new_rows = []
                if not pending_items:
                    continue
                for item in pending_items:
                    before = _ledger_snapshot(ledger_path)
                    reserved_before = request_budget["reserved_requests"]
                    started = time.perf_counter()
                    try:
                        result = qa.ask(database_by_group[item["_group"]],
                                        item["question"],
                                        conversation_id=f"pt15-{uuid.uuid4()}", limit=EVIDENCE_LIMIT,
                                        mode=search_mode, generate=True,
                                        reflect_enabled=reflect_enabled)
                        answer_hash = _append_local_answer(
                            local_answer_path, _local_answer_record(item["id"], arm_name, result))
                        answer_record_count += 1
                        answer_artifact = {
                            "path": local_answer_path.relative_to(ROOT).as_posix(),
                            "sha256": answer_hash,
                            "answer_records": answer_record_count,
                        }
                        report["local_answer_artifacts"] = [
                            artifact for artifact in report["local_answer_artifacts"]
                            if artifact.get("path") != answer_artifact["path"]
                        ] + [answer_artifact]
                        claims = result.get("claims", [])
                        answered = bool(claims)
                        citations = [claim.get("evidence", {}) for claim in claims]
                        gold_pages = {(row["sha256"], row["pdf_page"]) for row in item.get("evidence", [])}
                        cited_pages = {(row.get("sha256"), row.get("pdf_page")) for row in citations}
                        completion = result.get("completion_state")
                        evaluation_state = _classify_question_result(completion, result.get("status"))
                        row = {"id": item["id"], "expected_refusal": bool(item["abstain"]),
                               "answered": answered,
                               "correct_refusal": bool(item["abstain"] and not answered
                                   and result.get("completion_state") in {"refused", "no_evidence"}),
                               "model_reported_complete": result.get("coverage_complete"),
                               "expected_page_cited": bool(gold_pages & cited_pages),
                               "status": result.get("status"),
                               "completion_state": result.get("completion_state"),
                               "evaluation_state": evaluation_state,
                               "qa_diagnostics": _safe_qa_diagnostics(result),
                               "latency_ms": round((time.perf_counter() - started) * 1000, 2)}
                    except Exception as exc:
                        after_error = _json(ledger_path)
                        unresolved = any(r.get("reservation_status") in {"pending", "uncertain"}
                                         for r in after_error.get("requests", []))
                        row = {"id": item["id"], "expected_refusal": bool(item["abstain"]),
                               "status": "request_error", **_request_error_details(exc),
                               "evaluation_state": "incomplete",
                               "unresolved_usage": unresolved,
                               "latency_ms": round((time.perf_counter() - started) * 1000, 2)}
                        abort = True
                    after = _ledger_snapshot(ledger_path)
                    row["request_count"] = after[0] - before[0]
                    row["provider_requests_reserved"] = (
                        request_budget["reserved_requests"] - reserved_before)
                    row["cost_upper_bound_usd"] = round(after[1] - before[1], 8)
                    row["prompt_tokens"] = after[2] - before[2]
                    row["completion_tokens"] = after[3] - before[3]
                    arm_rows.append(row)
                    new_rows.append(row)
                    if abort:
                        break
                    is_last_question = item is items[-1]
                    is_last_arm = arm_name == next(reversed(selected_arms))
                    if (args.max_provider_requests is not None
                            and request_budget["reserved_requests"] >= args.max_provider_requests
                            and not (is_last_question and is_last_arm)):
                        abort = True
                        report["stop_reason"] = "max_provider_requests_reached"
                        break
                completed = [row for row in arm_rows if row.get("evaluation_state") == "completed"]
                budget_blocked_rows = [row for row in arm_rows
                                       if row.get("evaluation_state") == "budget_blocked"]
                partial_rows = [row for row in arm_rows if row.get("evaluation_state") == "partial"]
                answers = [row for row in completed if not row["expected_refusal"]]
                refusals = [row for row in completed if row["expected_refusal"]]
                arm_cost = round(sum(row["cost_upper_bound_usd"] for row in arm_rows), 8)
                report["arms"][arm_name] = {
                    "status": _classify_arm(arm_rows, len(items)),
                    "completed_questions": len(completed),
                    "partial_questions": len(partial_rows),
                    "budget_blocked_questions": len(budget_blocked_rows),
                    "incomplete_questions": sum(row.get("evaluation_state") == "incomplete"
                                                 for row in arm_rows),
                    "request_errors": sum(row.get("status") == "request_error" for row in arm_rows),
                    "answerable_questions": len(answers), "answered_rate": round(
                        sum(row["answered"] for row in answers) / len(answers), 4) if answers else None,
                    "model_reported_complete_answer_rate": round(
                        sum(row["model_reported_complete"] is True for row in answers) / len(answers), 4)
                        if answers else None,
                    "expected_refusals": len(refusals), "correct_refusal_rate": round(
                        sum(row["correct_refusal"] for row in refusals) / len(refusals), 4) if refusals else None,
                    "answerable_expected_page_citation_rate": round(
                        sum(row["expected_page_cited"] for row in answers) / len(answers), 4) if answers else None,
                    "requests": sum(row["request_count"] for row in arm_rows),
                    "cost_upper_bound_usd": arm_cost,
                    "median_latency_ms": (sorted(row["latency_ms"] for row in completed)[len(completed) // 2]
                                           if completed else None),
                    "question_results": arm_rows,
                }
                continuation_rows[arm_name] = new_rows
                report["status"] = "incomplete" if abort or len(arm_rows) != len(items) else "running"
                current = _ledger_snapshot(ledger_path)
                report["budget_spent_usd"] = current[1]
                report["cost_upper_bound_usd"] = round(current[1] - starting_spend, 8)
                report["continuation_actual_spend_usd"] = report["cost_upper_bound_usd"]
                report["continuation_inference_requests"] = sum(
                    int(row.get("request_count", 0)) for rows in continuation_rows.values() for row in rows)
                report["inference_requests"] = sum(int(arm.get("requests", 0)) for arm in report["arms"].values())
                report["continuation_request_budget"] = _run_budget_report(
                    args.max_provider_requests, request_budget["reserved_requests"],
                    report["continuation_inference_requests"], reserve, round(current[1] - starting_spend, 8))
                report["request_budget"] = report["continuation_request_budget"]
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if abort:
                    break
            report["status"] = _selected_run_status(
                report["arms"], list(selected_arms),
                stop_reason=report.get("stop_reason"), aborted=abort)
            current = _ledger_snapshot(ledger_path)
            report["budget_spent_usd"] = current[1]
            report["cost_upper_bound_usd"] = round(current[1] - starting_spend, 8)
            report["inference_requests"] = sum(int(arm.get("requests", 0)) for arm in report["arms"].values())
            report["actual_spend_usd"] = round(current[1] - starting_spend, 8)
            report["continuation_actual_spend_usd"] = report["actual_spend_usd"]
            report["continuation_inference_requests"] = sum(
                int(row.get("request_count", 0)) for rows in continuation_rows.values() for row in rows)
            report["continuation_request_budget"] = _run_budget_report(
                args.max_provider_requests, request_budget["reserved_requests"],
                report["continuation_inference_requests"], reserve, report["actual_spend_usd"])
            report["request_budget"] = report["continuation_request_budget"]
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:
        report["status"] = "incomplete"
        current = _ledger_snapshot(ledger_path)
        report["budget_spent_usd"] = current[1]
        report["cost_upper_bound_usd"] = round(current[1] - starting_spend, 8)
        report["inference_requests"] = sum(int(arm.get("requests", 0)) for arm in report["arms"].values())
        report["actual_spend_usd"] = round(current[1] - starting_spend, 8)
        if "request_budget" not in report:
            report["request_budget"] = _run_budget_report(
                args.max_provider_requests,
                request_budget["reserved_requests"],
                report["inference_requests"], reserve, report["actual_spend_usd"])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        raise
    print(json.dumps({"status": report["status"], "plan_sha256": plan_sha,
                      "report": str(output), "inference_requests": report.get("inference_requests", 0),
                      "cost_upper_bound_usd": report.get("cost_upper_bound_usd", 0)}, sort_keys=True))
    return 0 if report["status"] == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
