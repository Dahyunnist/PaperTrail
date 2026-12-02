from scripts.evaluate_pt_public_bge_ablation import (
    _public_inputs,
    _targets,
    percentile95,
)


def test_public_inputs_accept_only_hash_verified_development_papers():
    selected, manifests = _public_inputs()

    assert set(manifests) == {"pt7", "pt8", "pt10", "pt11"}
    assert len(selected) == 12
    assert all(row["kind"] == "pdf" for row in selected)
    assert all(row["source_type"] == "original_pdf" for row in selected)
    assert all(row["sha256"] for row in selected)


def test_page_and_phrase_slots_are_scored_separately():
    rows = [
        {"sha256": "a", "pdf_page": 2, "text": "gold phrase appears here"},
        {"sha256": "b", "pdf_page": 4, "text": "different content"},
    ]
    evidence = [
        {"sha256": "a", "pdf_page": 2, "quote": "gold phrase"},
        {"sha256": "b", "pdf_page": 4, "quote": "missing phrase"},
        {"sha256": "c", "pdf_page": 1, "quote": "not retrieved"},
    ]

    assert _targets(rows, evidence, 1) == (1, 1)
    assert _targets(rows, evidence, 2) == (2, 1)


def test_p95_uses_nearest_rank():
    assert percentile95([1.0, 2.0, 3.0, 4.0]) == 4.0
    assert percentile95([]) == 0.0
