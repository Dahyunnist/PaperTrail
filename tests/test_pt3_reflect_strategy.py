from papertrail.qa import _reflect_evidence


def _screen(replies):
    def fake_provider(_question, _rows, _model):
        return replies.pop(0)
    return fake_provider


def _reply(*, sufficient, ids, query=""):
    return {"relevant_ids": ids, "targeted_query": query,
            "sufficient": sufficient, "usage": {}}


def test_reflect_keeps_initial_evidence_when_provider_says_sufficient():
    rows = [{"chunk_id": "initial"}]
    calls = []
    result = _reflect_evidence("q", rows, "fake", lambda *args: calls.append(args), 12,
                               screen_fn=_screen([_reply(sufficient=True, ids=[0], query="unused")]))
    assert result["screen"]["reflect"] == {
        "enabled": True, "attempted": False, "focused_count": 0, "outcome": "sufficient"}
    assert result["screen"]["selected_chunk_ids"] == {"initial"}
    assert calls == []


def test_reflect_second_search_can_supply_missing_evidence():
    rows = [{"chunk_id": "initial"}]
    focused = [{"chunk_id": "follow-up"}]
    result = _reflect_evidence("q", rows, "fake", lambda query, limit: focused, 12,
        screen_fn=_screen([_reply(sufficient=False, ids=[0], query="missing detail"),
                           _reply(sufficient=True, ids=[0])]))
    assert result["rows"] == [{"chunk_id": "initial"}, {"chunk_id": "follow-up"}]
    assert result["screen"]["sufficient"] is True
    assert result["screen"]["selected_chunk_ids"] == {"initial", "follow-up"}
    assert result["screen"]["reflect"]["outcome"] == "sufficient"


def test_reflect_stays_insufficient_when_second_search_finds_nothing():
    rows = [{"chunk_id": "initial"}]
    result = _reflect_evidence("q", rows, "fake", lambda _query, _limit: [], 12,
        screen_fn=_screen([_reply(sufficient=False, ids=[0], query="missing detail")]))
    assert result["rows"] == rows
    assert result["screen"]["sufficient"] is False
    assert result["screen"]["selected_chunk_ids"] == {"initial"}
    assert result["screen"]["reflect"]["outcome"] == "no_results"


def test_reflect_deduplicates_repeated_focused_chunks():
    initial = [{"chunk_id": "initial"}]
    repeated = {"chunk_id": "follow-up"}
    result = _reflect_evidence("q", initial, "fake",
        lambda _query, _limit: [repeated, dict(repeated)], 12,
        screen_fn=_screen([_reply(sufficient=False, ids=[0], query="missing"),
                           _reply(sufficient=True, ids=[0, 1])]))

    assert [row["chunk_id"] for row in result["rows"]] == ["initial", "follow-up"]


def test_reflect_can_be_disabled_without_changing_screen_or_rerank_arm():
    rows = [{"chunk_id": "initial"}]
    calls = []
    result = _reflect_evidence("q", rows, "fake", lambda *args: calls.append(args), 12,
        enabled=False,
        screen_fn=_screen([_reply(sufficient=False, ids=[0], query="missing detail")]))
    assert result["screen"]["reflect"]["enabled"] is False
    assert result["screen"]["reflect"]["attempted"] is False
    assert result["screen"]["sufficient"] is False
    assert calls == []


def test_screen_candidates_cover_later_pages_and_map_ids_back_to_rows(monkeypatch):
    import json
    import papertrail.qa as qa

    monkeypatch.setenv("PAPERTRAIL_LLM_PROVIDER", "openai-compatible")
    rows = [{"chunk_id": f"page-1-{index}", "sha256": "a" * 64, "pdf_page": 1,
             "title": "Synthetic paper", "text": "Relevant synthetic evidence."}
            for index in range(10)]
    rows.extend({"chunk_id": f"page-{page}", "sha256": f"{page:064x}", "pdf_page": page,
                 "title": "Synthetic paper", "text": "Relevant synthetic evidence."}
                for page in range(2, 14))
    captured = {}

    def fake_chat(_model, _system, prompt, **_kwargs):
        payload = json.loads(prompt)
        captured["candidates"] = payload["candidates"]
        selected = next(index for index, item in enumerate(payload["candidates"])
                        if item["page"] == 7)
        return {"relevant_ids": [selected], "targeted_query": "", "sufficient": True}

    monkeypatch.setattr(qa, "chat_json", fake_chat)
    result = qa._screen_evidence("What evidence supports this?", rows, "test-model")

    assert any(item["page"] == 7 for item in captured["candidates"])
    assert result["relevant_ids"] == [15]


def test_screen_selection_keeps_all_chunks_from_selected_page():
    rows = [
        {"chunk_id": "page-a-1", "sha256": "a" * 64, "pdf_page": 1},
        {"chunk_id": "page-a-2", "sha256": "a" * 64, "pdf_page": 1},
        {"chunk_id": "page-b-1", "sha256": "b" * 64, "pdf_page": 2},
    ]
    result = _reflect_evidence("q", rows, "fake", lambda *args: [], 12,
        enabled=False,
        screen_fn=_screen([_reply(sufficient=True, ids=[0])]))

    assert result["screen"]["selected_chunk_ids"] == {"page-a-1", "page-a-2"}


def test_cli_exposes_reflect_arm_independently_from_retrieval_mode():
    from papertrail.cli import _parser

    args = _parser().parse_args(["ask", "--question", "synthetic question",
                                 "--mode", "hybrid_bge_rerank", "--no-reflect"])
    assert args.mode == "hybrid_bge_rerank"
    assert args.no_reflect is True


def test_reflect_failed_retry_leaves_qa_on_abstention_path(tmp_path, monkeypatch):
    import papertrail.qa as qa
    from test_s3 import _indexed_db
    from papertrail.retrieval import retrieve as real_retrieve

    database, _source = _indexed_db(tmp_path)
    monkeypatch.setenv("PAPERTRAIL_LLM_MODEL", "fake-reflect")
    retrieve_calls = []

    def fake_retrieve(db, query, *args, **kwargs):
        retrieve_calls.append(query)
        return real_retrieve(db, "What does CTGAN evaluate?", *args, **kwargs) if len(retrieve_calls) == 1 else []

    monkeypatch.setattr(qa, "retrieve", fake_retrieve)
    monkeypatch.setattr(qa, "_screen_evidence", lambda *_args: _reply(
        sufficient=False, ids=[0], query="missing detail"))
    monkeypatch.setattr(qa, "_synthesize_local", lambda *_args: {
        "claims": [], "coverage_complete": False, "coverage_gaps": ["missing detail"],
        "coverage_requirements": ["required detail"], "covered_subquestions": [], "usage": {},
    })

    result = qa.ask(database, "What does CTGAN evaluate?", reflect_enabled=True)

    assert len(retrieve_calls) == 2
    assert result["status"] == "abstained"
    assert result["reflect"] == {
        "enabled": True, "attempted": True, "focused_count": 0, "outcome": "no_results"}
