import json

import pytest

from scripts.reproduce_pt_synthetic_ablation import _manifest_hash, run


def test_reproducible_four_arm_report_is_synthetic_and_refuses_overwrite(tmp_path):
    output = tmp_path / "report.json"
    report = run(output)
    persisted = json.loads(output.read_text(encoding="utf-8"))

    assert report == persisted
    assert report["synthetic_only"] is True
    assert report["external_model_calls"] == 0
    assert report["answer_accuracy"] is None
    assert report["schema_version"] == 2
    assert report["suite_id"] == "pt-synthetic-four-arm-contract-v2"
    assert report["question_count"] == 3
    assert len(report["manifest_sha256"]) == 64
    assert report["manifest_sha256"] == _manifest_hash()
    assert set(report["arms"]) == {
        "retrieval_only", "hybrid", "deterministic_rerank", "fake_reflect"
    }
    for arm in report["arms"].values():
        assert arm["sample_count"] == 3
        assert 0 <= arm["recall_at_5"] <= 1
        assert 0 <= arm["recall_at_10"] <= 1
        assert arm["verified_citations"] >= 1
        assert arm["answerable_count"] == 2
        assert arm["unanswerable_count"] == 1
        assert arm["correct_abstentions"] == 1
        assert arm["mean_latency_ms"] > 0
        assert arm["citation_verification_rate"] == arm["verified_citations"] / arm["answerable_count"]
        assert arm["correct_abstention_rate"] == 1

    reflect = report["arms"]["fake_reflect"]
    baseline = report["arms"]["retrieval_only"]
    assert reflect["reflect_attempts"] == 2
    assert reflect["reflect_recovered_cases"] == 1
    assert reflect["reflect_failed_retries"] == 1
    assert reflect["recall_at_5"] > baseline["recall_at_5"]
    assert report["not_measured"] == [
        "real_model_rerank", "real_model_reflect", "answer_accuracy", "token_cost"]
    assert set(report["arm_definitions"]) == set(report["arms"])
    assert "SHA-256" in report["shared_checks"]["citation"]
    assert "synthetic entity" in report["shared_checks"]["synthetic_refusal"]
    serialized = output.read_text(encoding="utf-8")
    assert '"question":' not in serialized
    assert '"quote":' not in serialized
    assert '"text":' not in serialized
    assert "Alpha protocol reports 42 units after calibration." not in serialized
    assert "What does Beta protocol report?" not in serialized

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        run(output)
