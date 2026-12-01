"""Measure retrieval/context availability for two P14 synthetic diagnostic questions.

This runner never reads answer, evidence, or abstention fields. It evaluates retrieval
only and makes no claim about generated answer correctness.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
from pathlib import Path
import sys

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from papertrail.retrieval import retrieve
from papertrail.s1_index import index_selection

MANIFEST_PATH = ROOT / "evals/p14-challenge-manifest-20261023.json"
QUESTIONS_PATH = ROOT / "evals/p14-retrieval-questions-20261201.jsonl"
PDF_ROOT = ROOT / "evals/p13-synthetic"
MODES = ("bm25", "bm25_expanded")
CONTEXT_TERMS = {
    "P14-01": ("80", "2.5", "6.25"),
    "P14-07": ("urban", "rural", "median"),
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_inputs() -> tuple[dict, list[dict], str, str]:
    manifest_bytes = MANIFEST_PATH.read_bytes()
    manifest = json.loads(manifest_bytes)
    questions_bytes = QUESTIONS_PATH.read_bytes()
    questions = [json.loads(line) for line in questions_bytes.splitlines() if line.strip()]
    if len(questions) != 2 or {row.get("case_id") for row in questions} != {"P14-01", "P14-07"}:
        raise ValueError("P14 retrieval question contract mismatch")
    expected = manifest["documents"]
    for row in questions:
        if expected.get(row["target_file"]) != row["target_sha256"]:
            raise ValueError(f"P14 target hash differs from manifest: {row['case_id']}")
    return manifest, questions, _sha(manifest_bytes), _sha(questions_bytes)


def run(output_path: Path) -> dict:
    manifest, questions, manifest_sha, questions_sha = _load_inputs()
    with tempfile.TemporaryDirectory(prefix="papertrail-p14-retrieval-") as tmp_name:
        temp = Path(tmp_name)
        sources_path = temp / "sources.yaml"
        sources_path.write_text(yaml.safe_dump({"roots": [{"id": "p13-synthetic",
                                                               "path": str(PDF_ROOT)}]}),
                                encoding="utf-8")
        selection_path = temp / "selection.jsonl"
        selection_rows = []
        for filename, digest in manifest["documents"].items():
            source_path = PDF_ROOT / filename
            if _sha(source_path.read_bytes()) != digest:
                raise ValueError(f"P13 synthetic PDF hash mismatch: {filename}")
            selection_rows.append({"root_id": "p13-synthetic", "file_name": filename,
                                   "relative_path": filename, "sha256": digest,
                                   "kind": "pdf", "source_type": "original_pdf"})
        selection_path.write_text("".join(json.dumps(row) + "\n" for row in selection_rows),
                                  encoding="utf-8")
        database = temp / "retrieval-only.sqlite3"
        index_result = index_selection(database, sources_path, selection_path)
        cases = []
        for question in questions:
            for mode in MODES:
                started = time.perf_counter()
                hits = retrieve(database, question["question"], limit=5, mode=mode)
                elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
                target_hits = [row for row in hits if row["sha256"] == question["target_sha256"]]
                target_context = "\n".join(row["text"] for row in target_hits).casefold()
                found_terms = [term for term in CONTEXT_TERMS[question["case_id"]]
                               if term.casefold() in target_context]
                cases.append({
                    "case_id": question["case_id"],
                    "mode": mode,
                    "target_file": question["target_file"],
                    "target_sha256": question["target_sha256"],
                    "top_k": 5,
                    "target_rank": (next((rank for rank, row in enumerate(hits, 1)
                                           if row["sha256"] == question["target_sha256"]), None)),
                    "target_page_numbers": sorted({row["pdf_page"] for row in target_hits}),
                    "target_context_sha256": sorted({_sha(row["text"].encode("utf-8"))
                                                      for row in target_hits}),
                    "required_context_terms": list(CONTEXT_TERMS[question["case_id"]]),
                    "found_context_terms": found_terms,
                    "context_complete": len(found_terms) == len(CONTEXT_TERMS[question["case_id"]]),
                    "hit_count": len(hits),
                    "latency_ms": elapsed_ms,
                    "answer_correctness_evaluated": False,
                })
        report = {
            "schema_version": 1,
            "artifact_type": "p14_synthetic_retrieval_context_diagnostic",
            "status": "completed",
            "synthetic_only": True,
            "answer_correctness_evaluated": False,
            "model_calls": 0,
            "manifest_sha256": manifest_sha,
            "question_sha256": questions_sha,
            "corpus_pdf_sha256": manifest["documents"],
            "index": {key: index_result[key] for key in ("selected", "added", "sections", "chunks")},
            "question_count": len(questions),
            "retrieval_modes": list(MODES),
            "cases": cases,
            "sample_boundary": "两道 P14 合成检索诊断题；四份一页合成 PDF；只记录目标文档排名、页号、上下文哈希和本机耗时。检索命中不等于引用充分或答案正确。",
        }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    destination = ROOT / "reports/p14-retrieval-context-2026-12-01.json"
    result = run(destination)
    print(json.dumps({"status": result["status"], "question_count": result["question_count"],
                      "modes": result["retrieval_modes"], "cases": result["cases"]},
                     ensure_ascii=False))
