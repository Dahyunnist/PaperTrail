"""Reproduce a two-question synthetic four-arm retrieval contract report."""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

import fitz
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from papertrail.audit import _hash
from papertrail.qa import _validate_quote
from papertrail.retrieval import retrieve
from papertrail.s1_index import index_selection


FIXTURE = {
    "schema_version": 1,
    "suite_id": "pt-synthetic-four-arm-contract-v1",
    "sources": [
        {"file_name": "a.pdf", "title": "Synthetic Alpha",
         "text": "Alpha protocol reports 42 units after calibration."},
        {"file_name": "b.pdf", "title": "Synthetic Beta",
         "text": "Beta protocol reports 17 units after calibration."},
    ],
    "questions": [
        {"id": "SYN-ANSWERABLE", "query": "What does Alpha protocol report?",
         "target": "a.pdf", "quote": "Alpha protocol reports 42 units after calibration."},
        {"id": "SYN-MISSING", "query": "What does Gamma protocol report?",
         "target": None, "quote": None},
    ],
}
ARMS = ("retrieval_only", "hybrid", "deterministic_rerank", "citation_check")


def _manifest_hash() -> str:
    payload = json.dumps(FIXTURE, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def run(output: Path) -> dict:
    output = output.resolve()
    if output.exists():
        raise FileExistsError("refusing to overwrite report")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="papertrail-synthetic-ablation-") as temp_name:
        root = Path(temp_name)
        source_root = root / "documents"
        source_root.mkdir()
        source_hashes = {}
        for source in FIXTURE["sources"]:
            path = source_root / source["file_name"]
            document = fitz.open()
            page = document.new_page()
            page.insert_text((40, 50), source["title"])
            page.insert_text((40, 100), source["text"])
            document.save(path)
            document.close()
            source_hashes[source["file_name"]] = _hash(path)

        sources = root / "sources.yaml"
        sources.write_text(yaml.safe_dump({"roots": [{"id": "synthetic", "path": str(source_root)}]}),
                           encoding="utf-8")
        selection = root / "selection.jsonl"
        selection.write_text("".join(json.dumps({
            "root_id": "synthetic", "file_name": name, "relative_path": name,
            "sha256": digest, "kind": "pdf", "source_type": "original_pdf",
        }) + "\n" for name, digest in source_hashes.items()), encoding="utf-8")
        database = root / "isolated.sqlite3"
        index_selection(database, sources, selection)

        rows = {arm: {"sample_count": 0, "answerable_count": 0, "target_retrieved_at_5": 0,
                      "target_retrieved_at_10": 0, "verified_citations": 0,
                      "correct_abstentions": 0, "latency_ms": []} for arm in ARMS}
        for case in FIXTURE["questions"]:
            for arm in ARMS:
                mode = "hybrid" if arm == "hybrid" else "bm25"
                started = time.perf_counter()
                hits = retrieve(database, case["query"], 10, "original_pdf", mode)
                elapsed = (time.perf_counter() - started) * 1000
                target_hash = source_hashes.get(case["target"])
                if arm == "deterministic_rerank":
                    hits = sorted(hits, key=lambda row: (-sum(
                        token.lower() in row.get("text", "").lower()
                        for token in case["query"].split()), row["pdf_page"]))
                row = rows[arm]
                row["sample_count"] += 1
                row["latency_ms"].append(elapsed)
                if target_hash is None:
                    row["correct_abstentions"] += not any(
                        token.lower() in hit.get("text", "").lower()
                        for hit in hits for token in ("Gamma",))
                    continue
                row["answerable_count"] += 1
                for k in (5, 10):
                    row[f"target_retrieved_at_{k}"] += int(any(
                        item["sha256"] == target_hash for item in hits[:k]))
                selected = next((item for item in hits if item["sha256"] == target_hash), None)
                if selected and case["quote"]:
                    checked = _validate_quote(selected["path"], selected["sha256"],
                                              selected["pdf_page"], case["quote"], {})
                    row["verified_citations"] += bool(checked)

        for row in rows.values():
            answerable_count = row.pop("answerable_count")
            row["recall_at_5"] = row.pop("target_retrieved_at_5") / answerable_count
            row["recall_at_10"] = row.pop("target_retrieved_at_10") / answerable_count
            row["mean_latency_ms"] = round(statistics.mean(row.pop("latency_ms")), 4)

    report = {
        "schema_version": 1,
        "suite_id": FIXTURE["suite_id"],
        "manifest_sha256": _manifest_hash(),
        "question_count": len(FIXTURE["questions"]),
        "synthetic_only": True,
        "external_model_calls": 0,
        "answer_accuracy": None,
        "sample_boundary": "Two synthetic contract questions only; no generalization claim.",
        "arms": rows,
    }
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path,
                        help="New report path; existing files are never overwritten.")
    args = parser.parse_args()
    report = run(args.output)
    print(json.dumps({"status": "passed", "report": str(args.output),
                      "manifest_sha256": report["manifest_sha256"],
                      "question_count": report["question_count"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
