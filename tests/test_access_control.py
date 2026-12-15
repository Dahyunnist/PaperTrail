import hashlib
import json
import re
import sqlite3
from pathlib import Path

import fitz
import pytest
import yaml

from papertrail.access import (Principal, assign_version_to_collection, create_collection,
                               grant_collection_access,
                               authorized_version_ids, read_evidence, search_papers)
from papertrail.mcp_server import _call, _resource_list, handle
from papertrail.s1_index import index_selection, open_database
from papertrail.web import create_app


def _indexed_library(tmp_path):
    root = tmp_path / "papers"
    root.mkdir()
    files = {
        "alpha.pdf": "alpha-only-needle Alice collection evidence",
        "beta.pdf": "beta-only-needle Bob collection evidence",
    }
    rows = []
    for filename, text in files.items():
        path = root / filename
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((40, 60), filename)
        page.insert_text((40, 100), text)
        doc.save(path)
        doc.close()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        rows.append({"root_id": "papers", "file_name": filename, "relative_path": filename,
                     "sha256": digest, "kind": "pdf", "source_type": "original_pdf"})
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "papers", "path": str(root)}]}), encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    selection.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    database = tmp_path / "library.sqlite3"
    index_selection(database, config, selection)
    create_collection(database, "collection-b", "user-b")
    assign_version_to_collection(database, "v_" + rows[1]["sha256"], "collection-b")
    return database, rows


def _local_demo_app(database):
    return create_app(database, allow_local_dev_principal=True)


def _trusted_app(database, user_id):
    return create_app(database, principal_provider=lambda: Principal(user_id))


def test_collection_acl_filters_search_and_direct_evidence_reads(tmp_path):
    database, rows = _indexed_library(tmp_path)
    principal_a = Principal("local-dev")
    principal_b = Principal("user-b")

    assert {row["sha256"] for row in search_papers(database, "collection evidence", principal_a)} == {
        rows[0]["sha256"]}
    assert {row["sha256"] for row in search_papers(database, "collection evidence", principal_b)} == {
        rows[1]["sha256"]}
    assert "alpha-only-needle" in read_evidence(database, rows[0]["sha256"], 1, principal_a)["text"]

    for principal, foreign_row in ((principal_a, rows[1]), (principal_b, rows[0])):
        try:
            read_evidence(database, foreign_row["sha256"], 1, principal)
        except ValueError as exc:
            assert str(exc) == "original paper not found"
        else:
            raise AssertionError("cross-owner evidence read was allowed")


def test_legacy_collection_migration_preserves_owner_and_seeds_tenant_membership(tmp_path):
    database = tmp_path / "legacy.sqlite3"
    conn = sqlite3.connect(database)
    conn.execute("CREATE TABLE collections(collection_id TEXT PRIMARY KEY,owner_id TEXT NOT NULL)")
    conn.execute("INSERT INTO collections VALUES('legacy-library','legacy-owner')")
    conn.commit()
    conn.close()

    migrated = open_database(database)
    try:
        collection = migrated.execute(
            "SELECT collection_id,owner_id,tenant_id FROM collections WHERE collection_id='legacy-library'").fetchone()
        member = migrated.execute(
            "SELECT tenant_id,user_id,access_level FROM collection_memberships "
            "WHERE collection_id='legacy-library'").fetchone()
        assert tuple(collection) == ("legacy-library", "legacy-owner", "legacy-owner")
        assert tuple(member) == ("legacy-owner", "legacy-owner", "owner")
        assert migrated.execute("SELECT value FROM app_metadata WHERE key='acl_schema_version'").fetchone()[0] == "1"
    finally:
        migrated.close()


def test_tenant_reader_is_prefiltered_and_cannot_cross_tenant(tmp_path):
    database, rows = _indexed_library(tmp_path)
    create_collection(database, "shared-library", "library-owner", tenant_id="tenant-red")
    conn = open_database(database)
    try:
        version_id = conn.execute("SELECT version_id FROM paper_versions WHERE sha256=?",
                                  (rows[1]["sha256"],)).fetchone()[0]
    finally:
        conn.close()
    assign_version_to_collection(database, version_id, "shared-library")
    grant_collection_access(database, "shared-library", "tenant-red", "tenant-reader", "reader",
                            granted_by="library-owner")

    assert authorized_version_ids(database, "tenant-reader", "tenant-red") == {version_id}
    assert authorized_version_ids(database, "tenant-reader", "tenant-blue") == set()
    assert {row["sha256"] for row in search_papers(
        database, "collection evidence", Principal("tenant-reader", "tenant-red"))} == {rows[1]["sha256"]}
    with pytest.raises(ValueError, match="original paper not found"):
        read_evidence(database, rows[1]["sha256"], 1, Principal("tenant-reader", "tenant-blue"))

    grant_collection_access(database, "shared-library", "tenant-red", "tenant-editor", "editor",
                            granted_by="library-owner")
    assert authorized_version_ids(database, "tenant-editor", "tenant-red") == {version_id}
    assert authorized_version_ids(database, "tenant-editor", None) == set()
    with pytest.raises(PermissionError, match="collection owner required"):
        grant_collection_access(database, "shared-library", "tenant-red", "tenant-intruder", "reader",
                                granted_by="tenant-reader")
    assert authorized_version_ids(database, "tenant-intruder", "tenant-red") == set()

    conn = open_database(database)
    try:
        conn.execute("UPDATE collections SET tenant_id='tenant-green' WHERE collection_id='shared-library'")
        conn.commit()
    finally:
        conn.close()
    assert authorized_version_ids(database, "tenant-reader", "tenant-red") == set()
    assert authorized_version_ids(database, "tenant-reader", "tenant-green") == set()


def test_acl_search_scans_past_stale_ranked_rows_to_fill_limit(tmp_path, monkeypatch):
    from papertrail import access

    current = tmp_path / "current.pdf"
    current.write_bytes(b"current synthetic source")
    current_sha = hashlib.sha256(current.read_bytes()).hexdigest()
    second_current = tmp_path / "current-second.pdf"
    second_current.write_bytes(b"second current synthetic source")
    second_sha = hashlib.sha256(second_current.read_bytes()).hexdigest()
    ranked = [
        {"path": str(tmp_path / f"deleted-{index}.pdf"), "sha256": f"{index:064x}",
         "chunk_id": f"stale-{index}"}
        for index in range(1, 8)
    ] + [{"path": str(current), "sha256": current_sha, "chunk_id": "current-1"},
         {"path": str(second_current), "sha256": second_sha, "chunk_id": "current-2"}]
    requested_limits = []

    def fake_search(_database, _query, limit, **_kwargs):
        requested_limits.append(limit)
        return ranked[:limit]

    monkeypatch.setattr(access, "bm25_search", fake_search)

    results = access.search_papers(tmp_path / "index.sqlite3", "synthetic needle",
                                   Principal("user-a"), limit=2)

    assert [row["chunk_id"] for row in results] == ["current-1", "current-2"]
    assert requested_limits == [8, 16]


def test_read_evidence_uses_same_bytes_for_sha_check_and_page_lookup(tmp_path, monkeypatch):
    import pymupdf

    database, rows = _indexed_library(tmp_path)
    source = tmp_path / "papers" / "alpha.pdf"
    old_sha = rows[0]["sha256"]
    replacement = fitz.open()
    page = replacement.new_page()
    page.insert_text((40, 60), "replacement-only-marker")
    replacement_bytes = replacement.tobytes()
    replacement.close()
    real_open = pymupdf.open

    def replace_before_pdf_open(*args, **kwargs):
        source.write_bytes(replacement_bytes)
        return real_open(*args, **kwargs)

    monkeypatch.setattr(pymupdf, "open", replace_before_pdf_open)

    evidence = read_evidence(database, old_sha, 1, Principal("local-dev"))

    assert evidence["sha256"] == old_sha
    assert "alpha-only-needle" in evidence["text"]
    assert "replacement-only-marker" not in evidence["text"]


def test_http_and_mcp_share_acl_and_http_ignores_body_user_id(tmp_path):
    database, rows = _indexed_library(tmp_path)
    app = _trusted_app(database, "user-b")
    client = app.test_client()
    response = client.get("/api/search?q=collection%20evidence",
                          headers={"X-User-ID": "local-dev", "X-Papertrail-Principal": "local-dev"},
                          json={"user_id": "local-dev"})
    assert {row["sha256"] for row in response.json["results"]} == {rows[1]["sha256"]}

    direct = client.get(f"/api/evidence/{rows[0]['sha256']}/1",
                        headers={"X-User-ID": "local-dev"})
    assert direct.status_code == 404

    mcp_search = _call(database, "search_papers", {"query": "collection evidence"}, Principal("user-b"))
    assert {row["sha256"] for row in mcp_search["structuredContent"]["results"]} == {rows[1]["sha256"]}
    mcp_spoofed_search = handle(database, {"jsonrpc": "2.0", "id": 5,
                                          "method": "tools/call", "principal": "local-dev",
                                          "params": {"name": "search_papers", "arguments": {
                                              "query": "alpha-only-needle", "user_id": "local-dev"}}},
                                Principal("user-b"))
    assert mcp_spoofed_search["result"]["isError"] is True
    assert "unknown search_papers argument" in mcp_spoofed_search["result"]["content"][0]["text"]
    mcp_read = handle(database, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": "get_evidence", "arguments": {
                                     "sha256": rows[0]["sha256"], "page": 1}}}, Principal("user-b"))
    assert mcp_read["result"]["isError"] is True
    mcp_resource = handle(database, {"jsonrpc": "2.0", "id": 2, "method": "resources/read",
                                     "principal": "local-dev",
                                     "params": {"uri": f"papertrail://documents/{rows[0]['sha256']}",
                                                "user_id": "local-dev"}},
                          Principal("user-b"))
    assert mcp_resource["error"]["code"] == -32602


def test_mcp_direct_resources_enforce_collection_acl(tmp_path):
    database, rows = _indexed_library(tmp_path)
    foreign_sha = rows[0]["sha256"]
    own_sha = rows[1]["sha256"]
    principal = Principal("user-b")
    assert {item["uri"] for item in _resource_list(database, principal)} == {
        f"papertrail://documents/{own_sha}"}

    for uri in (f"papertrail://documents/{foreign_sha}",
                f"papertrail://evidence/{foreign_sha}/1"):
        response = handle(database, {"jsonrpc": "2.0", "id": 11,
                                     "method": "resources/read", "params": {"uri": uri}}, principal)
        assert response["error"]["code"] == -32602
    own = handle(database, {"jsonrpc": "2.0", "id": 12, "method": "resources/read",
                            "params": {"uri": f"papertrail://evidence/{own_sha}/1"}}, principal)
    assert "beta-only-needle" in own["result"]["contents"][0]["text"]


def test_replaced_version_hides_stale_search_and_preserves_acl_across_web_mcp_resources(tmp_path):
    database, rows = _indexed_library(tmp_path)
    root = tmp_path / "papers"
    beta = root / "beta.pdf"
    replacement = fitz.open()
    page = replacement.new_page()
    page.insert_text((40, 60), "beta.pdf revised")
    page.insert_text((40, 100), "beta revised-only synthetic collection evidence")
    replacement.save(beta)
    replacement.close()
    old_sha = rows[1]["sha256"]
    new_sha = hashlib.sha256(beta.read_bytes()).hexdigest()

    client_b = _trusted_app(database, "user-b").test_client()
    client_a = _local_demo_app(database).test_client()
    stale_web = client_b.get("/api/search?q=beta-only-needle")
    assert stale_web.status_code == 200 and stale_web.json["results"] == []
    stale_mcp = _call(database, "search_papers", {"query": "beta-only-needle"}, Principal("user-b"))
    assert stale_mcp["structuredContent"]["results"] == []
    listed_before_reconcile = handle(database, {"jsonrpc": "2.0", "id": 40,
                                                "method": "resources/list"}, Principal("user-b"))
    assert all(old_sha not in item["uri"] for item in listed_before_reconcile["result"]["resources"])

    selection = tmp_path / "selection.jsonl"
    updated_rows = [dict(rows[0]), dict(rows[1], sha256=new_sha)]
    selection.write_text("".join(json.dumps(row) + "\n" for row in updated_rows), encoding="utf-8")
    assert index_selection(database, tmp_path / "sources.yaml", selection, reconcile=True)["added"] == 1

    web_b = client_b.get("/api/search?q=beta%20revised-only")
    assert {row["sha256"] for row in web_b.json["results"]} == {new_sha}
    web_a = client_a.get("/api/search?q=beta%20revised-only")
    assert new_sha not in {row["sha256"] for row in web_a.json["results"]}
    mcp_b = _call(database, "search_papers", {"query": "beta revised-only"}, Principal("user-b"))
    assert {row["sha256"] for row in mcp_b["structuredContent"]["results"]} == {new_sha}
    mcp_a = _call(database, "search_papers", {"query": "beta revised-only"}, Principal("local-dev"))
    assert new_sha not in {row["sha256"] for row in mcp_a["structuredContent"]["results"]}
    assert client_b.get(f"/api/evidence/{new_sha}/1").status_code == 200
    assert client_a.get(f"/api/evidence/{new_sha}/1").status_code == 404
    listed_after_reconcile = handle(database, {"jsonrpc": "2.0", "id": 41,
                                               "method": "resources/list"}, Principal("user-b"))
    assert {item["uri"] for item in listed_after_reconcile["result"]["resources"]} == {
        f"papertrail://documents/{new_sha}"}
    assert handle(database, {"jsonrpc": "2.0", "id": 42, "method": "resources/read",
                             "params": {"uri": f"papertrail://evidence/{new_sha}/1"}},
                  Principal("user-b"))["result"]["contents"]
    assert handle(database, {"jsonrpc": "2.0", "id": 43, "method": "resources/read",
                             "params": {"uri": f"papertrail://evidence/{new_sha}/1"}},
                  Principal("local-dev"))["error"]["code"] == -32602


def test_explicit_local_demo_principal_keeps_existing_local_library_access(tmp_path):
    database, rows = _indexed_library(tmp_path)
    app = _local_demo_app(database)
    client = app.test_client()

    response = client.get("/api/search?q=alpha-only-needle")
    assert response.status_code == 200
    assert [row["sha256"] for row in response.json["results"]] == [rows[0]["sha256"]]
    evidence = client.get(f"/api/evidence/{rows[0]['sha256']}/1")
    assert evidence.status_code == 200
    assert "alpha-only-needle" in evidence.json["text"]


def test_web_missing_principal_fails_closed_despite_client_identity_fields(tmp_path):
    database, rows = _indexed_library(tmp_path)
    client = create_app(database).test_client()
    headers = {"X-User-ID": "local-dev", "X-Papertrail-Principal": "local-dev"}
    assert client.get("/api/search?q=alpha-only-needle", headers=headers).status_code == 401
    assert client.get(f"/api/evidence/{rows[0]['sha256']}/1", headers=headers).status_code == 401


def test_local_demo_principal_is_loopback_only_and_provider_none_does_not_fallback(tmp_path):
    database, _rows = _indexed_library(tmp_path)
    demo = create_app(database, allow_local_dev_principal=True).test_client()
    assert demo.get("/api/search?q=alpha-only-needle",
                    environ_overrides={"REMOTE_ADDR": "192.0.2.10"},
                    headers={"X-User-ID": "local-dev"}).status_code == 401
    provider_none = create_app(database, principal_provider=lambda: None,
                               allow_local_dev_principal=True).test_client()
    assert provider_none.get("/api/search?q=alpha-only-needle").status_code == 401


def test_mcp_protected_routes_require_injected_principal_and_ignore_payload_identity():
    database = Path("unused-unopened.sqlite3")
    for message in (
        {"jsonrpc": "2.0", "id": 51, "method": "tools/call", "user_id": "local-dev",
         "params": {"name": "search_papers", "arguments": {"query": "private", "user_id": "local-dev"}}},
        {"jsonrpc": "2.0", "id": 52, "method": "resources/list", "principal": "local-dev"},
        {"jsonrpc": "2.0", "id": 53, "method": "resources/read",
         "params": {"uri": "papertrail://documents/" + "a" * 64, "user_id": "local-dev"}},
    ):
        response = handle(database, message)
        assert response["error"]["code"] == -32001
    assert handle(database, {"jsonrpc": "2.0", "id": 54, "method": "tools/list"})["result"]["tools"]


def test_legacy_database_migrates_existing_versions_to_local_dev(tmp_path):
    database = tmp_path / "legacy.sqlite3"
    conn = sqlite3.connect(database)
    conn.executescript("""
        CREATE TABLE papers(paper_id TEXT PRIMARY KEY,title_candidate TEXT NOT NULL,
            identity_basis TEXT NOT NULL,identity_value TEXT NOT NULL,
            identity_status TEXT NOT NULL DEFAULT 'provisional');
        CREATE TABLE paper_versions(version_id TEXT PRIMARY KEY,paper_id TEXT NOT NULL,
            sha256 TEXT NOT NULL UNIQUE,source_type TEXT NOT NULL,file_name TEXT NOT NULL,
            file_size INTEGER NOT NULL,page_count INTEGER,parseable_pages INTEGER,
            low_text_pages_json TEXT NOT NULL,parse_status TEXT NOT NULL,
            doi_candidates_json TEXT NOT NULL,parser_version TEXT NOT NULL,indexed_at TEXT NOT NULL);
        INSERT INTO papers VALUES('paper-1','Legacy paper','title','legacy','provisional');
        INSERT INTO paper_versions VALUES('version-1','paper-1','a','original_pdf','legacy.pdf',1,
            1,1,'[]','parsed','[]','old-parser','2026-01-01');
    """)
    conn.close()

    migrated = open_database(database)
    assert "collection_id" in {row[1] for row in migrated.execute("PRAGMA table_info(paper_versions)")}
    migrated.close()
    assert authorized_version_ids(database, "local-dev") == {"version-1"}
    assert authorized_version_ids(database, "user-b") == set()


def test_reindex_keeps_existing_collection_owner(tmp_path, monkeypatch):
    import papertrail.s1_index as s1_index

    database, rows = _indexed_library(tmp_path)
    monkeypatch.setattr(s1_index, "PARSER_VERSION", "acl-migration-test")
    index_selection(database, tmp_path / "sources.yaml", tmp_path / "selection.jsonl")

    assert [row["sha256"] for row in search_papers(
        database, "beta-only-needle", Principal("user-b"))] == [rows[1]["sha256"]]
    assert rows[1]["sha256"] not in {row["sha256"] for row in search_papers(
        database, "beta-only-needle", Principal("local-dev"))}


def test_jsonl_search_export_applies_acl_and_omits_content(tmp_path):
    database, rows = _indexed_library(tmp_path)
    client_a = _local_demo_app(database).test_client()
    client_b = _trusted_app(database, "user-b").test_client()
    response_a = client_a.get("/api/search.jsonl?q=collection%20evidence")
    response_b = client_b.get("/api/search.jsonl?q=collection%20evidence")
    records_a = [json.loads(line) for line in response_a.data.decode().splitlines()]
    records_b = [json.loads(line) for line in response_b.data.decode().splitlines()]
    assert {row["source_sha256"] for row in records_a} == {rows[0]["sha256"]}
    assert {row["source_sha256"] for row in records_b} == {rows[1]["sha256"]}
    assert response_a.headers["X-Export-Scope"] == "retrieval-only"
    assert all(set(row) == {"record_type", "query_id", "source_sha256", "pdf_page", "chunk_id", "rank_score"}
               for row in records_a + records_b)
    assert all(row["record_type"] == "retrieval_result" for row in records_a + records_b)
    assert "alpha-only-needle" not in response_a.get_data(as_text=True)


def test_jsonl_search_export_hashes_caller_supplied_query_id(tmp_path):
    database, _rows = _indexed_library(tmp_path)
    supplied_id = "synthetic-secret-token-for-export-check"
    response = _local_demo_app(database).test_client().get(
        f"/api/search.jsonl?q=collection%20evidence&query_id={supplied_id}")

    body = response.get_data(as_text=True)
    records = [json.loads(line) for line in body.splitlines()]
    assert records
    assert all(row["query_id"] == hashlib.sha256(supplied_id.encode()).hexdigest()
               for row in records)
    assert supplied_id not in body
    assert "alpha-only-needle" not in body


def test_jsonl_search_export_omits_stale_source_after_hash_changes(tmp_path):
    database, rows = _indexed_library(tmp_path)
    pdf = tmp_path / "papers" / "alpha.pdf"
    replacement = fitz.open()
    page = replacement.new_page()
    page.insert_text((40, 60), "alpha revised with changed source bytes")
    replacement.save(pdf)
    replacement.close()
    response = _local_demo_app(database).test_client().get(
        "/api/search.jsonl?q=alpha%20collection%20evidence")
    records = [json.loads(line) for line in response.data.decode().splitlines()]
    assert rows[0]["sha256"] not in {row["source_sha256"] for row in records}


def test_answer_eval_export_denies_foreign_principal_even_for_empty_claims(tmp_path, monkeypatch):
    import papertrail.qa as qa
    database, _rows = _indexed_library(tmp_path)
    monkeypatch.delenv("PAPERTRAIL_LLM_MODEL", raising=False)
    result = qa.ask(database, "notpresenttoken", mode="bm25", generate=False)
    assert result["claims"] == []
    response = _trusted_app(database, "user-b").test_client().get(
        f"/api/answer-eval/{result['conversation_id']}.jsonl")
    assert response.status_code == 404


def test_web_answer_review_is_owner_scoped_and_included_in_jsonl(tmp_path, monkeypatch):
    import papertrail.qa as qa

    database, _rows = _indexed_library(tmp_path)
    result = qa.ask(database, "alpha-only-needle", mode="bm25", generate=False)
    client = _local_demo_app(database).test_client()
    page = client.get(f"/?conversation_id={result['conversation_id']}")
    token = re.search(rb'name="_csrf" value="([^"]+)"', page.data).group(1).decode()
    response = client.post(
        f"/qa/{result['conversation_id']}/{result['turn_id']}/review",
        data={"_csrf": token, "rating": "partially_correct", "note": "synthetic reviewer note"})
    assert response.status_code == 302

    exported = client.get(f"/api/answer-eval/{result['conversation_id']}.jsonl")
    record = json.loads(exported.data.decode().splitlines()[0])
    assert record["human_score"] == "partially_correct"
    assert record["reviewer"] == "local-dev"
    assert record["review_notes"] == "synthetic reviewer note"

    foreign = _trusted_app(database, "user-b").test_client()
    foreign_page = foreign.get("/")
    foreign_token = re.search(rb'name="_csrf" value="([^"]+)"', foreign_page.data).group(1).decode()
    denied = foreign.post(
        f"/qa/{result['conversation_id']}/{result['turn_id']}/review",
        data={"_csrf": foreign_token, "rating": "correct", "note": "forged"})
    assert denied.status_code == 404


def _qa_claim_fixture(tmp_path, quote=None):
    database, rows = _indexed_library(tmp_path)
    digest = rows[0]["sha256"]
    pdf = tmp_path / "papers" / "alpha.pdf"
    with fitz.open(pdf) as doc:
        page_text = doc[0].get_text("text")
    quote = quote or page_text.strip()
    import papertrail.qa as qa
    conn = open_database(database)
    try:
        qa._ensure_qa_schema(conn)
        conn.execute("INSERT INTO qa_conversations(conversation_id,title,created_at,updated_at,owner_id) VALUES(?,?,?,?,?)",
                     ("answer-eval-fixture", "fixture", "2026-11-13T00:00:00+00:00",
                      "2026-11-13T00:00:00+00:00", "local-dev"))
        conn.execute("INSERT INTO qa_turns(turn_id,conversation_id,question,answer,status,retrieval_mode,context_query,created_at,coverage_json,coverage_complete,subquestions_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     ("turn-fixture", "answer-eval-fixture", "Fixture question", "Fixture answer",
                      "generated_claims_reviewed", "bm25", None, "2026-11-13T00:00:00+00:00", "[]", 1,
                      json.dumps(["Fixture subquestion one", "Fixture subquestion two"])))
        evidence = {"sha256": digest, "pdf_page": 1, "quote": quote, "support_evidence": [
            {"sha256": digest, "pdf_page": 1, "quote": quote}]}
        conn.execute("INSERT INTO qa_claims VALUES(?,?,?,?,?)",
                     ("claim-fixture", "turn-fixture", 1, "Fixture claim", json.dumps(evidence)))
        conn.commit()
    finally:
        conn.close()
    return database, pdf


def test_answer_eval_jsonl_exports_claim_and_truncates_verified_evidence(tmp_path):
    database, _pdf = _qa_claim_fixture(tmp_path)
    client = _local_demo_app(database).test_client()
    response = client.get("/api/answer-eval/answer-eval-fixture.jsonl")
    assert response.status_code == 200
    record = json.loads(response.data.decode().splitlines()[0])
    assert record["question"] == "Fixture question" and record["answer"] == "Fixture answer"
    assert record["subquestions"] == ["Fixture subquestion one", "Fixture subquestion two"]
    assert record["claims"][0]["text"] == "Fixture claim"
    assert record["claims"][0]["evidence"][0]["snippet"]
    assert record["claims"][0]["evidence"][0]["snippet_truncated"] is False
    assert record["human_score"] is None and record["reviewer"] is None


def test_answer_eval_jsonl_rejects_expired_claim_source(tmp_path):
    database, pdf = _qa_claim_fixture(tmp_path)
    doc = fitz.open()
    doc.new_page().insert_text((40, 60), "replacement source has different bytes")
    doc.save(pdf)
    doc.close()
    response = _local_demo_app(database).test_client().get(
        "/api/answer-eval/answer-eval-fixture.jsonl")
    assert response.status_code == 404


def test_answer_eval_jsonl_rejects_boolean_page_number(tmp_path):
    database, _pdf = _qa_claim_fixture(tmp_path)
    conn = open_database(database)
    try:
        row = conn.execute("SELECT evidence_json FROM qa_claims WHERE claim_id='claim-fixture'").fetchone()
        evidence = json.loads(row["evidence_json"])
        evidence["support_evidence"][0]["pdf_page"] = True
        conn.execute("UPDATE qa_claims SET evidence_json=? WHERE claim_id='claim-fixture'",
                     (json.dumps(evidence),))
        conn.commit()
    finally:
        conn.close()
    response = _local_demo_app(database).test_client().get(
        "/api/answer-eval/answer-eval-fixture.jsonl")
    assert response.status_code == 409
    assert response.json["error"] == "invalid evidence reference"


def test_answer_eval_jsonl_truncates_long_evidence_snippet(tmp_path):
    database, rows = _indexed_library(tmp_path)
    pdf = tmp_path / "papers" / "alpha.pdf"
    long_text = ("verifiable synthetic evidence phrase " * 20).strip()
    doc = fitz.open()
    page = doc.new_page()
    page.insert_textbox(fitz.Rect(30, 30, 560, 800), long_text, fontsize=9)
    doc.save(pdf)
    doc.close()
    # Reindex fixture to make the replacement SHA an authorized current version.
    config, selection = tmp_path / "sources.yaml", tmp_path / "selection.jsonl"
    rows[0]["sha256"] = hashlib.sha256(pdf.read_bytes()).hexdigest()
    selection.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    index_selection(database, config, selection, reconcile=True)
    conn = open_database(database)
    try:
        import papertrail.qa as qa
        qa._ensure_qa_schema(conn)
        ev = {"sha256": rows[0]["sha256"], "pdf_page": 1, "quote": long_text,
              "support_evidence": [{"sha256": rows[0]["sha256"], "pdf_page": 1, "quote": long_text}]}
        conn.execute("INSERT INTO qa_conversations(conversation_id,title,created_at,updated_at,owner_id) VALUES(?,?,?,?,?)",
                     ("long-evidence", "fixture", "now", "now", "local-dev"))
        conn.execute("INSERT INTO qa_turns(turn_id,conversation_id,question,answer,status,retrieval_mode,context_query,created_at,coverage_json,coverage_complete) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     ("long-turn", "long-evidence", "q", "a", "generated_partial", "bm25", None, "now", "[]", 0))
        conn.execute("INSERT INTO qa_claims VALUES(?,?,?,?,?)",
                     ("long-claim", "long-turn", 1, "claim", json.dumps(ev)))
        conn.commit()
    finally:
        conn.close()
    response = _local_demo_app(database).test_client().get(
        "/api/answer-eval/long-evidence.jsonl")
    assert response.status_code == 200
    evout = json.loads(response.data.decode())["claims"][0]["evidence"][0]
    assert len(evout["snippet"]) == 500 and evout["snippet_truncated"] is True


def test_qa_conversation_owner_is_bound_and_checked_on_reuse_and_history(tmp_path, monkeypatch):
    import papertrail.qa as qa
    database, _rows = _indexed_library(tmp_path)
    monkeypatch.delenv("PAPERTRAIL_LLM_MODEL", raising=False)
    result = qa.ask(database, "notpresenttoken", mode="bm25", generate=False,
                    conversation_id="owned-conversation", principal_id="user-b")
    assert result["claims"] == []
    assert qa.conversation_history(database, "owned-conversation", "user-b")
    import pytest
    with pytest.raises(ValueError, match="conversation not found"):
        qa.conversation_history(database, "owned-conversation", "local-dev")
    with pytest.raises(ValueError, match="conversation not found"):
        qa.ask(database, "follow up", conversation_id="owned-conversation",
               generate=False, principal_id="local-dev")


def test_web_recent_conversations_and_direct_view_are_owner_scoped(tmp_path, monkeypatch):
    import papertrail.qa as qa

    database, _rows = _indexed_library(tmp_path)
    monkeypatch.delenv("PAPERTRAIL_LLM_MODEL", raising=False)
    own = qa.ask(database, "OWNER_A_PRIVATE_TITLE", mode="bm25", generate=False,
                 principal_id="user-a")
    foreign = qa.ask(database, "OWNER_B_PRIVATE_TITLE", mode="bm25", generate=False,
                     principal_id="user-b")

    client = _trusted_app(database, "user-a").test_client()
    home = client.get("/")
    html = home.get_data(as_text=True)
    assert "OWNER_A_PRIVATE_TITLE" in html
    assert "OWNER_B_PRIVATE_TITLE" not in html
    assert client.get(f"/?conversation_id={own['conversation_id']}").status_code == 200
    assert client.get(f"/?conversation_id={foreign['conversation_id']}").status_code == 404


def test_web_library_document_metadata_is_scoped_to_collection_owner(tmp_path):
    database, rows = _indexed_library(tmp_path)

    owner_a = _trusted_app(database, "local-dev").test_client().get("/").get_data(as_text=True)
    owner_b = _trusted_app(database, "user-b").test_client().get("/").get_data(as_text=True)
    assert "alpha.pdf" in owner_a and rows[0]["sha256"][:16] in owner_a
    assert "beta.pdf" not in owner_a and rows[1]["sha256"][:16] not in owner_a
    assert "beta.pdf" in owner_b and rows[1]["sha256"][:16] in owner_b
    assert "alpha.pdf" not in owner_b and rows[0]["sha256"][:16] not in owner_b


def test_updated_and_deleted_sources_invalidate_old_citations_across_http_and_mcp(tmp_path):
    database, rows = _indexed_library(tmp_path)
    root = tmp_path / "papers"
    selection = tmp_path / "selection.jsonl"
    config = tmp_path / "sources.yaml"
    alpha = root / "alpha.pdf"
    beta = root / "beta.pdf"
    old_alpha_sha, beta_sha = rows[0]["sha256"], rows[1]["sha256"]

    replacement = fitz.open()
    page = replacement.new_page()
    page.insert_text((40, 60), "alpha.pdf revised")
    page.insert_text((40, 100), "alpha revised-only evidence appears in this updated synthetic source.")
    replacement.save(alpha)
    replacement.close()
    stale_before_reconcile = handle(database, {"jsonrpc": "2.0", "id": 20,
                                               "method": "resources/read",
                                               "params": {"uri": f"papertrail://documents/{old_alpha_sha}"}},
                                     Principal("local-dev"))
    assert stale_before_reconcile["error"]["code"] == -32602
    stale = index_selection(database, config, selection, reconcile=True)
    assert any(issue["issue"] == "source_missing_or_changed" for issue in stale["issues"])
    assert old_alpha_sha not in {row["sha256"] for row in search_papers(
        database, "alpha-only-needle", Principal("local-dev"))}
    try:
        read_evidence(database, old_alpha_sha, 1, Principal("local-dev"))
    except ValueError as exc:
        assert str(exc) == "original paper not found"
    else:
        raise AssertionError("updated source left old citation readable")
    for uri in (f"papertrail://documents/{old_alpha_sha}",
                f"papertrail://evidence/{old_alpha_sha}/1"):
        stale_resource = handle(database, {"jsonrpc": "2.0", "id": 21,
                                           "method": "resources/read", "params": {"uri": uri}},
                                 Principal("local-dev"))
        assert stale_resource["error"]["code"] == -32602

    new_alpha_sha = hashlib.sha256(alpha.read_bytes()).hexdigest()
    selected_rows = [dict(rows[1]), dict(rows[0], sha256=new_alpha_sha)]
    selection.write_text("".join(json.dumps(row) + "\n" for row in selected_rows), encoding="utf-8")
    assert index_selection(database, config, selection, reconcile=True)["added"] == 1
    assert "alpha revised-only evidence" in read_evidence(
        database, new_alpha_sha, 1, Principal("local-dev"))["text"]

    beta.unlink()
    for uri in (f"papertrail://documents/{beta_sha}",
                f"papertrail://evidence/{beta_sha}/1"):
        stale_deleted_source = handle(database, {"jsonrpc": "2.0", "id": 30,
                                                 "method": "resources/read", "params": {"uri": uri}},
                                      Principal("user-b"))
        assert stale_deleted_source["error"]["code"] == -32602
    deleted = index_selection(database, config, selection, reconcile=True)
    assert any(issue["issue"] == "source_missing_or_changed" for issue in deleted["issues"])
    assert beta_sha not in {row["sha256"] for row in search_papers(
        database, "beta-only-needle", Principal("user-b"))}
    mcp_read = handle(database, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                 "params": {"name": "get_evidence", "arguments": {
                                     "sha256": beta_sha, "page": 1}}}, Principal("user-b"))
    assert mcp_read["result"]["isError"] is True
    for uri in (f"papertrail://documents/{beta_sha}",
                f"papertrail://evidence/{beta_sha}/1"):
        deleted_resource = handle(database, {"jsonrpc": "2.0", "id": 31,
                                             "method": "resources/read", "params": {"uri": uri}},
                                  Principal("user-b"))
        assert deleted_resource["error"]["code"] == -32602
    client = _trusted_app(database, "user-b").test_client()
    assert client.get(f"/api/evidence/{beta_sha}/1").status_code == 404
