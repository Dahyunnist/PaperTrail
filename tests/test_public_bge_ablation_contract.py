import json

from scripts.evaluate_pt_public_bge_ablation import (
    PUBLIC_50_GROUPS,
    ROOT,
    _public_inputs,
    _targets,
    percentile95,
)


def test_public_inputs_accept_only_hash_verified_development_papers():
    selected, manifests, _ = _public_inputs()

    assert set(manifests) == {"pt7", "pt8", "pt10", "pt11"}
    assert len(selected) == 12
    assert all(row["kind"] == "pdf" for row in selected)
    assert all(row["source_type"] == "original_pdf" for row in selected)
    assert all(row["sha256"] for row in selected)


def test_full_public_50_diagnostic_is_explicitly_exposed_and_manifest_bound():
    selected, manifests, _ = _public_inputs(PUBLIC_50_GROUPS, allow_exposed=True)

    assert len(PUBLIC_50_GROUPS) == 10
    assert len(selected) == 30
    assert len(manifests) == 10
    assert all(row["sha256"] for row in selected)


def test_holdouts_are_rejected_by_default():
    try:
        _public_inputs(("pt6",))
    except ValueError as exc:
        assert "not a development group" in str(exc)
    else:
        raise AssertionError("test_holdout was accepted by the development runner")


def test_50_question_report_keeps_exposed_sample_boundary_and_aggregate_only():
    report_path = ROOT / "evals/pt5-pt14-public-50-bge-ablation-20261202.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["dataset_role"] == "public_exposed_mixed_diagnostic"
    assert report["total_question_count"] == 50
    assert report["answerable_question_count"] == 45
    assert report["public_pdf_count"] == 30
    assert report["external_model_calls"] == 0
    assert "pt15" not in report["source_groups"]
    assert "pt17" not in report["source_groups"]
    assert "PT6/PT9/PT12" in report["limitations"][0]
    serialized = report_path.read_text(encoding="utf-8")
    assert str(ROOT) not in serialized
    assert '"question":' not in serialized
    assert '"quote":' not in serialized
    assert '"text":' not in serialized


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
