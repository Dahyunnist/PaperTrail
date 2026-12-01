import pytest

from papertrail import qa
from papertrail.evaluate_qa import _complete_answer_rate


def test_partial_evidence_overrides_judge_completion_and_reports_missing_slot():
    questions = ["Synthetic source A result?", "Synthetic source B result?"]
    passages = [
        {"paper_id": "paper-a", "version_id": "version-a", "chunk_id": "passage-a",
         "sha256": "a" * 64, "pdf_page": 1, "quote": "Synthetic passage A.",
         "subquestion_ids": [0]},
    ]
    missing_evidence = qa._missing_evidence_subquestions(passages, questions)
    resolve = getattr(qa, "_verified_subquestion_coverage", None)
    assert callable(resolve), "partial answer assembly must reconcile judge and evidence slots"

    confirmed, missing, complete = resolve(questions, [0, 1], missing_evidence, True)

    assert confirmed == [0]
    assert missing == [questions[1]]
    assert complete is False
    assert _complete_answer_rate([{"coverage_complete": complete}]) == 0.0


def test_complete_evidence_keeps_each_source_version_and_passage_slot():
    questions = ["Synthetic source A result?", "Synthetic source B result?"]
    passages = [
        {"paper_id": "paper-a", "version_id": "version-a", "chunk_id": "passage-a",
         "sha256": "a" * 64, "pdf_page": 1, "quote": "Synthetic passage A.",
         "subquestion_ids": [0]},
        {"paper_id": "paper-b", "version_id": "version-b", "chunk_id": "passage-b",
         "sha256": "b" * 64, "pdf_page": 2, "quote": "Synthetic passage B.",
         "subquestion_ids": [1]},
    ]
    missing_evidence = qa._missing_evidence_subquestions(passages, questions)
    resolve = getattr(qa, "_verified_subquestion_coverage", None)
    assert callable(resolve), "partial answer assembly must reconcile judge and evidence slots"

    confirmed, missing, complete = resolve(questions, [0, 1], missing_evidence, True)

    assert confirmed == [0, 1]
    assert missing == []
    assert complete is True
    assert _complete_answer_rate([{"coverage_complete": complete}]) == 1.0


def test_answer_claim_without_evidence_id_is_rejected_after_synthetic_repair(monkeypatch):
    calls = []

    def synthetic_answer(*_args, **_kwargs):
        calls.append(True)
        return {"claims": [{"text": "Unsupported synthetic answer.",
                           "subquestion_ids": [0]}], "_usage": {}}

    monkeypatch.setattr(qa, "chat_json", synthetic_answer)
    passages = [{"paper_id": "paper-a", "version_id": "version-a", "chunk_id": "passage-a",
                 "title": "Synthetic A", "pdf_page": 1, "quote": "Synthetic passage A.",
                 "subquestion_ids": [0]}]

    with pytest.raises(RuntimeError, match="claim"):
        qa._synthesize_local("Synthetic question?", passages, "stub-model",
                             ["Synthetic question A?", "Synthetic question B?"])

    assert len(calls) == 2


@pytest.mark.parametrize("evidence_ids", [None, "0", 0, [], [True], [-1], [1], ["0"]])
def test_claim_evidence_gate_rejects_empty_or_invalid_evidence_ids(evidence_ids):
    evidence = [{"paper_id": "paper-a", "version_id": "version-a", "chunk_id": "passage-a",
                 "sha256": "a" * 64, "pdf_page": 1, "quote": "Synthetic passage."}]
    claim = {"text": "Synthetic claim.", "evidence_ids": evidence_ids}

    assert not qa._claim_has_complete_evidence(claim, evidence)


def test_claim_evidence_gate_accepts_claim_with_complete_reference():
    evidence = [{"paper_id": "paper-a", "version_id": "version-a", "chunk_id": "passage-a",
                 "sha256": "a" * 64, "pdf_page": 1, "quote": "Synthetic passage."}]
    claim = {"text": "Synthetic claim.", "evidence_ids": [0]}

    assert qa._claim_has_complete_evidence(claim, evidence)
