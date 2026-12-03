"""Measure frozen P14-01 gold-evidence recovery across four retrieval arms, offline."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from papertrail.qa import _ask  # noqa: E402
from papertrail.s1_index import index_selection  # noqa: E402
from scripts.evaluate_p14_full_retrieval_context import PDF_ROOT, _load_inputs  # noqa: E402
from scripts.evaluate_pt15_public_four_arm_once import ARMS, _sha  # noqa: E402

OUTPUT = ROOT / "reports/p14-01-dense-chunk-coverage-2026-12-03.json"


def run() -> dict:
    manifest, rows, manifest_sha, gold_sha = _load_inputs()
    case = next(row for row in rows if row["id"] == "P14-01")
    expected = {(row["sha256"], int(row["pdf_page"]), row["quote"])
                for row in case["evidence"]}
    output = {}
    with tempfile.TemporaryDirectory(prefix="papertrail-p14-01-coverage-", dir=ROOT / ".tmp") as name:
        temp = Path(name)
        source_config = temp / "sources.yaml"
        source_config.write_text(yaml.safe_dump({"roots": [{"id": "p13-synthetic",
            "path": str(PDF_ROOT)}]}), encoding="utf-8")
        selection = []
        for filename, digest in sorted(manifest["documents"].items()):
            path = PDF_ROOT / filename
            if _sha(path.read_bytes()) != digest:
                raise ValueError(f"synthetic source hash mismatch: {filename}")
            selection.append({"root_id": "p13-synthetic", "file_name": filename,
                "relative_path": filename, "sha256": digest, "kind": "pdf",
                "source_type": "original_pdf"})
        selection_path = temp / "selection.jsonl"
        selection_path.write_text("".join(json.dumps(row) + "\n" for row in selection),
                                  encoding="utf-8")
        database = temp / "p14-01.sqlite3"
        index_selection(database, source_config, selection_path)
        for arm, (mode, reflect_enabled) in ARMS.items():
            result = _ask(database, case["question"], limit=8, mode=mode, generate=False,
                          reflect_enabled=reflect_enabled)
            selected = {(claim.get("evidence", {}).get("sha256"),
                         int(claim.get("evidence", {}).get("pdf_page") or 0),
                         claim.get("evidence", {}).get("quote"))
                        for claim in result.get("claims", [])}
            output[arm] = {"mode": mode, "expected_quote_hits": len(expected & selected),
                "expected_quote_count": len(expected),
                "selected_evidence_count": len(selected)}

    report = {"schema_version": 1, "artifact_type": "p14_01_dense_chunk_coverage",
        "status": "passed" if all(row["expected_quote_hits"] == row["expected_quote_count"]
                                    for row in output.values()) else "incomplete",
        "case_id": "P14-01", "synthetic_only": True, "model_calls": 0,
        "manifest_sha256": manifest_sha, "gold_sha256_local_only": gold_sha,
        "source_pdf_sha256": manifest["documents"], "arms": output,
        "interpretation": "Frozen single-case evidence-path diagnostic; not an answer-quality score."}
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, sort_keys=True))
