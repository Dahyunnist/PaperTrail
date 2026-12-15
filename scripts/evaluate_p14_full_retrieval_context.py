"""Run retrieval-only checks for all frozen P14 synthetic questions.

The gold file is read locally only to identify expected evidence documents and
quotes. It is never copied into the report. This runner does not generate answers
or measure abstention correctness.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from papertrail.retrieval import retrieve
from papertrail.s1_index import index_selection

MANIFEST_PATH = ROOT / "evals/p14-challenge-manifest-20261023.json"
GOLD_PATH = ROOT / "evals/p14-challenge-gold-20261023.jsonl"
PDF_ROOT = ROOT / "evals/p13-synthetic"
MODES = ("bm25", "bm25_expanded")
TOP_K_VALUES = (5, 10)
P14_07_DEV_REWRITE = "urban rural total sample size median deliveries Study A"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _load_inputs() -> tuple[dict, list[dict], str, str]:
    manifest_bytes = MANIFEST_PATH.read_bytes()
    manifest = json.loads(manifest_bytes)
    gold_bytes = GOLD_PATH.read_bytes()
    rows = [json.loads(line) for line in gold_bytes.splitlines() if line.strip()]
    if len(rows) != 12 or {row.get("id") for row in rows} != {f"P14-{n:02d}" for n in range(1, 13)}:
        raise ValueError("P14 frozen 12-question contract mismatch")
    if manifest.get("question_count") != len(rows):
        raise ValueError("P14 manifest question count mismatch")
    if manifest.get("gold_sha256") != _sha(gold_bytes):
        raise ValueError("P14 gold SHA-256 mismatch")
    for row in rows:
        for evidence in row.get("evidence", []):
            if manifest["documents"].get(evidence["file_name"]) != evidence["sha256"]:
                raise ValueError(f"P14 source SHA differs from manifest: {row['id']}")
    return manifest, rows, _sha(manifest_bytes), _sha(gold_bytes)


@contextmanager
def _work_directory(path: Path | None):
    if path is None:
        with tempfile.TemporaryDirectory(prefix="papertrail-p14-full-retrieval-") as tmp_name:
            yield Path(tmp_name)
        return

    temp_root = ROOT / ".tmp"
    if temp_root.is_symlink():
        raise ValueError("persistent P14 work root must not be a symlink")
    temp_root.mkdir(parents=True, exist_ok=True)
    candidate = (path if path.is_absolute() else ROOT / path).resolve()
    resolved_root = temp_root.resolve()
    if candidate == resolved_root or not candidate.is_relative_to(resolved_root):
        raise ValueError("--work-dir must be a new directory inside repository .tmp")
    if candidate.exists():
        raise FileExistsError("--work-dir must be a unique, non-existing directory")
    candidate.mkdir(parents=True, exist_ok=False)
    yield candidate


def run(output_path: Path, work_dir: Path | None = None) -> dict:
    manifest, rows, manifest_sha, gold_sha = _load_inputs()
    output_path = Path(output_path).resolve()
    if output_path.exists():
        raise FileExistsError("report output must be a unique, non-existing path")
    with _work_directory(work_dir) as temp:
        sources_path = temp / "sources.yaml"
        sources_path.write_text(yaml.safe_dump({"roots": [{"id": "p13-synthetic",
                                                               "path": str(PDF_ROOT)}]}),
                                encoding="utf-8")
        selection_path = temp / "selection.jsonl"
        selection = []
        for filename, digest in sorted(manifest["documents"].items()):
            source = PDF_ROOT / filename
            if _sha(source.read_bytes()) != digest:
                raise ValueError(f"P13 synthetic source SHA mismatch: {filename}")
            selection.append({"root_id": "p13-synthetic", "file_name": filename,
                              "relative_path": filename, "sha256": digest,
                              "kind": "pdf", "source_type": "original_pdf"})
        selection_path.write_text("".join(json.dumps(row) + "\n" for row in selection),
                                  encoding="utf-8")
        database = temp / "p14-retrieval.sqlite3"
        index_result = index_selection(database, sources_path, selection_path)
        cases = []
        for item in rows:
            expected = {(e["sha256"], int(e["pdf_page"]), _normalise(e["quote"]))
                        for e in item.get("evidence", [])}
            for mode in MODES:
                for top_k in TOP_K_VALUES:
                    started = time.perf_counter()
                    hits = retrieve(database, item["question"], limit=top_k, mode=mode)
                    elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
                    hit_pages: set[tuple[str | None, int]] = set()
                    hit_text: dict[tuple[str | None, int], list[str]] = defaultdict(list)
                    for hit in hits:
                        location = (hit.get("sha256"), int(hit.get("pdf_page") or 0))
                        hit_pages.add(location)
                        hit_text.setdefault(location, []).append(_normalise(hit.get("text", "")))
                    witnessed = [key for key in expected
                                 if any(key[2] in text for text in hit_text.get((key[0], key[1]), []))]
                    expected_pages = {(sha, page) for sha, page, _quote in expected}
                    cases.append({
                        "case_id": item["id"],
                        "mode": mode,
                        "top_k": top_k,
                        "answerable": bool(expected),
                        "expected_evidence_count": len(expected),
                        "retrieved_expected_evidence_count": len(witnessed),
                        "expected_evidence_recall": (len(witnessed) / len(expected) if expected else None),
                        "expected_documents": len({sha for sha, _page, _quote in expected}),
                        "retrieved_expected_documents": len({sha for sha, _page in hit_pages
                                                             if (sha, _page) in expected_pages}),
                        "all_expected_evidence_retrieved": bool(expected) and len(witnessed) == len(expected),
                        "latency_ms": elapsed_ms,
                        "answer_correctness_evaluated": False,
                        "abstention_correctness_evaluated": False,
                    })
        p14_07 = next(item for item in rows if item["id"] == "P14-07")
        p14_07_expected = {(e["sha256"], int(e["pdf_page"]), _normalise(e["quote"]))
                           for e in p14_07.get("evidence", [])}
        rewrite_started = time.perf_counter()
        rewrite_hits = retrieve(database, P14_07_DEV_REWRITE, limit=5, mode="bm25")
        rewrite_latency_ms = round((time.perf_counter() - rewrite_started) * 1000, 3)
        rewrite_text: dict[tuple[str | None, int], list[str]] = defaultdict(list)
        for hit in rewrite_hits:
            location = (hit.get("sha256"), int(hit.get("pdf_page") or 0))
            rewrite_text[location].append(_normalise(hit.get("text", "")))
        rewrite_witnessed = [key for key in p14_07_expected
                             if any(key[2] in text for text in rewrite_text.get((key[0], key[1]), []))]
        report = {
            "schema_version": 1,
            "artifact_type": "p14_full_synthetic_retrieval_context_diagnostic",
            "status": "completed",
            "synthetic_only": True,
            "question_count": len(rows),
            "model_calls": 0,
            "answer_correctness_evaluated": False,
            "abstention_correctness_evaluated": False,
            "manifest_sha256": manifest_sha,
            "gold_sha256_local_only": gold_sha,
            "corpus_pdf_sha256": manifest["documents"],
            "index": {key: index_result[key] for key in ("selected", "added", "sections", "chunks")},
            "retrieval_modes": list(MODES),
            "top_k_values": list(TOP_K_VALUES),
            "metrics": {
                f"{mode}@{top_k}": {
                    "answerable_question_count": sum(1 for row in rows if row.get("evidence")),
                    "all_expected_evidence_retrieved": sum(
                        1 for result in cases if result["mode"] == mode and result["top_k"] == top_k
                        and result["all_expected_evidence_retrieved"]),
                    "answerable_evidence_recall": round(
                        sum(result["retrieved_expected_evidence_count"] for result in cases
                            if result["mode"] == mode and result["top_k"] == top_k and result["answerable"])
                        / sum(result["expected_evidence_count"] for result in cases
                              if result["mode"] == mode and result["top_k"] == top_k and result["answerable"]), 6),
                    "mean_latency_ms": round(sum(result["latency_ms"] for result in cases
                                                  if result["mode"] == mode and result["top_k"] == top_k)
                                              / len(rows), 3),
                } for mode in MODES for top_k in TOP_K_VALUES
            },
            "repair_candidates": [
                {"case_id": case_id,
                 "bm25_at_k": {str(k): next(result["expected_evidence_recall"] for result in cases
                                            if result["case_id"] == case_id and result["mode"] == "bm25"
                                            and result["top_k"] == k) for k in TOP_K_VALUES},
                 "expanded_at_k": {str(k): next(result["expected_evidence_recall"] for result in cases
                                                if result["case_id"] == case_id and result["mode"] == "bm25_expanded"
                                                and result["top_k"] == k) for k in TOP_K_VALUES}}
                for case_id in ("P14-02", "P14-07")
            ],
            "visible_development_rewrite_probe": {
                "case_id": "P14-07",
                "query": P14_07_DEV_REWRITE,
                "top_k": 5,
                "expected_evidence_count": len(p14_07_expected),
                "retrieved_expected_evidence_count": len(rewrite_witnessed),
                "expected_evidence_recall": (len(rewrite_witnessed) / len(p14_07_expected)
                                              if p14_07_expected else None),
                "latency_ms": rewrite_latency_ms,
                "tuned_on_visible_development_case": True,
                "answer_correctness_evaluated": False,
                "production_query_rewrite_changed": False,
            },
            "generic_count_median_synonym_expansion": {
                "case_id": "P14-07",
                "trigger": "question contains count/size and median terms; no case ID or gold lookup",
                "top_k": 5,
                "expected_evidence_count": len(p14_07_expected),
                "retrieved_expected_evidence_count": next(
                    result["retrieved_expected_evidence_count"] for result in cases
                    if result["case_id"] == "P14-07" and result["mode"] == "bm25_expanded"
                    and result["top_k"] == 5),
                "all_expected_evidence_retrieved": next(
                    result["all_expected_evidence_retrieved"] for result in cases
                    if result["case_id"] == "P14-07" and result["mode"] == "bm25_expanded"
                    and result["top_k"] == 5),
                "answer_correctness_evaluated": False,
            },
            "cases": cases,
            "persistent_work_dir": (
                str(temp.relative_to(ROOT)) if temp.is_relative_to((ROOT / ".tmp").resolve()) else None
            ),
            "sample_boundary": "12 道 P14 开发诊断题，4 份一页合成 PDF；仅评检索到原文 gold quote 的覆盖，不评答案、拒答、引用生成或泛化。",
        }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run frozen P14 retrieval-only diagnostics.")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--work-dir", type=Path,
                        help="retain index and selection files in a unique repository .tmp directory")
    args = parser.parse_args()
    target = args.output or ROOT / f"reports/p14-full-retrieval-context-{uuid.uuid4().hex}.json"
    if not target.is_absolute():
        target = ROOT / target
    if not target.resolve().is_relative_to((ROOT / "reports").resolve()):
        parser.error("--output must be inside reports/")
    result = run(target, args.work_dir)
    print(json.dumps({"status": result["status"], "question_count": result["question_count"],
                      "model_calls": result["model_calls"], "metrics": result["metrics"],
                      "repair_candidates": result["repair_candidates"],
                      "persistent_work_dir": result["persistent_work_dir"], "report": str(target)},
                     ensure_ascii=False))
