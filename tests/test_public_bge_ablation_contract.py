import hashlib
import json
import re
from pathlib import Path

import fitz

from papertrail.gold import _normalize_excerpt

from scripts.evaluate_pt_public_bge_ablation import (
    PUBLIC_50_GROUPS,
    ROOT,
    _public_inputs,
    _select_questions,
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
    assert set(report["source_groups"]) == set(PUBLIC_50_GROUPS)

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


def test_single_agent_15_question_report_is_frozen_and_retrieval_only():
    report_path = ROOT / "evals/pt-single-person-public-dev-2026-12-03.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["public_license"] == "CC BY 4.0"
    assert report["total_question_count"] == 15
    assert report["answerable_question_count"] == 13
    assert report["unanswerable_question_count"] == 2
    assert report["selected_question_ids_sha256"] == (
        "4debf4b1c353238f1babbe1e2dd156111ed52d1c31c223ae2dde9e4194ebd8af"
    )
    assert report["single_agent_review"]["reviewer_count"] == 1
    assert report["single_agent_review"]["verified_public_pdf_count"] == 12
    assert report["single_agent_review"]["verified_evidence_span_count"] == 16
    assert report["single_agent_review"]["evidence_span_failures"] == 0
    assert report["single_agent_review"]["answer_semantic_correctness"] == "not_independently_rejudged"
    assert report["answer_correctness_evaluated"] is False
    assert report["unanswerable_refusal_evaluated"] is False
    assert report["external_model_calls"] == 0
    assert set(report["retrieval_modes"]) == {"bm25", "bge", "hybrid_bge"}
    serialized = report_path.read_text(encoding="utf-8")
    assert str(ROOT) not in serialized
    for forbidden_key in ('"question":', '"expected_answer":', '"quote":', '"text":'):
        assert forbidden_key not in serialized


def test_single_agent_subset_source_pages_and_quotes_match_registered_pdfs():
    selected_ids = {
        "PT7-01", "PT7-02", "PT7-03", "PT7-04", "PT7-05", "PT7-06",
        "PT8-01", "PT8-02", "PT8-03", "PT8-04",
        "PT10-01", "PT10-02", "PT10-03", "PT10-04", "PT11-01",
    }
    checked = 0
    found_ids = set()
    for group in ("pt7", "pt8", "pt10", "pt11"):
        manifest_path = ROOT / "evals" / f"{group}-public-source-manifest-20261023.json"
        manifest_bytes = manifest_path.read_bytes()
        manifest = json.loads(manifest_bytes.decode("utf-8-sig"))
        assert manifest["license"] == "CC BY 4.0"
        assert manifest["dataset_role"] == "development"
        gold_path = ROOT / manifest["gold_file"]
        gold_bytes = gold_path.read_bytes()
        assert hashlib.sha256(gold_bytes).hexdigest() == manifest["gold_sha256"]
        source_by_name = {Path(source["local_pdf"]).name: source for source in manifest["sources"]}
        rows = [json.loads(line) for line in gold_bytes.decode("utf-8-sig").splitlines()
                if line.strip()]
        for row in rows:
            if row["id"] not in selected_ids:
                continue
            found_ids.add(row["id"])
            assert type(row["abstain"]) is bool
            assert row["abstain"] is (not bool(row["evidence"]))
            if not row["abstain"]:
                assert isinstance(row.get("expected_answer"), str) and row["expected_answer"].strip()
            for span in row["evidence"]:
                source = source_by_name[span["file_name"]]
                pdf_path = ROOT / source["local_pdf"]
                assert hashlib.sha256(pdf_path.read_bytes()).hexdigest() == source["local_pdf_sha256"]
                assert span["sha256"] == source["local_pdf_sha256"]
                with fitz.open(pdf_path) as document:
                    page = span["pdf_page"]
                    assert type(page) is int and 1 <= page <= len(document)
                    page_text = document[page - 1].get_text()
                assert _normalize_excerpt(span["quote"]) in _normalize_excerpt(page_text)
                checked += 1
    assert found_ids == selected_ids
    assert checked == 16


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


def test_question_subset_selection_is_exact_and_rejects_bad_ids():
    groups = {
        "pt7": [{"id": "PT7-01"}, {"id": "PT7-06"}],
        "pt8": [{"id": "PT8-01"}],
    }
    selected, flattened = _select_questions(groups, ["PT8-01", "PT7-06"])
    assert [row["id"] for row in flattened] == ["PT7-06", "PT8-01"]
    assert selected["pt7"] == [{"id": "PT7-06"}]
    assert selected["pt8"] == [{"id": "PT8-01"}]

    for invalid in ([], ["PT7-01", "PT7-01"], ["NOT-A-QUESTION"]):
        try:
            _select_questions(groups, invalid)
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid question selection accepted: {invalid}")


def test_public_50_report_is_bound_to_current_jsonl_gold_and_manifest():
    report_path = ROOT / "evals/pt5-pt14-public-50-bge-ablation-20261202.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    answerable_by_group = {}
    unanswerable_by_group = {}
    total_evidence_slots = 0

    for group in report["source_groups"]:
        manifest_path = ROOT / "evals" / f"{group}-public-source-manifest-20261023.json"
        if not manifest_path.is_file():
            manifest_path = ROOT / "evals" / f"{group}-heldout-source-manifest-20261023.json"
        manifest_bytes = manifest_path.read_bytes()
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        gold_path = (ROOT / manifest["gold_file"]).resolve()
        assert ROOT.resolve() in gold_path.parents
        gold_bytes = gold_path.read_bytes()
        assert hashlib.sha256(manifest_bytes).hexdigest() == report["public_source_manifest_sha256"][group]
        assert hashlib.sha256(gold_bytes).hexdigest() == manifest["gold_sha256"]
        assert hashlib.sha256(gold_bytes).hexdigest() == report["public_gold_sha256_local_only"][group]

        items = [json.loads(line) for line in gold_bytes.decode("utf-8").splitlines() if line.strip()]
        assert len(items) == manifest["question_count"]
        assert all(isinstance(item.get("id"), str) and item["id"] for item in items)
        assert all(isinstance(item.get("question"), str) and type(item.get("abstain")) is bool
                   and isinstance(item.get("evidence"), list) for item in items)
        for item in items:
            for slot in item["evidence"]:
                assert isinstance(slot.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", slot["sha256"])
                assert type(slot.get("pdf_page")) is int and slot["pdf_page"] > 0
                assert isinstance(slot.get("quote"), str) and slot["quote"].strip()

        answerable_by_group[group] = sum(not item["abstain"] for item in items)
        unanswerable_by_group[group] = sum(item["abstain"] for item in items)
        total_evidence_slots += sum(len(item["evidence"]) for item in items if not item["abstain"])

    assert answerable_by_group == report["answerable_question_counts_by_group"]
    assert unanswerable_by_group == report["unanswerable_question_counts_by_group"]
    assert sum(answerable_by_group.values()) == report["answerable_question_count"] == 45
    assert (sum(answerable_by_group.values()) + sum(unanswerable_by_group.values())
            == report["total_question_count"] == 50)
    assert total_evidence_slots == 59
    assert report["external_model_calls"] == 0
    assert report["answer_correctness_evaluated"] is False
    assert report["unanswerable_refusal_evaluated"] is False
    assert "LLM reranker, generation, Reflect, token cost, and external-model latency" in report["not_measured"][0]
