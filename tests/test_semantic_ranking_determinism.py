import numpy as np

from papertrail import semantic


def _row(chunk_id: str, paper_id: str) -> dict:
    return {
        "chunk_id": chunk_id,
        "version_id": f"version-{paper_id}",
        "paper_id": paper_id,
        "sha256": ("a" if paper_id == "paper-a" else "b") * 64,
        "source_type": "original_pdf",
        "title": paper_id,
        "section_title": "results",
        "page_number": 1,
        "absolute_path": f"/synthetic/{paper_id}.pdf",
        "parse_status": "parsed",
        "text_origin": "native_text",
        "body": f"synthetic evidence {chunk_id}",
    }


def test_bge_equal_scores_have_stable_cross_document_order(monkeypatch, tmp_path):
    rows = [_row("chunk-c", "paper-c"), _row("chunk-a", "paper-a"),
            _row("chunk-b", "paper-b")]
    bundle = {"rows": rows, "vectors": np.asarray([[1.0, 0.0]] * 3, dtype=np.float32)}
    monkeypatch.setattr(semantic, "_load", lambda *_args: bundle)
    monkeypatch.setattr(semantic, "_encode", lambda *_args: np.asarray([[1.0, 0.0]], dtype=np.float32))
    monkeypatch.setattr(semantic, "authorized_version_ids",
                        lambda *_args: {"version-paper-a", "version-paper-b", "version-paper-c"})

    first = semantic.bge_search(tmp_path / "public.sqlite3", "synthetic query", limit=3,
                                artifact=tmp_path / "unused.joblib")
    bundle["rows"] = list(reversed(rows))
    bundle["vectors"] = np.asarray([[1.0, 0.0]] * 3, dtype=np.float32)
    second = semantic.bge_search(tmp_path / "public.sqlite3", "synthetic query", limit=3,
                                 artifact=tmp_path / "unused.joblib")

    assert [row["chunk_id"] for row in first] == ["chunk-a", "chunk-b", "chunk-c"]
    assert [row["chunk_id"] for row in second] == ["chunk-a", "chunk-b", "chunk-c"]


def test_hybrid_rrf_equal_scores_have_stable_cross_document_order(monkeypatch, tmp_path):
    def source_rows(a_ranks: tuple[int, int], b_ranks: tuple[int, int]):
        def make_list(mode: str, length: int, a_rank: int, b_rank: int):
            rows = []
            for rank in range(1, length + 1):
                if rank == a_rank:
                    rows.append(_row("chunk-a", "paper-a"))
                elif rank == b_rank:
                    rows.append(_row("chunk-b", "paper-b"))
                else:
                    rows.append(_row(f"{mode}-filler-{rank}", f"{mode}-paper-{rank}"))
            return rows

        return (make_list("bm25", 10, a_ranks[0], b_ranks[0]),
                make_list("bge", 30, a_ranks[1], b_ranks[1]))

    bm25, bge = source_rows((3, 30), (10, 10))
    monkeypatch.setattr(semantic, "bm25_search", lambda *_args, **_kwargs: bm25)
    monkeypatch.setattr(semantic, "bge_search", lambda *_args, **_kwargs: bge)
    first = semantic.hybrid_bge_search(tmp_path / "public.sqlite3", "query", limit=2)

    bm25, bge = source_rows((10, 10), (3, 30))
    monkeypatch.setattr(semantic, "bm25_search", lambda *_args, **_kwargs: bm25)
    monkeypatch.setattr(semantic, "bge_search", lambda *_args, **_kwargs: bge)
    second = semantic.hybrid_bge_search(tmp_path / "public.sqlite3", "query", limit=2)

    assert first[0]["rank_score"] == first[1]["rank_score"]
    assert second[0]["rank_score"] == second[1]["rank_score"]
    assert [row["chunk_id"] for row in first] == ["chunk-a", "chunk-b"]
    assert [row["chunk_id"] for row in second] == ["chunk-a", "chunk-b"]


def test_hybrid_bge_candidate_pool_depth_is_explicit_and_default_is_unchanged(monkeypatch, tmp_path):
    seen = []

    def source_search(_db, _query, limit, *_args, **_kwargs):
        seen.append(limit)
        return [_row(f"chunk-{limit}", f"paper-{limit}")]

    monkeypatch.setattr(semantic, "bm25_search", source_search)
    monkeypatch.setattr(semantic, "bge_search", source_search)

    semantic.hybrid_bge_search(tmp_path / "public.sqlite3", "query", limit=10)
    assert seen == [50, 50]
    seen.clear()
    for depth in (10, 20, 50):
        semantic.hybrid_bge_search(tmp_path / "public.sqlite3", "query", limit=10,
                                   candidate_pool_size=depth)
    assert seen == [10, 10, 20, 20, 50, 50]


def test_hybrid_bge_rejects_invalid_candidate_pool_depth(monkeypatch, tmp_path):
    for bad in (True, 0, 9, 10.0):
        try:
            semantic.hybrid_bge_search(tmp_path / "public.sqlite3", "query", limit=10,
                                       candidate_pool_size=bad)
        except ValueError as exc:
            assert "candidate_pool_size" in str(exc)
        else:
            raise AssertionError(f"candidate_pool_size accepted: {bad!r}")
