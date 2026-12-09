from pathlib import Path

import numpy as np

from papertrail import semantic


def test_p14_like_synthetic_rerank_keeps_three_required_chunks_across_two_pages(monkeypatch):
    rows = [
        {"chunk_id": "syn-page1-a", "sha256": "a" * 64, "pdf_page": 1,
         "text_origin": "native_text", "text": "SYNTH_A sample count 40",
         "retrieval_signals": ["bm25", "bge"]},
        {"chunk_id": "syn-page1-b", "sha256": "a" * 64, "pdf_page": 1,
         "text_origin": "native_text", "text": "SYNTH_B failure rate 2.5 percent",
         "retrieval_signals": ["bm25", "bge"]},
        {"chunk_id": "syn-page2-c", "sha256": "a" * 64, "pdf_page": 2,
         "text_origin": "native_text", "text": "SYNTH_C overall rate 6.25 percent",
         "retrieval_signals": ["bm25", "bge"]},
    ]
    monkeypatch.setattr(semantic, "hybrid_bge_search", lambda *_args, **_kwargs: rows)
    monkeypatch.setattr(semantic, "_load", lambda *_args: {
        "rows": [{"chunk_id": row["chunk_id"]} for row in rows],
        "vectors": np.asarray([[0.9, 0.0], [0.8, 0.0], [0.7, 0.0]], dtype=np.float32),
    })
    monkeypatch.setattr(semantic, "_encode", lambda *_args: np.asarray([[1.0, 0.0]], dtype=np.float32))

    # Prior page-level dedup retained only the first of two distinct page-1 spans.
    prior_page_dedup = semantic._unique_page_rows(rows, 3)
    assert len(prior_page_dedup) == 2
    assert {row["chunk_id"] for row in prior_page_dedup} != {row["chunk_id"] for row in rows}

    repaired = semantic.hybrid_bge_dense_rerank_search(Path("synthetic.sqlite3"), "synthetic query", limit=3)

    assert [row["chunk_id"] for row in repaired] == ["syn-page1-a", "syn-page1-b", "syn-page2-c"]
    assert len({row["chunk_id"] for row in repaired}) == 3
