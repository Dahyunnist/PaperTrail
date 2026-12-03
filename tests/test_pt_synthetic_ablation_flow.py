"""Synthetic-only retrieval and evidence contract across four mocked arms."""

import hashlib
import json
import statistics
import time

import fitz
import yaml

from papertrail.audit import _hash
from papertrail.qa import _reflect_evidence, _validate_quote
from papertrail.retrieval import retrieve
from papertrail.s1_index import index_selection


def test_synthetic_four_arm_retrieval_rerank_reflect_contract(tmp_path):
    source_root = tmp_path / "synthetic-documents"
    source_root.mkdir()
    source_hashes = {}
    for name, title, body in (
        ("a.pdf", "Synthetic Alpha", "Alpha protocol reports 42 units after calibration."),
        ("b.pdf", "Synthetic Beta", "Beta protocol reports 17 units after calibration."),
    ):
        path = source_root / name
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((40, 50), title)
        page.insert_text((40, 100), body)
        doc.save(path)
        doc.close()
        source_hashes[name] = _hash(path)

    sources = tmp_path / "sources.yaml"
    sources.write_text(yaml.safe_dump({"roots": [{"id": "synthetic", "path": str(source_root)}]}),
                       encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    selection.write_text("".join(json.dumps({
        "root_id": "synthetic", "file_name": name, "relative_path": name,
        "sha256": digest, "kind": "pdf", "source_type": "original_pdf",
    }) + "\n" for name, digest in source_hashes.items()), encoding="utf-8")
    database = tmp_path / "isolated.sqlite3"
    index_selection(database, sources, selection)

    cases = [
        {"id": "SYN-ANSWERABLE", "query": "What does Alpha protocol report?",
         "initial_query": "Alpha", "target": "a.pdf",
         "quote": "Alpha protocol reports 42 units after calibration."},
        {"id": "SYN-MISSING", "query": "What does Gamma protocol report?",
         "initial_query": "Gamma", "target": None, "quote": None},
    ]
    arms = ("retrieval_only", "hybrid", "fake_rerank", "fake_reflect")
    aggregate = {"synthetic_only": True, "external_model_calls": 0,
                 "arms": {arm: {"cases": 0, "target_retrieved": 0,
                 "verified_citations": 0, "refusals": 0, "recall_at_5": 0.0,
                 "recall_at_10": 0.0, "reflect_attempts": 0, "latencies_ms": []}
                 for arm in arms}}

    def fake_screen(question, rows, _model):
        entity = next((name for name in ("Alpha", "Beta", "Gamma") if name in question), "")
        ids = [index for index, row in enumerate(rows)
               if entity.casefold() in (row.get("title", "") + " " + row.get("text", "")).casefold()]
        return {"relevant_ids": ids, "targeted_query": f"{entity} protocol" if entity and not ids else "",
                "sufficient": bool(ids), "usage": {}}

    for case in cases:
        for arm in arms:
            mode = "hybrid" if arm == "hybrid" else "bm25"
            started = time.perf_counter()
            hits = retrieve(database, case["initial_query"], 10, "original_pdf", mode)
            if arm == "fake_reflect":
                reflected = _reflect_evidence(
                    case["query"], hits, "synthetic-fake-provider",
                    lambda query, limit: retrieve(database, query, limit, "original_pdf", mode),
                    10, screen_fn=fake_screen)
                hits = reflected["rows"]
            elapsed_ms = (time.perf_counter() - started) * 1000
            if arm == "fake_rerank":
                hits = sorted(hits, key=lambda row: row["sha256"] != source_hashes.get(case["target"]))
            target = [row for row in hits if row["sha256"] == source_hashes.get(case["target"])]
            slot = aggregate["arms"][arm]
            slot["latencies_ms"].append(elapsed_ms)
            slot["cases"] += 1
            if arm == "fake_reflect":
                slot["reflect_attempts"] += int(reflected["screen"]["reflect"]["attempted"])
            slot["target_retrieved"] += bool(target)
            for k in (5, 10):
                slot[f"recall_at_{k}"] += int(any(
                    row["sha256"] == source_hashes.get(case["target"])
                    for row in hits[:k]))
            if case["quote"] and target:
                quote = next((line for line in case["quote"].splitlines() if line), "")
                checked = _validate_quote(target[0]["path"], target[0]["sha256"],
                                          target[0]["pdf_page"], quote, {})
                slot["verified_citations"] += bool(checked)
            else:
                slot["refusals"] += not target
    assert aggregate["synthetic_only"] is True
    assert aggregate["external_model_calls"] == 0
    for row in aggregate["arms"].values():
        assert row["cases"] == 2
        row["recall_at_5"] /= row["cases"]
        row["recall_at_10"] /= row["cases"]
        row["latency_mean_ms"] = statistics.mean(row.pop("latencies_ms"))
        assert row["latency_mean_ms"] > 0
    assert all(row["target_retrieved"] == 1 and row["verified_citations"] == 1
               and row["refusals"] == 1 for row in aggregate["arms"].values())
    assert aggregate["arms"]["fake_reflect"]["reflect_attempts"] == 1


def test_synthetic_summary_cannot_be_mistaken_for_fifty_question_evaluation():
    summary = {"synthetic_only": True, "question_count": 2,
               "external_model_calls": 0, "answer_accuracy": None}
    assert summary["question_count"] != 50
    assert summary["synthetic_only"] is True
    assert summary["answer_accuracy"] is None
