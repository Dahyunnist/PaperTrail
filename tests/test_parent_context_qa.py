import json
import sqlite3
from pathlib import Path

import fitz
import yaml

from papertrail.audit import _hash
from papertrail.access import grant_collection_access
from papertrail.qa import _attach_parent_context, _parent_context_window, _synthesize_local, ask
from papertrail.s1_index import search
from papertrail.s1_index import index_selection


def _make_parent_pdf(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((40, 50), "Synthetic Parent Context Study", fontsize=15)
    page.insert_text((40, 80), "1 Introduction", fontsize=12)
    page.insert_text((40, 110), "Measured result: CHILD_RESULT_UNIQUE equals 42 units.", fontsize=10)
    page.insert_text((40, 132), "PARENT_CONTEXT_MARKER gives the surrounding condition.", fontsize=10)
    filler = "Additional synthetic context supports the same section. " * 55
    page.insert_textbox(fitz.Rect(40, 160, 550, 760), filler, fontsize=9)
    doc.save(path)
    doc.close()


def _indexed_parent_db(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "corpus" / "parent.pdf"
    _make_parent_pdf(source)
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "papers", "path": str(source.parent)}]}),
                      encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    selection.write_text(json.dumps({"root_id": "papers", "file_name": source.name,
                                     "relative_path": source.name, "sha256": _hash(source),
                                     "kind": "pdf", "source_type": "original_pdf"}) + "\n",
                         encoding="utf-8")
    database = tmp_path / "papers.sqlite3"
    assert index_selection(database, config, selection)["added"] == 1
    conn = sqlite3.connect(database)
    conn.execute("UPDATE collections SET owner_id='workspace-a'")
    conn.commit()
    conn.close()
    return database, source


def _indexed_multipage_parent_db(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "multipage" / "parent.pdf"
    source.parent.mkdir(parents=True)
    doc = fitz.open()
    first = doc.new_page()
    first.insert_text((40, 50), "1 Results", fontsize=15)
    first.insert_text((40, 90), "PAGE_ONE_ONLY_MARKER Table 1 starts on this page with enough words to index.", fontsize=10)
    second = doc.new_page()
    second.insert_text((40, 50), "Table 1 continues on the next physical page.", fontsize=11)
    second.insert_text((40, 82), "Measured result CHILD_RESULT_UNIQUE equals 42 units.", fontsize=10)
    second.insert_text((40, 112), "The continuation includes enough synthetic text to pass page classification.", fontsize=10)
    doc.set_metadata({"title": "Synthetic Multi-page Parent Context"})
    doc.save(source)
    doc.close()
    config = tmp_path / "multipage-sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "papers", "path": str(source.parent)}]}),
                      encoding="utf-8")
    selection = tmp_path / "multipage-selection.jsonl"
    selection.write_text(json.dumps({"root_id": "papers", "file_name": source.name,
                                     "relative_path": source.name, "sha256": _hash(source),
                                     "kind": "pdf", "source_type": "original_pdf"}) + "\n",
                         encoding="utf-8")
    database = tmp_path / "multipage.sqlite3"
    assert index_selection(database, config, selection)["added"] == 1
    conn = sqlite3.connect(database)
    conn.execute("UPDATE collections SET owner_id='workspace-a'")
    conn.commit()
    conn.close()
    return database, source


def test_parent_window_keeps_table_and_formula_blocks_whole_within_cap():
    table = "| metric | value |\n| sample | 42 |\n| median | 7 |\n"
    text = "prefix " * 30 + table + "suffix " * 30
    window = _parent_context_window(text, "| sample | 42 |", 120)
    assert window
    assert "| metric | value |\n| sample | 42 |\n| median | 7 |\n" in window
    assert len(window) <= 120

    formula = "\\begin{aligned}\nx &= 42 + 7 \\\\\ny &= 49\n\\end{aligned}"
    formula_text = "lead " * 20 + formula + " tail " * 20
    formula_window = _parent_context_window(formula_text, "x &= 42 + 7", 100)
    assert formula_window
    assert formula in formula_window
    assert len(formula_window) <= 100


def test_parent_window_omits_oversize_structured_block_instead_of_cutting_it():
    table = "| metric | value |\n" + "| row | " + ("9 " * 40) + "|\n"
    assert _parent_context_window(table, "| row |", 80) == ""

    formula = "\\[ x = " + ("a + " * 40) + "1 \\]"
    assert _parent_context_window(formula, "x =", 80) == ""


def test_parent_context_uses_tenant_acl_for_retrieval_and_attachment(tmp_path):
    database, _source = _indexed_parent_db(tmp_path)
    conn = sqlite3.connect(database)
    conn.execute("UPDATE collections SET tenant_id='tenant-red'")
    conn.execute("UPDATE collection_memberships SET tenant_id='tenant-red' WHERE user_id='workspace-a'")
    conn.commit()
    conn.close()
    grant_collection_access(database, "local-dev-default", "tenant-red", "tenant-reader", "reader",
                            granted_by="workspace-a")

    member_rows = search(database, "CHILD_RESULT_UNIQUE", principal_id="tenant-reader",
                         principal_tenant_id="tenant-red")
    assert member_rows
    _attach_parent_context(database, member_rows, "tenant-reader", "tenant-red")
    assert any("PARENT_CONTEXT_MARKER" in row.get("parent_context", "") for row in member_rows)

    foreign_rows = search(database, "CHILD_RESULT_UNIQUE", principal_id="tenant-reader",
                           principal_tenant_id="tenant-blue")
    assert foreign_rows == []
    owner_rows = search(database, "CHILD_RESULT_UNIQUE", principal_id="workspace-a")
    assert owner_rows
    _attach_parent_context(database, owner_rows, "tenant-reader", "tenant-blue")
    assert all("parent_context" not in row for row in owner_rows)


def test_prompt_budget_does_not_cut_structured_parent_context(monkeypatch):
    import papertrail.qa as qa

    monkeypatch.setenv("PAPERTRAIL_LLM_PROVIDER", "openai-compatible")
    child_quote = "CHILD_EVIDENCE " + ("supporting words " * 4)
    table = "| metric | value |\n" + "".join(
        f"| row-{index} | {'x' * 90} |\n" for index in range(8))
    captured = []

    def fake_chat(_model, _system, prompt, **_kwargs):
        captured.append(json.loads(prompt))
        return {"claims": []}

    monkeypatch.setattr(qa, "chat_json", fake_chat)
    _synthesize_local("q" * 500, [{
        "quote": child_quote,
        "title": "synthetic" * 10,
        "pdf_page": 1,
        "parent_context": child_quote + "\n" + table,
        "parent_context_ref": {"page": 1, "scope": "single_page_section"},
    }], "fake-provider")

    assert captured
    source = captured[0]["evidence"][0]
    assert "parent_context" not in source or table in source["parent_context"]


def test_real_qa_route_sends_acl_parent_context_but_cites_verified_child_only(tmp_path, monkeypatch):
    import papertrail.qa as qa

    database, source = _indexed_parent_db(tmp_path)
    monkeypatch.setattr(qa, "configured_model", lambda: "fake-provider")
    prompts = []
    responses = iter([
        {"relevant_ids": [0], "targeted_query": "", "sufficient": True},
        {"claims": [{"text": "The measured result is 42 units.", "evidence_ids": [0]}]},
        {"results": [{"claim_id": 0, "supported": True, "relevant": True}],
         "coverage_requirements": ["measured result"], "coverage_gaps": [],
         "coverage_complete": True},
    ])

    def fake_chat(_model, _system, prompt, **_kwargs):
        prompts.append(prompt)
        return next(responses)

    monkeypatch.setattr(qa, "chat_json", fake_chat)
    result = ask(database, "What measured result is reported?", principal_id="workspace-a",
                 reflect_enabled=False)

    assert result["claims"]
    assert len(prompts) == 3
    generation_payload = json.loads(prompts[1])
    cited_source = generation_payload["evidence"][0]
    assert "PARENT_CONTEXT_MARKER" in cited_source["parent_context"]
    citation = result["claims"][0]["evidence"]
    assert citation["quote"] in "Measured result: CHILD_RESULT_UNIQUE equals 42 units."
    assert "PARENT_CONTEXT_MARKER" not in citation["quote"]
    assert citation["sha256"] == _hash(source)
    assert citation["pdf_page"] == 1
    assert citation["chunk_id"]
    with fitz.open(source) as doc:
        assert citation["quote"] in doc[citation["pdf_page"] - 1].get_text()

    calls_before_denied_user = len(prompts)
    denied = ask(database, "What measured result is reported?", principal_id="workspace-b",
                 reflect_enabled=False)
    assert denied["status"] == "abstained"
    assert denied["claims"] == []
    assert len(prompts) == calls_before_denied_user


def test_cross_page_parent_context_is_page_scoped_and_keeps_sha_page_ref(tmp_path, monkeypatch):
    import papertrail.qa as qa

    database, source = _indexed_multipage_parent_db(tmp_path)
    monkeypatch.setattr(qa, "configured_model", lambda: "fake-provider")
    prompts = []
    responses = iter([
        {"relevant_ids": [0], "targeted_query": "", "sufficient": True},
        {"claims": [{"text": "The measured result is 42 units.", "evidence_ids": [0]}]},
        {"results": [{"claim_id": 0, "supported": True, "relevant": True}],
         "coverage_requirements": ["measured result"], "coverage_gaps": [], "coverage_complete": True},
    ])

    def fake_chat(_model, _system, prompt, **_kwargs):
        prompts.append(prompt)
        return next(responses)

    monkeypatch.setattr(qa, "chat_json", fake_chat)
    result = ask(database, "What is CHILD_RESULT_UNIQUE?", principal_id="workspace-a",
                 reflect_enabled=False)
    generation = json.loads(prompts[1])
    source_payload = generation["evidence"][0]
    reference = source_payload["parent_context_ref"]
    assert "PAGE_ONE_ONLY_MARKER" not in source_payload["parent_context"]
    assert "Table 1 continues" in source_payload["parent_context"]
    assert reference["sha256"] == _hash(source)
    assert reference["page"] == 2
    conn = sqlite3.connect(database)
    try:
        indexed_version = conn.execute("SELECT version_id FROM paper_versions WHERE sha256=?",
                                       (_hash(source),)).fetchone()[0]
    finally:
        conn.close()
    assert reference["version_id"] == indexed_version
    assert reference["scope"] == "page_chunks"
    citation = result["claims"][0]["evidence"]
    assert citation["sha256"] == _hash(source)
    assert citation["pdf_page"] == 2
    assert "PAGE_ONE_ONLY_MARKER" not in citation["quote"]


def test_revoked_reader_loses_history_export_and_followup(tmp_path):
    import pytest
    from papertrail.access import Principal
    from papertrail.qa import conversation_history
    from papertrail.web import create_app

    db, source = _indexed_parent_db(tmp_path)
    with sqlite3.connect(db) as conn:
        tenant = conn.execute("SELECT tenant_id FROM collections").fetchone()[0]
    grant_collection_access(db, "local-dev-default", tenant, "reader", "reader", granted_by="workspace-a")
    turn = ask(db, "CHILD_RESULT_UNIQUE", generate=False, principal_id="reader", principal_tenant_id=tenant)
    assert turn["claims"]
    cid = turn["conversation_id"]
    client = create_app(db, tmp_path / "uploads", principal_provider=lambda: Principal("reader", tenant)).test_client()
    url = f"/api/answer-eval/{cid}.jsonl"
    assert client.get(url).status_code == 200
    with pytest.raises(ValueError):
        conversation_history(db, cid, "reader", "other")
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM collection_memberships WHERE user_id='reader'")
    assert client.get(url).status_code == 404
    assert cid.encode() not in client.get("/").data
    with pytest.raises(ValueError):
        conversation_history(db, cid, "reader", tenant)
    with pytest.raises(ValueError):
        ask(db, "And it?", cid, generate=False, principal_id="reader", principal_tenant_id=tenant)
    grant_collection_access(db, "local-dev-default", tenant, "reader", "reader", granted_by="workspace-a")
    source.write_bytes(source.read_bytes() + b"changed")
    assert client.get(url).status_code == 404
