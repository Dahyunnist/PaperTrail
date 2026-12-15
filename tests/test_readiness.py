from scripts.readiness_public import metrics, rank
from scripts.readiness_score import checks


def test_page_is_not_chunk_and_missing_slot_counts():
    slot = dict(sha256="v", pdf_page=2, quote="important")
    hits = [dict(sha256="old", pdf_page=2, text="important"),
            dict(sha256="v", pdf_page=2, text="another")]
    assert rank(slot, hits, False) == 2
    assert rank(slot, hits, True) is None
    scores = metrics([[2, None], [6]])
    assert scores["full5"] == 0 and scores["full10"] == 1
    assert scores["recall5"] == 0.33333


def test_offline_score_checks_unit_version_and_abstention():
    label = dict(expected_answer="1 year", value=1, tolerance=0, unit="year", abstain=False,
                 evidence=[dict(sha256="current", pdf_page=1)])
    claim = dict(text="1 month", citations=[dict(sha256="old", pdf_page=1)])
    row = dict(state="success", claims=[claim])
    result = checks(row, label)
    assert not result["strict_literal_match"] and not result["all_target_pages"]
    claim["text"] = "1 year"
    assert checks(row, label)["strict_literal_match"]
    for state in ("partial", "budget_blocked", "error", "not_run"):
        assert checks(dict(state=state), dict(label, abstain=True))["correct_refusal"] is None
