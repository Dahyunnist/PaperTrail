"""Compare fixed BM25/BGE RRF weights and rank constants on exposed public 50Q data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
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
from papertrail.retrieval import _rows, bm25_search
from scripts.ablate_pt5_pt14_hybrid_candidate_depth import _percentile95, _scores
from scripts.diagnose_pt5_pt14_public50_slots import (
    GROUPS, REPORT_PATH as BASELINE_PATH, _inputs, _inside_tmp, _opaque, _rank,
)

CANDIDATE_POOL = 50
OUTPUT_LIMIT = 10
WEIGHT_PAIRS = ((1.0, 1.0), (2.0, 1.0), (1.0, 2.0))
RANK_CONSTANTS = (20, 60, 100)


def _arm_name(bm25_weight: float, bge_weight: float, rank_constant: int) -> str:
    return f"rrf_bm25_{bm25_weight:g}_bge_{bge_weight:g}_k_{rank_constant}"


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
    artifact = database.with_name("public-development.bge.joblib")
    if not artifact.is_file():
        raise FileNotFoundError("reuse the existing local BGE artifact; no rebuild/download allowed")

    rows = _rows(database)
    chunks: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in rows:
        chunks.setdefault((row["sha256"], row["page_number"]), []).append(row)

    model_started = time.perf_counter()
    semantic._load_model()
    model_load_ms = round((time.perf_counter() - model_started) * 1000, 3)
    original_encode = semantic._encode
    encode_calls = 0

    def tracked_encode(texts: list[str]):
        nonlocal encode_calls
        encode_calls += 1
        return original_encode(texts)

    semantic._encode = tracked_encode
    configurations = [(bm25_weight, bge_weight, rank_constant)
                      for bm25_weight, bge_weight in WEIGHT_PAIRS
                      for rank_constant in RANK_CONSTANTS]
    records: list[dict[str, Any]] = []
    latency = {_arm_name(*configuration): [] for configuration in configurations}
    by_arm: dict[str, list[dict[str, Any]]] = {name: [] for name in latency}
    shared_retrieval_latency: list[float] = []
    try:
        for item in items:
            if item.get("abstain") or not item.get("evidence"):
                continue
            bm25_start = time.perf_counter()
            lexical = bm25_search(database, item["question"], CANDIDATE_POOL,
                                  source_type="original_pdf", principal_id="local-dev")
            bm25_ms = (time.perf_counter() - bm25_start) * 1000
            bge_start = time.perf_counter()
            dense = semantic.bge_search(database, item["question"], CANDIDATE_POOL,
                                        source_type="original_pdf", artifact=artifact,
                                        principal_id="local-dev")
            bge_ms = (time.perf_counter() - bge_start) * 1000
            shared_retrieval_latency.append(bm25_ms + bge_ms)

            per_query: dict[str, list[dict[str, Any]]] = {}
            for configuration in configurations:
                bm25_weight, bge_weight, rank_constant = configuration
                name = _arm_name(*configuration)
                fuse_start = time.perf_counter()
                fused = semantic._fuse_bge_rrf(
                    lexical, dense, OUTPUT_LIMIT, bm25_weight=bm25_weight,
                    bge_weight=bge_weight, rank_constant=rank_constant)
                fuse_ms = (time.perf_counter() - fuse_start) * 1000
                latency[name].append(bm25_ms + bge_ms + fuse_ms)
                per_query[name] = fused

            for slot_number, evidence in enumerate(item["evidence"]):
                target_chunks = [row for row in chunks.get(
                    (evidence["sha256"], evidence["pdf_page"]), [])
                    if _normalize_excerpt(evidence["quote"])
                    in _normalize_excerpt(row["body"])]
                slot = {
                    "question_id": _opaque(str(item["id"])),
                    "slot_id": _opaque(f"{item['id']}\0{slot_number}"),
                    "target_page_id": _opaque(f"{evidence['sha256']}\0{evidence['pdf_page']}"),
                    "target_chunk_ids": sorted(_opaque(row["chunk_id"]) for row in target_chunks),
                    "arms": {},
                }
                for configuration in configurations:
                    name = _arm_name(*configuration)
                    page_rank, phrase_rank = _rank(per_query[name], evidence)
                    slot["arms"][name] = {
                        "page_rank_within_pool": page_rank,
                        "phrase_chunk_rank_within_pool": phrase_rank,
                    }
                    by_arm[name].append({"arms": {name: slot["arms"][name]}})
                records.append(slot)
    finally:
        semantic._encode = original_encode

    if len(records) != 59 or len(items) != 50 or encode_calls != 45:
        raise ValueError("public 50Q question, evidence-slot, or embedding-call count changed")
    metrics: dict[str, Any] = {}
    for configuration in configurations:
        name = _arm_name(*configuration)
        metrics[name] = {
            **_scores(by_arm[name], name, CANDIDATE_POOL, len(records)),
            "mean_latency_ms": round(fmean(latency[name]), 3),
            "p95_latency_ms": _percentile95(latency[name]),
        }

    report = {
        "schema_version": 1,
        "artifact_type": "public_50_rrf_fusion_ablation",
        "dataset_role": "public_exposed_mixed_diagnostic",
        "question_count": 50,
        "answerable_question_count": 45,
        "evidence_slot_count": 59,
        "candidate_pool_per_arm": CANDIDATE_POOL,
        "source_groups": list(GROUPS),
        "manifest_sha256": manifest_hashes,
        "gold_sha256_local_only": gold_hashes,
        "local_embedding_model": baseline.get("local_embedding_model"),
        "local_embedding_model_revision": expected_revision,
        "local_embedding_model_load_ms": model_load_ms,
        "local_embedding_inference_calls": encode_calls,
        "external_model_calls": 0,
        "answer_correctness_evaluated": False,
        "abstention_correctness_evaluated": False,
        "shared_retrieval_mean_latency_ms": round(fmean(shared_retrieval_latency), 3),
        "metrics": metrics,
        "per_slot": records,
        "report_boundary": "已揭盲公开开发集；候选池固定为每臂 50，比较 RRF 权重与 rank constant。题面、答案、引文正文不写入报告。",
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
