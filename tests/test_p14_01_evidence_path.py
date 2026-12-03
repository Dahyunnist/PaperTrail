from scripts import evaluate_p14_01_evidence_path as runner


def test_p14_01_selects_sample_size_and_both_rates_without_model_calls(tmp_path):
    report_path = tmp_path / "p14-01-evidence.json"
    report = runner.run(report_path)

    assert report["status"] == "passed"
    assert report["case_id"] == "P14-01"
    assert report["model_calls"] == 0
    assert report["expected_evidence_count"] == 3
    assert report["selected_expected_evidence_count"] == 3
    assert report["multi_fact_evidence_rule_applied"] is True
    assert report["answer_correctness_evaluated"] is False
    assert report["generation_or_review_evaluated"] is False
    rendered = report_path.read_text(encoding="utf-8")
    assert '"quote"' not in rendered
    assert "expected_answer" not in rendered

