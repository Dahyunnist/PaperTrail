"""Compare BM25/BGE candidate depths for hybrid RRF on public exposed 50Q data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from statistics import fmean
from typing import Any

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from papertrail import semantic
from papertrail.gold import _normalize_excerpt
from papertrail.retrieval import bm25_search, _rows
from scripts.diagnose_pt5_pt14_public50_slots import (
    GROUPS, REPORT_PATH as BASELINE_PATH, _inputs, _inside_tmp, _opaque, _rank,
)

DEPTHS = (10, 20, 50)
OUTPUT_LIMIT = 10


def _percentile95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, int(__import__("math").ceil(0.95 * len(ordered))) - 1)
    return round(ordered[index], 3)


def _scores(records: list[dict[str, Any]], arm: str, depth: int,
            slots: int) -> dict[str, float | int]:
    page5 = page10 = phrase5 = phrase10 = 0
    for record in records:
        row = record["arms"][arm]
        page = row["page_rank_within_pool"]
        phrase = row["phrase_chunk_rank_within_pool"]
        page5 += int(page is not None and page <= 5)
        page10 += int(page is not None and page <= 10)
        phrase5 += int(phrase is not None and phrase <= 5)
        phrase10 += int(phrase is not None and phrase <= 10)
    return {
        "candidate_pool_per_arm": depth,
        "page_hits_at_5": page5,
        "page_hits_at_10": page10,
        "page_recall_at_5": round(page5 / slots, 6),
        "page_recall_at_10": round(page10 / slots, 6),
        "phrase_chunk_hits_at_5": phrase5,
        "phrase_chunk_hits_at_10": phrase10,
        "phrase_chunk_recall_at_5": round(phrase5 / slots, 6),
        "phrase_chunk_recall_at_10": round(phrase10 / slots, 6),
    }


def run(database: Path, output: Path) -> dict[str, Any]:
    database = database.resolve()
    output = output.resolve()
    if not _inside_tmp(database) or not database.is_file():
        raise ValueError("database must be an existing isolated file under repository .tmp")
    if not _inside_tmp(output):
        raise ValueError("diagnostic output must be under repository .tmp")
    if output.exists():
        raise FileExistsError("refusing to overwrite diagnostic output")

    items, pdf_by_sha, manifest_hashes, gold_hashes = _inputs()
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    if (manifest_hashes != baseline.get("public_source_manifest_sha256")
            or gold_hashes != baseline.get("public_gold_sha256_local_only")):
        raise ValueError("public 50Q manifests/gold no longer match the frozen baseline")
    expected_revision = baseline.get("local_embedding_model_revision")
    model_path = Path(semantic._model_path()).resolve()
    if not model_path.is_dir() or model_path.name != expected_revision:
        raise RuntimeError("the frozen local BGE revision is not available offline")

    index_rows = _rows(database)
    public_hashes = set(pdf_by_sha)
    if any(row.get("sha256") not in public_hashes for row in index_rows):
        raise ValueError("isolated index contains a source outside the public manifest")
    chunks: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in index_rows:
        chunks.setdefault((row["sha256"], row["page_number"]), []).append(row)
    with sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True) as conn:
        total_versions = conn.execute(
            "SELECT count(*) FROM paper_versions WHERE source_type='original_pdf'").fetchone()[0]
    allowed_versions = semantic.authorized_version_ids(database, "local-dev")

    model_started = time.perf_counter()
    semantic._load_model()
    model_load_ms = round((time.perf_counter() - model_started) * 1000, 3)
    encode_counts = {"calls": 0, "texts": 0}
    original_encode = semantic._encode

    def tracked_encode(texts: list[str]):
        encode_counts["calls"] += 1
        encode_counts["texts"] += len(texts)
        return original_encode(texts)

    semantic._encode = tracked_encode
    records_by_depth = {depth: [] for depth in DEPTHS}
    latency = {depth: {"bm25": [], "bge": [], "fusion": [], "hybrid": []}
               for depth in DEPTHS}
    try:
        for item in items:
            if item.get("abstain") or not item.get("evidence"):
                continue
            component_rows: dict[int, dict[str, list[dict[str, Any]]]] = {}
            for depth in DEPTHS:
                bm25_start = time.perf_counter()
                lexical = bm25_search(database, item["question"], depth,
                                      source_type="original_pdf", principal_id="local-dev")
                bm25_elapsed = (time.perf_counter() - bm25_start) * 1000
                bge_start = time.perf_counter()
                dense = semantic.bge_search(database, item["question"], depth,
                                            source_type="original_pdf",
                                            artifact=database.with_name("public-development.bge.joblib"),
                                            principal_id="local-dev")
                bge_elapsed = (time.perf_counter() - bge_start) * 1000
                fuse_start = time.perf_counter()
                hybrid = semantic._fuse_bge_rrf(lexical, dense, OUTPUT_LIMIT)
                fuse_elapsed = (time.perf_counter() - fuse_start) * 1000
                latency[depth]["bm25"].append(bm25_elapsed)
                latency[depth]["bge"].append(bge_elapsed)
                latency[depth]["fusion"].append(fuse_elapsed)
                latency[depth]["hybrid"].append(bm25_elapsed + bge_elapsed + fuse_elapsed)
                component_rows[depth] = {"bm25": lexical, "bge": dense, "hybrid": hybrid}

            for slot_number, evidence in enumerate(item["evidence"]):
                phrase = _normalize_excerpt(evidence["quote"])
                phrase_chunks = [row for row in chunks.get(
                    (evidence["sha256"], evidence["pdf_page"]), [])
                    if phrase and phrase in _normalize_excerpt(row["body"])]
                row = {
                    "question_id": _opaque(str(item["id"])),
                    "slot_id": _opaque(f"{item['id']}\0{slot_number}"),
                    "target_page_id": _opaque(f"{evidence['sha256']}\0{evidence['pdf_page']}"),
                    "target_chunk_ids": sorted(_opaque(chunk["chunk_id"])
                                                for chunk in phrase_chunks),
                    "arms": {},
                }
                for depth, data in component_rows.items():
                    for arm in ("bm25", "bge", "hybrid"):
                        page_rank, phrase_rank = _rank(data[arm], evidence)
                        arm_key = "hybrid_rrf_depth_" + str(depth) if arm == "hybrid" else arm
                        row["arms"][arm_key] = {
                            "page_rank_within_pool": page_rank,
                            "phrase_chunk_rank_within_pool": phrase_rank,
                        }
                for depth in DEPTHS:
                    records_by_depth[depth].append(row)
    finally:
        semantic._encode = original_encode

    if len(records_by_depth[10]) != 59 or len(items) != 50:
        raise ValueError("public 50Q evidence-slot count changed")
    metrics: dict[str, Any] = {}
    for depth in DEPTHS:
        records = records_by_depth[depth]
        metrics[f"hybrid_rrf_depth_{depth}"] = {
            **_scores(records, f"hybrid_rrf_depth_{depth}", depth, len(records)),
            "mean_latency_ms": round(fmean(latency[depth]["hybrid"]), 3),
            "p95_latency_ms": _percentile95(latency[depth]["hybrid"]),
        }
    for arm in ("bm25", "bge"):
        metrics[arm] = {
            **_scores(records_by_depth[50], arm, 50, 59),
            "mean_latency_at_pool_50_ms": round(fmean(latency[50][arm]), 3),
            "p95_latency_at_pool_50_ms": _percentile95(latency[50][arm]),
        }

    report = {
        "schema_version": 1,
        "artifact_type": "public_50_candidate_depth_ablation",
        "dataset_role": "public_exposed_mixed_diagnostic",
        "question_count": 50,
        "answerable_question_count": 45,
        "evidence_slot_count": 59,
        "source_groups": list(GROUPS),
        "manifest_sha256": manifest_hashes,
        "gold_sha256_local_only": gold_hashes,
        "local_embedding_model": baseline.get("local_embedding_model"),
        "local_embedding_model_revision": expected_revision,
        "local_embedding_model_load_ms": model_load_ms,
        "local_embedding_inference_calls": encode_counts["calls"],
        "local_embedding_encoded_texts": encode_counts["texts"],
        "external_model_calls": 0,
        "answer_correctness_evaluated": False,
        "abstention_correctness_evaluated": False,
        "metrics": metrics,
        "per_slot": records_by_depth[50],
        "report_boundary": "已揭盲公开开发集；候选深度只改变每个单臂送入固定 RRF 的 top-N。题面、答案、引文正文不写入报告。",
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    database = args.database if args.database.is_absolute() else ROOT / args.database
    output = args.output if args.output.is_absolute() else ROOT / args.output
    report = run(database, output)
    print(json.dumps({"output": output.relative_to(ROOT.resolve()).as_posix(),
                      "question_count": report["question_count"],
                      "evidence_slot_count": report["evidence_slot_count"],
                      "external_model_calls": 0,
                      "metrics": report["metrics"]}, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
