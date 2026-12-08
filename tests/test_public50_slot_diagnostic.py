import json

from scripts import diagnose_pt5_pt14_public50_slots as diagnostic


def _row(chunk_id: str, page: int, text: str) -> dict:
    return {"chunk_id": chunk_id, "sha256": "a" * 64, "pdf_page": page, "text": text}


def test_slot_diagnostic_is_opaque_and_records_each_arm_rank():
    quote = "private gold phrase fixture"
    evidence = {"sha256": "a" * 64, "pdf_page": 3, "quote": quote}
    arm_rows = {
        "bm25": [_row("bm25-hit", 3, quote)],
        "bge": [_row("bge-other", 2, "other"), _row("bge-hit", 3, quote)],
        "hybrid_bge": [_row("hybrid-miss", 2, "other")],
    }

    result = diagnostic._slot_record("PT5-question-secret", 0, evidence,
                                      [{"chunk_id": "target-chunk-secret"}], True, arm_rows)
    serialized = json.dumps(result)

    assert result["arms"]["bm25"] == {"page_rank_at_10": 1, "phrase_chunk_rank_at_10": 1}
    assert result["arms"]["bge"] == {"page_rank_at_10": 2, "phrase_chunk_rank_at_10": 2}
    assert result["arms"]["hybrid_bge"] == {"page_rank_at_10": None,
                                               "phrase_chunk_rank_at_10": None}
    assert result["question_id"] != "PT5-question-secret"
    assert result["target_chunk_ids"] != ["target-chunk-secret"]
    assert quote not in serialized
    assert "PT5-question-secret" not in serialized
    assert "target-chunk-secret" not in serialized


def test_diagnostic_work_paths_must_stay_inside_repo_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostic, "ROOT", tmp_path)
    (tmp_path / ".tmp").mkdir()

    assert diagnostic._inside_tmp(tmp_path / ".tmp" / "run" / "index.sqlite3")
    assert not diagnostic._inside_tmp(tmp_path / "reports" / "report.json")
