import ast
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("evaluate_pt2_synthetic", ROOT / "scripts/evaluate_pt2_synthetic.py")
evaluate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evaluate)


def test_frozen_synthetic_fixture_has_full_evidence_coverage(tmp_path):
    result_path = tmp_path / "results.jsonl"
    result = evaluate.run(tmp_path / "fixture", result_path)
    repeated_path = tmp_path / "results-repeated.jsonl"
    repeated = evaluate.run(tmp_path / "fixture", repeated_path)
    rows = [json.loads(line) for line in result_path.read_text(encoding="utf-8").splitlines()]
    repeated_rows = [json.loads(line) for line in repeated_path.read_text(encoding="utf-8").splitlines()]
    assert result["fixture_version"] == "pt2-synthetic-evidence-v1"
    assert len(result["pdf_sha256"]) == 3
    assert len(rows) == len(evaluate.CASES) * 4
    assert {row["method"] for row in rows} == {"bm25", "bm25_expanded", "dense", "rrf"}
    assert all(row["complete_evidence_set"] and not row["missing_evidence"] for row in rows)
    assert all(row["gold_document_ids"] for row in rows)
    assert all(all(hit["rank"] > 0 and isinstance(hit["score"], float) for hit in row["hit_evidence"])
               for row in rows)
    assert result["metrics"]["fixture_only"] is True
    assert result["metrics"]["gold_document_ids_sha256"] == (
        "2ff820a614b272d176445983417d7fbd074d552cdc1c83d09f656ddcfc9b3d04")
    for metrics in result["metrics"]["metrics"].values():
        assert 0 <= metrics["recall@5"] <= metrics["recall@10"] <= 1
        assert 0 <= metrics["answerable_retrieval_accuracy@5"] <= 1
        assert metrics["retrieval_latency_ms_p50"] > 0
        assert metrics["retrieval_latency_ms_p95"] >= metrics["retrieval_latency_ms_p50"]
        assert metrics["token_usage"] is None
    assert result["metrics"]["blocked_arms"]["bge_rrf"].startswith("blocked:")
    assert result["metrics"]["blocked_arms"]["bge_rrf_rerank"].startswith("blocked:")
    assert result["metrics"]["blocked_arms"]["verified_abstention"].startswith("blocked:")
    assert rows == repeated_rows
    assert result["report_sha256"] == repeated["report_sha256"]


def test_frozen_query_set_hash_and_decomposition_trigger():
    assert evaluate.FROZEN_SHA256 == "003e7b11fc8ce3309cc12df140ce408b8f3f42ba58d52a4e093d0832c70a6269"
    from papertrail.qa import _requires_decomposition
    assert _requires_decomposition(evaluate.CASES[2]["query"])


def test_scorer_does_not_count_other_query_gold_as_recall():
    records = [{"case_id": "SYN-01", "method": "bm25",
                "gold_document_ids": ["synthetic-0"],
                "gold_evidence": ["amber calibration protocol"],
                "hit_evidence": [
                    {"evidence": "amber calibration protocol", "rank": 1},
                    {"evidence": "cobalt retention was 73 percent", "rank": 2}]}]
    latency = [{"case_id": "SYN-01", "method": "bm25", "elapsed_ms": 1.0}]

    scored = evaluate.score_results(records, latency)["metrics"]["bm25"]

    assert scored["recall@5"] == scored["recall@10"] == 1.0


def test_expanded_bm25_ties_ignore_source_order(monkeypatch, tmp_path):
    from papertrail import retrieval

    def ranked(a_rank, z_rank, prefix):
        rows = []
        for rank in range(1, 36):
            chunk_id = f"{prefix}-{rank}"
            if rank == a_rank:
                chunk_id = "chunk-a"
            elif rank == z_rank:
                chunk_id = "chunk-z"
            rows.append({"chunk_id": chunk_id})
        return rows

    scenarios = (
        (ranked(3, 10, "exact-1"), ranked(30, 10, "expanded-1")),
        (ranked(10, 3, "exact-2"), ranked(10, 30, "expanded-2")),
    )
    outputs = []
    for exact, expanded in scenarios:
        monkeypatch.setattr(retrieval, "bm25_search", lambda *_args, rows=exact, **_kwargs: rows)
        monkeypatch.setattr(retrieval, "bm25_or_search", lambda *_args, rows=expanded, **_kwargs: rows)
        rows = retrieval._expanded_bm25_search(tmp_path / "synthetic.sqlite3", "amber protocol", 40, None)
        target_order = [row["chunk_id"] for row in rows if row["chunk_id"] in {"chunk-a", "chunk-z"}]
        outputs.append(target_order)

    assert outputs == [["chunk-a", "chunk-z"], ["chunk-a", "chunk-z"]]


def test_rrf_ties_ignore_source_order(monkeypatch, tmp_path):
    from papertrail import retrieval

    first = [{"chunk_id": chunk_id} for chunk_id in ("chunk-z", "chunk-a")]
    second = [{"chunk_id": chunk_id} for chunk_id in ("chunk-a", "chunk-z")]
    monkeypatch.setattr(retrieval, "bm25_search", lambda *_args, **_kwargs: first)
    monkeypatch.setattr(retrieval, "vector_search", lambda *_args, **_kwargs: second)

    forward = retrieval.hybrid_search(
        tmp_path / "synthetic.sqlite3", "query", limit=2,
        bm25_weight=1.0, vector_weight=1.0,
    )
    first.reverse()
    second.reverse()
    reverse = retrieval.hybrid_search(
        tmp_path / "synthetic.sqlite3", "query", limit=2,
        bm25_weight=1.0, vector_weight=1.0,
    )

    assert [row["chunk_id"] for row in forward] == ["chunk-a", "chunk-z"]
    assert [row["chunk_id"] for row in reverse] == ["chunk-a", "chunk-z"]


def test_fixture_runner_has_no_network_capability():
    tree = ast.parse((ROOT / "scripts/evaluate_pt2_synthetic.py").read_text(encoding="utf-8"))
    forbidden = {"requests", "httpx", "urllib", "socket", "aiohttp", "websocket"}
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
    assert not imports.intersection(forbidden)


def test_dense_equal_scores_use_stable_chunk_id_tie_break(monkeypatch, tmp_path):
    import numpy as np
    from papertrail import retrieval

    class Reducer:
        def transform(self, matrix):
            return np.asarray([[1.0]], dtype=np.float32)

    class Vectorizer:
        def transform(self, texts):
            return np.asarray([[1.0]], dtype=np.float32)

    rows = [
        {"version_id": "v1", "chunk_id": "chunk-z", "paper_id": "p1", "sha256": "a" * 64,
         "source_type": "original_pdf", "title": "synthetic", "section_title": "results",
         "page_number": 1, "absolute_path": "/synthetic/z.pdf", "parse_status": "parsed",
         "text_origin": "native_text", "body": "synthetic z"},
        {"version_id": "v1", "chunk_id": "chunk-a", "paper_id": "p1", "sha256": "a" * 64,
         "source_type": "original_pdf", "title": "synthetic", "section_title": "results",
         "page_number": 1, "absolute_path": "/synthetic/a.pdf", "parse_status": "parsed",
         "text_origin": "native_text", "body": "synthetic a"},
    ]
    bundle = {"rows": rows, "reducer": Reducer(), "vectorizer": Vectorizer(),
              "vectors": np.asarray([[1.0], [1.0]], dtype=np.float32)}
    monkeypatch.setattr(retrieval, "_vector_dependencies",
                        lambda: (None, np, None, None, lambda value: value))
    monkeypatch.setattr(retrieval, "_load_index", lambda *_: bundle)
    monkeypatch.setattr(retrieval, "authorized_version_ids", lambda *_: {"v1"})

    hits = retrieval.vector_search(tmp_path / "synthetic.sqlite3", "synthetic query", limit=2,
                                   artifact=tmp_path / "unused.joblib")

    assert [hit["chunk_id"] for hit in hits] == ["chunk-a", "chunk-z"]
    assert [hit["rank_score"] for hit in hits] == [1.0, 1.0]
