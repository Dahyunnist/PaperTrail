import pytest

from papertrail import semantic
from scripts.ablate_pt5_pt14_rrf_fusion import (
    CANDIDATE_POOL, RANK_CONSTANTS, WEIGHT_PAIRS, _arm_name,
)


def _row(chunk_id: str) -> dict:
    return {"chunk_id": chunk_id, "rank_score": 0.0, "retrieval_signals": []}


def test_rrf_weight_grid_is_fixed_and_names_are_unique():
    names = [_arm_name(*pair, constant)
             for pair in WEIGHT_PAIRS for constant in RANK_CONSTANTS]

    assert CANDIDATE_POOL == 50
    assert WEIGHT_PAIRS == ((1.0, 1.0), (2.0, 1.0), (1.0, 2.0))
    assert RANK_CONSTANTS == (20, 60, 100)
    assert len(names) == len(set(names)) == 9


def test_rrf_weight_changes_are_generic_not_query_specific():
    lexical = [_row("shared"), _row("lexical-only")]
    dense = [_row("shared"), _row("dense-only")]

    equal = semantic._fuse_bge_rrf(
        lexical, dense, 3, bm25_weight=1, bge_weight=1, rank_constant=60)
    lexical_weighted = semantic._fuse_bge_rrf(
        lexical, dense, 3, bm25_weight=2, bge_weight=1, rank_constant=60)
    dense_weighted = semantic._fuse_bge_rrf(
        lexical, dense, 3, bm25_weight=1, bge_weight=2, rank_constant=60)

    assert equal[0]["chunk_id"] == "shared"
    lexical_scores = {row["chunk_id"]: row["rank_score"] for row in lexical_weighted}
    dense_scores = {row["chunk_id"]: row["rank_score"] for row in dense_weighted}
    assert lexical_scores["lexical-only"] > lexical_scores["dense-only"]
    assert dense_scores["dense-only"] > dense_scores["lexical-only"]


def test_rrf_rank_constant_and_default_contract():
    lexical = [_row("a"), _row("b")]
    dense = [_row("b"), _row("a")]

    default = semantic._fuse_bge_rrf(lexical, dense, 2)
    explicit = semantic._fuse_bge_rrf(
        lexical, dense, 2, bm25_weight=2, bge_weight=1, rank_constant=60)
    small_constant = semantic._fuse_bge_rrf(
        lexical, dense, 2, bm25_weight=2, bge_weight=1, rank_constant=0)

    assert [(r["chunk_id"], r["rank_score"]) for r in default] == [
        (r["chunk_id"], r["rank_score"]) for r in explicit]
    assert [row["chunk_id"] for row in small_constant] == ["a", "b"]
    for invalid in (-1, 1.5, True):
        with pytest.raises(ValueError, match="rank_constant"):
            semantic._fuse_bge_rrf(lexical, dense, 2, rank_constant=invalid)
    for invalid in (0, -1, float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match="weights"):
            semantic._fuse_bge_rrf(
                lexical, dense, 2, bm25_weight=invalid, bge_weight=1)
