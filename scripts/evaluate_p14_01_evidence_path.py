"""Verify the P14-01 source-evidence path without model calls or raw quote output."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from papertrail.qa import _ask, _requires_multi_fact_source_evidence  # noqa: E402
from papertrail.s1_index import index_selection  # noqa: E402
from scripts.evaluate_p14_full_retrieval_context import PDF_ROOT, _load_inputs  # noqa: E402


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run(output_path: Path) -> dict:
    manifest, rows, manifest_sha, gold_sha = _load_inputs()
    case = next(row for row in rows if row["id"] == "P14-01")
    expected = {(item["sha256"], int(item["pdf_page"]), item["quote"])
                for item in case["evidence"]}
    if len(expected) != 3:
        raise ValueError("P14-01 frozen evidence contract mismatch")

    with tempfile.TemporaryDirectory(prefix="papertrail-p14-01-evidence-") as temp_name:
        temp = Path(temp_name)
        source_config = temp / "sources.yaml"
        source_config.write_text(yaml.safe_dump({"roots": [{"id": "p13-synthetic",
            "path": str(PDF_ROOT)}]}), encoding="utf-8")
        selection_path = temp / "selection.jsonl"
        selection = []
        for filename, digest in sorted(manifest["documents"].items()):
            source = PDF_ROOT / filename
            if _sha(source.read_bytes()) != digest:
                raise ValueError(f"P13 synthetic source SHA mismatch: {filename}")
            selection.append({"root_id": "p13-synthetic", "file_name": filename,
                "relative_path": filename, "sha256": digest, "kind": "pdf",
                "source_type": "original_pdf"})
        selection_path.write_text("".join(json.dumps(item) + "\n" for item in selection),
                                  encoding="utf-8")
        database = temp / "p14-01.sqlite3"
        index_selection(database, source_config, selection_path)
        result = _ask(database, case["question"], limit=5, mode="bm25", generate=False)

    selected = {(claim.get("evidence", {}).get("sha256"),
                 int(claim.get("evidence", {}).get("pdf_page") or 0),
                 claim.get("evidence", {}).get("quote"))
                for claim in result.get("claims", [])}
    selected_expected = len(expected & selected)
    report = {
        "schema_version": 1,
        "artifact_type": "p14_01_model_free_evidence_path_check",
        "status": "passed" if selected_expected == len(expected) else "incomplete",
        "case_id": "P14-01",
        "synthetic_only": True,
        "model_calls": 0,
        "manifest_sha256": manifest_sha,
        "gold_sha256_local_only": gold_sha,
        "expected_evidence_count": len(expected),
        "selected_expected_evidence_count": selected_expected,
        "verified_evidence_count": len(result.get("claims", [])),
        "multi_fact_evidence_rule_applied": _requires_multi_fact_source_evidence(case["question"]),
        "paper_quote_limit_skipped_count": len(
            result.get("retrieval_trace", {}).get("paper_quote_limit_skipped_chunk_ids", [])),
        "answer_correctness_evaluated": False,
        "generation_or_review_evaluated": False,
        "sample_boundary": "one frozen P14 development question; source selection only; no answer or gold text saved",
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    target = ROOT / "reports/p14-01-evidence-path-repair-2026-12-03.json"
    report = run(target)
    summary = {key: report[key] for key in (
        "status", "case_id", "model_calls", "expected_evidence_count",
        "selected_expected_evidence_count", "paper_quote_limit_skipped_count",
        "answer_correctness_evaluated")}
    summary["report_path"] = str(target)
    print(json.dumps(summary, ensure_ascii=False))
