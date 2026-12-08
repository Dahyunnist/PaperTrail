"""Measure retrieval/context availability for two P14 synthetic diagnostic questions.

This runner never reads answer, evidence, or abstention fields. It evaluates retrieval
only and makes no claim about generated answer correctness.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
import argparse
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
    scope = manifest.get("scope")
    data_policy = manifest.get("data_policy")
    if (not isinstance(scope, str) or "synthetic" not in scope.casefold()
            or not isinstance(data_policy, str)
            or not all(term in data_policy.casefold() for term in ("synthetic", "pdf", "only"))):
        raise ValueError("P14 retrieval runner requires a manifest explicitly limited to synthetic PDFs")
    documents = manifest.get("documents")
    if not isinstance(documents, dict) or not documents:
        raise ValueError("P14 synthetic manifest has no PDF document mapping")
    pdf_root = PDF_ROOT.resolve()
    for filename, digest in documents.items():
        if not isinstance(filename, str):
            raise ValueError("P14 synthetic manifest contains a non-string PDF path")
        source_path = (PDF_ROOT / filename).resolve()
        if (Path(filename).name != filename or Path(filename).suffix.casefold() != ".pdf"
                or not source_path.is_relative_to(pdf_root)):
            raise ValueError("P14 manifest contains a path outside the synthetic PDF fixture directory")
        if (not isinstance(digest, str) or len(digest) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in digest)):
            raise ValueError("P14 synthetic PDF manifest hash is malformed")
    questions_bytes = QUESTIONS_PATH.read_bytes()
    questions = [json.loads(line) for line in questions_bytes.splitlines() if line.strip()]
    if len(questions) != 2 or {row.get("case_id") for row in questions} != {"P14-01", "P14-07"}:
        raise ValueError("P14 retrieval question contract mismatch")
    expected = documents
    for row in questions:
        if expected.get(row["target_file"]) != row["target_sha256"]:
            raise ValueError(f"P14 target hash differs from manifest: {row['case_id']}")
    return manifest, questions, _sha(manifest_bytes), _sha(questions_bytes)


def _persistent_work_dir(path: Path) -> Path:
    temp_root = (ROOT / ".tmp")
    if temp_root.is_symlink():
        raise ValueError("persistent P14 work root must not be a symlink")
    temp_root.mkdir(parents=True, exist_ok=True)
    resolved_root = temp_root.resolve()
    candidate = (path if path.is_absolute() else ROOT / path).resolve()
    if candidate == resolved_root or not candidate.is_relative_to(resolved_root):
        raise ValueError("--work-dir must be a new directory inside repository .tmp")
    if candidate.exists():
        raise FileExistsError("--work-dir must be a unique, non-existing directory")
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate


def _evaluate_in_directory(temp: Path, manifest: dict, questions: list[dict],
                           manifest_sha: str, questions_sha: str) -> dict:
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
    return {
        "schema_version": 1,
        "artifact_type": "p14_synthetic_retrieval_context_diagnostic",
        "status": "completed",
        "synthetic_only": True,
        "answer_correctness_evaluated": False,
        "abstention_correctness_evaluated": False,
        "model_calls": 0,
        "manifest_sha256": manifest_sha,
        "question_sha256": questions_sha,
        "corpus_pdf_sha256": manifest["documents"],
        "index": {key: index_result[key] for key in ("selected", "added", "sections", "chunks")},
        "question_count": len(questions),
        "retrieval_modes": list(MODES),
        "cases": cases,
        "sample_boundary": "两道 P14 合成检索诊断题；四份一页合成 PDF；只记录目标文档排名、页号、上下文哈希和本机耗时。检索命中不等于引用充分、答案正确或拒答正确。",
    }


def run(output_path: Path, work_dir: Path | None = None) -> dict:
    manifest, questions, manifest_sha, questions_sha = _load_inputs()
    output_path = Path(output_path).resolve()
    if output_path.exists():
        raise FileExistsError("report output must be a unique, non-existing path")
    if work_dir is not None:
        temp = _persistent_work_dir(Path(work_dir))
        report = _evaluate_in_directory(temp, manifest, questions, manifest_sha, questions_sha)
        report["persistent_work_dir"] = str(temp.relative_to(ROOT))
    else:
        with tempfile.TemporaryDirectory(prefix="papertrail-p14-retrieval-") as tmp_name:
            report = _evaluate_in_directory(Path(tmp_name), manifest, questions, manifest_sha, questions_sha)
        report["persistent_work_dir"] = None
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run P14 synthetic retrieval-only diagnostic.")
    parser.add_argument("--output", type=Path,
                        default=Path("reports/p14-retrieval-context-2026-12-07-persistent.json"))
    parser.add_argument("--work-dir", type=Path,
                        help="retain config, selection, and SQLite index in a new directory under repository .tmp")
    args = parser.parse_args()
    destination = args.output if args.output.is_absolute() else ROOT / args.output
    if not destination.resolve().is_relative_to((ROOT / "reports").resolve()):
        parser.error("--output must be inside repository reports/")
    result = run(destination, args.work_dir)
    print(json.dumps({"status": result["status"], "question_count": result["question_count"],
                      "modes": result["retrieval_modes"], "model_calls": result["model_calls"],
                      "answer_correctness_evaluated": result["answer_correctness_evaluated"],
                      "persistent_work_dir": result["persistent_work_dir"],
                      "cases": result["cases"]},
                     ensure_ascii=False))
