"""Compare BM25, local BGE, and BM25+BGE/RRF on public development papers only."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from papertrail.gold import _normalize_excerpt
from papertrail.retrieval import retrieve
from papertrail.semantic import build_bge_index
from papertrail.s1_index import index_selection, open_database

GROUPS = ("pt7", "pt8", "pt10", "pt11")
DATE = "20261023"
MODES = ("bm25", "bge", "hybrid_bge")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def percentile95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)], 3)


def _public_inputs() -> tuple[list[dict[str, Any]], dict[str, str]]:
    selected: list[dict[str, Any]] = []
    manifest_hashes: dict[str, str] = {}
    for group in GROUPS:
        manifest_path = ROOT / "evals" / f"{group}-public-source-manifest-{DATE}.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("license") != "CC BY 4.0" or manifest.get("dataset_role") != "development":
            raise ValueError(f"{group} is not a registered CC BY 4.0 development group")
        manifest_hashes[group] = sha256(manifest_path)
        for source in manifest.get("sources", []):
            if source.get("benchmark_role") != "development":
                raise ValueError(f"{group} contains a non-development source")
            path = (ROOT / source["local_pdf"]).resolve()
            if ROOT.resolve() not in path.parents or not path.is_file():
                raise ValueError(f"{group} has a missing or out-of-project public PDF")
            actual_hash = sha256(path)
            if actual_hash != source.get("local_pdf_sha256"):
                raise ValueError(f"{group} public PDF hash mismatch")
            selected.append({
                "root_id": group,
                "file_name": path.name,
                "relative_path": path.name,
                "sha256": actual_hash,
                "kind": "pdf",
                "source_type": "original_pdf",
            })
    return selected, manifest_hashes


def _targets(rows: list[dict[str, Any]], evidence: list[dict[str, Any]], k: int) -> tuple[int, int]:
    selected = rows[:k]
    page_keys = {(row["sha256"], row["pdf_page"]) for row in selected}
    page_hits = 0
    phrase_hits = 0
    for target in evidence:
        key = (target["sha256"], target["pdf_page"])
        hit = key in page_keys
        page_hits += int(hit)
        phrase = _normalize_excerpt(target["quote"])
        phrase_hits += int(any(
            row["sha256"] == key[0] and row["pdf_page"] == key[1]
            and phrase in _normalize_excerpt(row["text"])
            for row in selected
        ))
    return page_hits, phrase_hits


def prepare_public_index(database_dir: Path) -> dict[str, Any]:
    if database_dir.exists():
        raise FileExistsError("refusing to reuse a prior BGE ablation workspace")
    database_dir.mkdir(parents=True)
    selected, source_hashes = _public_inputs()
    source_config = database_dir / "sources.yaml"
    source_config.write_text(
        "roots:\n" + "".join(
            f"  - id: {group}\n    path: {json.dumps(str(ROOT / 'evals' / 'fixtures' / f'{group}-development'), ensure_ascii=False)}\n"
            for group in GROUPS
        ), encoding="utf-8")
    selection_path = database_dir / "selection.jsonl"
    selection_path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in selected),
        encoding="utf-8")
    database = database_dir / "public-development.sqlite3"
    indexed = index_selection(database, source_config, selection_path)
    if indexed.get("added") != len(selected) or indexed.get("issues"):
        issue_types = sorted({str(row.get("issue", "unknown")).split(":", 1)[0]
                              for row in indexed.get("issues", [])})
        raise RuntimeError(
            "public-only index construction incomplete: "
            f"selected={len(selected)}, added={indexed.get('added')}, "
            f"issue_count={len(indexed.get('issues', []))}, issue_types={issue_types}"
        )
    return {"selected": len(selected), "added": indexed.get("added"),
            "source_manifest_sha256": source_hashes}


def run(database_dir: Path, output: Path, prepare_index: bool = True) -> dict[str, Any]:
    if prepare_index:
        prepare_public_index(database_dir)
    database = database_dir / "public-development.sqlite3"
    if not database.is_file():
        raise FileNotFoundError("isolated public development index does not exist")
    selected, source_hashes = _public_inputs()
    artifact = database_dir / "public-development.bge.joblib"
    build_bge_index(database, artifact)

    gold_hashes: dict[str, str] = {}
    groups: dict[str, list[dict[str, Any]]] = {}
    for group in GROUPS:
        gold_path = ROOT / "evals" / f"{group}-development-gold-{DATE}.jsonl"
        gold_hashes[group] = sha256(gold_path)
        items = [json.loads(line) for line in gold_path.read_text(encoding="utf-8").splitlines()
                 if line.strip()]
        groups[group] = [item for item in items if not item["abstain"]]

    accum: dict[str, dict[str, Any]] = {
        mode: {"gold_pages": 0, "page_hits_at_5": 0, "page_hits_at_10": 0,
               "gold_phrase_chunks": 0, "phrase_hits_at_5": 0, "phrase_hits_at_10": 0,
               "latency_ms": [], "questions": 0}
        for mode in MODES
    }
    group_counts: dict[str, int] = {}
    for group, items in groups.items():
        group_counts[group] = len(items)
        for item in items:
            if not item.get("evidence"):
                continue
            for mode in MODES:
                started = time.perf_counter()
                rows = retrieve(database, item["question"], limit=10,
                                source_type="original_pdf", mode=mode, artifact=artifact)
                elapsed = (time.perf_counter() - started) * 1000
                stats = accum[mode]
                stats["latency_ms"].append(elapsed)
                stats["questions"] += 1
                stats["gold_pages"] += len(item["evidence"])
                stats["gold_phrase_chunks"] += len(item["evidence"])
                p5, q5 = _targets(rows, item["evidence"], 5)
                p10, q10 = _targets(rows, item["evidence"], 10)
                stats["page_hits_at_5"] += p5
                stats["page_hits_at_10"] += p10
                stats["phrase_hits_at_5"] += q5
                stats["phrase_hits_at_10"] += q10

    variants = {}
    for mode, stats in accum.items():
        pages = stats["gold_pages"]
        phrases = stats["gold_phrase_chunks"]
        latencies = stats["latency_ms"]
        variants[mode] = {
            "questions": stats["questions"],
            "gold_page_slots": pages,
            "page_recall_at_5": round(stats["page_hits_at_5"] / pages, 6) if pages else 0.0,
            "page_recall_at_10": round(stats["page_hits_at_10"] / pages, 6) if pages else 0.0,
            "gold_phrase_chunk_slots": phrases,
            "phrase_chunk_recall_at_5": round(stats["phrase_hits_at_5"] / phrases, 6) if phrases else 0.0,
            "phrase_chunk_recall_at_10": round(stats["phrase_hits_at_10"] / phrases, 6) if phrases else 0.0,
            "mean_latency_ms": round(statistics.fmean(latencies), 3) if latencies else 0.0,
            "p95_latency_ms": percentile95(latencies),
        }

    report = {
        "schema_version": 1,
        "dataset_role": "public_development_diagnostic",
        "created_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_groups": list(GROUPS),
        "question_counts_by_group": group_counts,
        "answerable_question_count": sum(group_counts.values()),
        "public_pdf_count": len(selected),
        "public_source_manifest_sha256": source_hashes,
        "public_gold_sha256_local_only": gold_hashes,
        "retrieval_modes": list(MODES),
        "variants": variants,
        "latency_scope": "warm retrieval calls after index construction and local model load; excludes PDF parsing and index/model startup",
        "external_model_calls": 0,
        "local_embedding_model": "BAAI/bge-small-zh-v1.5",
        "local_embedding_model_revision": "7999e1d3359715c523056ef9478215996d62a620",
        "answer_correctness_evaluated": False,
        "unanswerable_refusal_evaluated": False,
        "not_measured": [
            "LLM reranker, generation, Reflect, token cost, and external-model latency",
            "answer correctness and unanswerable refusal; this is retrieval-only",
        ],
        "limitations": [
            "仅 16 道已见公开开发题，不是盲测，不外推到 50 题或生产语料。",
            "Recall 仅衡量 gold 页槽与 gold 短语 chunk 覆盖，不等于答案正确率。",
            "BGE 在本机 CPU 离线运行；延迟不含部署、网络或生成端。",
            "检索延迟在索引建成且本地模型加载后测量，不含 PDF 解析、建索引和模型启动。",
            "报告不包含题面、gold 引文、文档文本或本机绝对路径。",
        ],
    }
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True,
                        help="New isolated directory for a public-only index; never reused or cleaned")
    parser.add_argument("--output", type=Path, required=True,
                        help="Sanitized aggregate report path")
    parser.add_argument("--prepare-index-only", action="store_true",
                        help="Build the public-only PDF index, without loading BGE")
    parser.add_argument("--evaluate-existing-index", action="store_true",
                        help="Evaluate an existing isolated public-only index")
    args = parser.parse_args()
    work_dir = args.work_dir if args.work_dir.is_absolute() else ROOT / args.work_dir
    output = args.output if args.output.is_absolute() else ROOT / args.output
    work_dir = work_dir.resolve()
    output = output.resolve()
    if ROOT.resolve() not in work_dir.parents or ROOT.resolve() not in output.parents:
        raise ValueError("work directory and report must remain inside the repository")
    if args.prepare_index_only and args.evaluate_existing_index:
        parser.error("index preparation and evaluation-only modes are mutually exclusive")
    if args.prepare_index_only:
        result = prepare_public_index(work_dir)
        print(json.dumps({"prepared_public_pdf_count": result["added"],
                          "public_source_manifest_sha256": result["source_manifest_sha256"]},
                         ensure_ascii=False, indent=2))
        return
    result = run(work_dir, output, prepare_index=not args.evaluate_existing_index)
    print(json.dumps({"output": output.relative_to(ROOT.resolve()).as_posix(),
                      "answerable_question_count": result["answerable_question_count"],
                      "variants": result["variants"],
                      "external_model_calls": 0}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
