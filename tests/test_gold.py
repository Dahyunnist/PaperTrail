import json
from pathlib import Path

import pytest

from papertrail.gold import _normalize_excerpt, load_gold


PROJECT = Path(__file__).resolve().parents[1]


def test_gold_schema_and_evidence_pointers_without_opening_source_pdfs():
    gold = load_gold(PROJECT / "evals" / "gold.jsonl")
    assert len(gold) == 34
    assert {item["question_type"] for item in gold} == {
        "fact_location", "method_comparison", "cross_paper", "multi_hop", "conflict", "unanswerable"
    }
    assert len({e["file_name"] for item in gold for e in item["evidence"]}) == 10
    assert all(len(e["sha256"]) == 64 and e["pdf_page"] >= 1
               for item in gold for e in item["evidence"])


@pytest.mark.skip(reason="manual quote verification opens user-configured source PDFs")
def test_manual_pdf_quotes_match_registered_sources():
    # Keep this explicit gate so normal test runs never open private source files.
    pytest.fail("Run source-PDF quote verification only with explicit human approval.")


def test_gold_rejects_unanswerable_questions_with_supporting_quotes(tmp_path):
    invalid = tmp_path / "bad.jsonl"
    invalid.write_text(
        '{"id":"x","question_type":"unanswerable","question":"Q?",'
        '"expected_answer":"A","abstain":true,"evidence":[{}]}\n',
        encoding="utf-8",
    )
    try:
        load_gold(invalid)
    except ValueError:
        pass
    else:
        raise AssertionError("invalid unanswerable evidence was accepted")


def test_quote_normalization_joins_hyphenated_line_wraps():
    assert _normalize_excerpt("membership in- ference attack") == \
        _normalize_excerpt("membership inference attack")
def test_gold_rejects_boolean_pdf_page_in_synthetic_fixture(tmp_path):
    synthetic_gold = tmp_path / "synthetic.jsonl"
    synthetic_gold.write_text(
        json.dumps({
            "id": "SYN-PAGE-BOOL",
            "question_type": "fact_location",
            "question": "Synthetic question?",
            "expected_answer": "Synthetic answer",
            "abstain": False,
            "evidence": [{
                "root_id": "synthetic",
                "file_name": "synthetic.pdf",
                "sha256": "a" * 64,
                "pdf_page": True,
                "quote": "Synthetic quote",
            }],
        }) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="页码或 SHA-256 格式错误"):
        load_gold(synthetic_gold, minimum_questions=1)
