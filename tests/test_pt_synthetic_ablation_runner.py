import json

import pytest

from scripts.reproduce_pt_synthetic_ablation import run


def test_reproducible_four_arm_report_is_synthetic_and_refuses_overwrite(tmp_path):
    output = tmp_path / "report.json"
    report = run(output)
    persisted = json.loads(output.read_text(encoding="utf-8"))

    assert report == persisted
    assert report["synthetic_only"] is True
    assert report["external_model_calls"] == 0
    assert report["answer_accuracy"] is None
    assert report["question_count"] == 2
    assert len(report["manifest_sha256"]) == 64
    assert set(report["arms"]) == {
        "retrieval_only", "hybrid", "deterministic_rerank", "citation_check"
    }
    for arm in report["arms"].values():
        assert arm["sample_count"] == 2
        assert 0 <= arm["recall_at_5"] <= 1
        assert 0 <= arm["recall_at_10"] <= 1
        assert arm["verified_citations"] == 1
        assert arm["correct_abstentions"] == 1
        assert arm["mean_latency_ms"] > 0

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        run(output)
