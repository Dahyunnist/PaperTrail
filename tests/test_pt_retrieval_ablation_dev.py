from scripts.evaluate_pt_retrieval_ablation_dev import _summary_only_report


def test_summary_only_report_keeps_aggregates_and_drops_question_gold():
    source = {
        "scope": {"answerable_questions": 1, "model_calls": 0},
        "variants": {"bm25@20": {"gold_pages": 1, "page_hits": 1}},
        "groups": [{"questions": [{
            "question": "private question text",
            "targets": [{"quote": "private gold quote", "sha256": "source hash"}],
        }]}],
    }

    result = _summary_only_report(source)

    assert result["scope"] == source["scope"]
    assert result["variants"] == source["variants"]
    assert "groups" not in result
