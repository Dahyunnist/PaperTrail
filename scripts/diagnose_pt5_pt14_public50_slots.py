"""Write a local-only, redacted BM25 slot diagnostic for the exposed public 50Q set."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from papertrail.access import authorized_version_ids
from papertrail.gold import _normalize_excerpt
from papertrail.retrieval import _rows, retrieve
from papertrail import semantic

GROUPS = tuple(f"pt{number}" for number in range(5, 15))
DATE = "20261023"
BM25_LIMIT = 10
MODES = ("bm25", "bge", "hybrid_bge")
REPORT_PATH = ROOT / "reports/pt5-pt14-public-50-retest-f26d23a188334e8eab24b1cc159945e8.json"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _opaque(value: str) -> str:
    return _sha(value.encode("utf-8"))[:20]


def _inside_tmp(path: Path) -> bool:
    tmp_root = (ROOT / ".tmp").resolve()
    resolved = path.resolve()
    return resolved != tmp_root and tmp_root in resolved.parents


def _manifest_path(group: str) -> Path:
    public = ROOT / "evals" / f"{group}-public-source-manifest-{DATE}.json"
    heldout = ROOT / "evals" / f"{group}-heldout-source-manifest-{DATE}.json"
    return public if public.is_file() else heldout


def _inputs() -> tuple[list[dict[str, Any]], dict[str, Path], dict[str, str], dict[str, str]]:
    items: list[dict[str, Any]] = []
    pdf_by_sha: dict[str, Path] = {}
    manifest_hashes: dict[str, str] = {}
    gold_hashes: dict[str, str] = {}
    for group in GROUPS:
        manifest_path = _manifest_path(group)
        manifest_raw = manifest_path.read_bytes()
        manifest = json.loads(manifest_raw)
        if manifest.get("license") != "CC BY 4.0":
            raise ValueError(f"{group} lacks registered public license")
        if manifest.get("dataset_role") not in (None, "development", "test_holdout"):
            raise ValueError(f"{group} has unsupported dataset role")
        manifest_hashes[group] = _sha(manifest_raw)
        for source in manifest.get("sources", []):
            pdf = (ROOT / source["local_pdf"]).resolve()
            if ROOT.resolve() not in pdf.parents or not pdf.is_file():
                raise ValueError(f"{group} has a missing or out-of-repository PDF")
            digest = _sha(pdf.read_bytes())
            if digest != source.get("local_pdf_sha256"):
                raise ValueError(f"{group} source PDF hash mismatch")
            pdf_by_sha[digest] = pdf
        gold_path = (ROOT / manifest["gold_file"]).resolve()
        if ROOT.resolve() not in gold_path.parents or not gold_path.is_file():
            raise ValueError(f"{group} has a missing or out-of-repository gold file")
        gold_raw = gold_path.read_bytes()
        if _sha(gold_raw) != manifest.get("gold_sha256"):
            raise ValueError(f"{group} gold hash mismatch")
        gold_hashes[group] = _sha(gold_raw)
        group_items = [json.loads(line) for line in gold_raw.decode("utf-8").splitlines() if line.strip()]
        if len(group_items) != manifest.get("question_count"):
            raise ValueError(f"{group} question count mismatch")
        items.extend(group_items)
    if len(items) != 50 or sum(not item.get("abstain") for item in items) != 45:
        raise ValueError("public 50Q diagnostic set changed")
    return items, pdf_by_sha, manifest_hashes, gold_hashes


def _rank(rows: list[dict[str, Any]], evidence: dict[str, Any]) -> tuple[int | None, int | None]:
    page_rank = phrase_rank = None
    phrase = _normalize_excerpt(evidence["quote"])
    for rank, row in enumerate(rows, 1):
        same_page = row.get("sha256") == evidence["sha256"] and row.get("pdf_page") == evidence["pdf_page"]
        if same_page and page_rank is None:
            page_rank = rank
        if same_page and phrase and phrase in _normalize_excerpt(row.get("text", "")):
            phrase_rank = rank
            break
    return page_rank, phrase_rank


def _slot_record(question_id: str, slot_number: int, evidence: dict[str, Any],
                 phrase_chunks: list[dict[str, Any]], page_has_quote: bool,
                 arm_rows: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    return {
        "question_id": _opaque(question_id),
        "slot_id": _opaque(f"{question_id}\0{slot_number}"),
        "target_page_id": _opaque(f"{evidence['sha256']}\0{evidence['pdf_page']}"),
        "target_chunk_ids": sorted(_opaque(row["chunk_id"]) for row in phrase_chunks),
        "parsed_page_contains_phrase": page_has_quote,
        "indexed_chunk_contains_phrase": bool(phrase_chunks),
        "arms": {mode: {"page_rank_at_10": _rank(arm_rows[mode], evidence)[0],
                         "phrase_chunk_rank_at_10": _rank(arm_rows[mode], evidence)[1]}
                 for mode in MODES},
    }


def run(database: Path, output: Path) -> dict[str, Any]:
    import pymupdf

    database = database.resolve()
    output = output.resolve()
    if not _inside_tmp(database) or not database.is_file():
        raise ValueError("database must be an existing isolated file under repository .tmp")
    if not _inside_tmp(output):
        raise ValueError("diagnostic output must be under repository .tmp")
    if output.exists():
        raise FileExistsError("refusing to overwrite diagnostic output")

    items, pdf_by_sha, manifest_hashes, gold_hashes = _inputs()
    baseline = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    if (manifest_hashes != baseline.get("public_source_manifest_sha256")
            or gold_hashes != baseline.get("public_gold_sha256_local_only")):
        raise ValueError("public 50Q manifests/gold no longer match the frozen baseline")
    model_revision = baseline.get("local_embedding_model_revision")
    model_dir = Path(semantic._model_path()).resolve()
    if not model_dir.is_dir() or model_dir.name != model_revision:
        raise RuntimeError("the frozen local BGE revision is not available offline")

    index_rows = _rows(database)
    chunks: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in index_rows:
        chunks.setdefault((row["sha256"], row["page_number"]), []).append(row)
    with sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True) as conn:
        total_versions = conn.execute(
            "SELECT count(*) FROM paper_versions WHERE source_type='original_pdf'").fetchone()[0]
    allowed_versions = authorized_version_ids(database, "local-dev")

    page_cache: dict[tuple[str, int], str] = {}
    records: list[dict[str, Any]] = []
    aggregate: dict[str, Any] = {
        mode: {"page_hits_at_5": 0, "page_hits_at_10": 0,
               "phrase_hits_at_5": 0, "phrase_hits_at_10": 0}
        for mode in MODES
    }
    aggregate.update({"slots": 0, "page_text_misses": 0, "chunk_text_misses": 0})
    encode_counts = {"calls": 0, "encoded_texts": 0}
    original_encode = semantic._encode

    def tracked_encode(texts: list[str]):
        encode_counts["calls"] += 1
        encode_counts["encoded_texts"] += len(texts)
        return original_encode(texts)

    semantic._encode = tracked_encode
    try:
        for item in items:
            if item.get("abstain") or not item.get("evidence"):
                continue
            arm_rows = {mode: retrieve(database, item["question"], limit=BM25_LIMIT,
                                       source_type="original_pdf", mode=mode)
                        for mode in MODES}
            for slot_number, evidence in enumerate(item["evidence"]):
                aggregate["slots"] += 1
                page_key = (evidence["sha256"], evidence["pdf_page"])
                if page_key not in page_cache:
                    doc = pymupdf.open(pdf_by_sha[evidence["sha256"]])
                    page_cache[page_key] = _normalize_excerpt(
                        doc[evidence["pdf_page"] - 1].get_text("text"))
                    doc.close()
                phrase = _normalize_excerpt(evidence["quote"])
                page_has_quote = bool(phrase and phrase in page_cache[page_key])
                phrase_chunks = [row for row in chunks.get(page_key, [])
                                 if phrase and phrase in _normalize_excerpt(row["body"])]
                aggregate["page_text_misses"] += int(not page_has_quote)
                aggregate["chunk_text_misses"] += int(not phrase_chunks)
                record = _slot_record(str(item["id"]), slot_number, evidence,
                                      phrase_chunks, page_has_quote, arm_rows)
                records.append(record)
                for mode in MODES:
                    arm_rank = record["arms"][mode]
                    aggregate[mode]["page_hits_at_5"] += int(
                        arm_rank["page_rank_at_10"] is not None
                        and arm_rank["page_rank_at_10"] <= 5)
                    aggregate[mode]["page_hits_at_10"] += int(
                        arm_rank["page_rank_at_10"] is not None)
                    aggregate[mode]["phrase_hits_at_5"] += int(
                        arm_rank["phrase_chunk_rank_at_10"] is not None
                        and arm_rank["phrase_chunk_rank_at_10"] <= 5)
                    aggregate[mode]["phrase_hits_at_10"] += int(
                        arm_rank["phrase_chunk_rank_at_10"] is not None)
    finally:
        semantic._encode = original_encode

    if aggregate["slots"] != 59:
        raise ValueError("public evidence slot count changed")
    denominator = aggregate["slots"]
    arm_metrics = {
        mode: {**aggregate[mode],
               "page_recall_at_5": round(aggregate[mode]["page_hits_at_5"] / denominator, 6),
               "page_recall_at_10": round(aggregate[mode]["page_hits_at_10"] / denominator, 6),
               "phrase_chunk_recall_at_5": round(aggregate[mode]["phrase_hits_at_5"] / denominator, 6),
               "phrase_chunk_recall_at_10": round(aggregate[mode]["phrase_hits_at_10"] / denominator, 6)}
        for mode in MODES
    }
    report = {
        "schema_version": 1,
        "artifact_type": "redacted_public_50_slot_diagnostic",
        "dataset_role": "public_exposed_mixed_diagnostic",
        "question_count": 50,
        "answerable_question_count": 45,
        "evidence_slot_count": denominator,
        "manifest_sha256": manifest_hashes,
        "gold_sha256_local_only": gold_hashes,
        "external_model_calls": 0,
        "local_embedding_model": baseline.get("local_embedding_model"),
        "local_embedding_model_revision": model_revision,
        "local_embedding_inference_calls": encode_counts["calls"],
        "local_embedding_encoded_texts": encode_counts["encoded_texts"],
        "gold_or_question_text_in_report": False,
        "acl": {"principal": "local-dev", "original_pdf_versions": total_versions,
                "authorized_versions": len(allowed_versions),
                "excluded_versions": total_versions - len(allowed_versions)},
        "aggregate": {"slot_count": denominator,
                      "page_text_misses": aggregate["page_text_misses"],
                      "chunk_text_misses": aggregate["chunk_text_misses"],
                      "arms": arm_metrics},
        "diagnostic_boundary": "Local BGE inference only; no external model/API. Public question and gold text stay local and are omitted from this report.",
        "records": records,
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
                      "external_model_calls": report["external_model_calls"],
                      "local_embedding_inference_calls": report["local_embedding_inference_calls"],
                      "aggregate": report["aggregate"]}, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
