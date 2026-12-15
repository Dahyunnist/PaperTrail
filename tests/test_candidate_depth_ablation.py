from scripts.ablate_pt5_pt14_hybrid_candidate_depth import _scores


def test_recall_at_ten_excludes_targets_ranked_after_ten():
    records = [
        {"arms": {"hybrid_rrf_depth_50": {
            "page_rank_within_pool": page_rank,
            "phrase_chunk_rank_within_pool": phrase_rank,
        }}}
        for page_rank, phrase_rank in ((1, 11), (10, 10), (11, 1), (None, None))
    ]

    result = _scores(records, "hybrid_rrf_depth_50", 50, len(records))

    assert result["page_hits_at_5"] == 1
    assert result["page_hits_at_10"] == 2
    assert result["phrase_chunk_hits_at_5"] == 1
    assert result["phrase_chunk_hits_at_10"] == 2
