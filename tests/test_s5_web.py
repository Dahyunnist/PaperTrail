import io
import json
import re
import sqlite3
import time
from pathlib import Path

import fitz
import yaml
import pytest

from papertrail.audit import _hash
from papertrail.s1_index import search
from papertrail.web import create_app
from papertrail.workspace import library_documents, list_uploads, register_upload


def _local_demo_app(*args, **kwargs):
    return create_app(*args, allow_local_dev_principal=True, **kwargs)


def _pdf(title: str, paragraphs: list[str]) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((40, 55), title, fontsize=16)
    y = 95
    for paragraph in paragraphs:
        page.insert_text((40, y), paragraph, fontsize=10)
        y += 28
    doc.set_metadata({"title": title})
    content = doc.tobytes()
    doc.close()
    return content


def _csrf(response) -> str:
    match = re.search(rb'name="_csrf" value="([^"]+)"', response.data)
    assert match
    return match.group(1).decode()


def _wait_for_job(client, response) -> dict:
    match = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
                      response.get_data(as_text=True))
    assert match
    for _ in range(100):
        job_response = client.get(f"/jobs/{match.group(1)}")
        job = job_response.get_json()
        if job["state"] in {"succeeded", "succeeded_with_issues", "failed"}:
            return job
        time.sleep(0.05)
    raise AssertionError("索引任务未及时结束")


def test_web_renders_all_distinct_supporting_evidence(tmp_path, monkeypatch):
    import papertrail.web as web

    primary = {"quote": "Primary source quote.", "title": "Paper A", "version_id": "v1",
               "pdf_page": 2, "sha256": "a" * 64}
    secondary = {"quote": "Secondary source quote.", "title": "Paper B", "version_id": "v2",
                 "pdf_page": 7, "sha256": "b" * 64}
    duplicate = dict(primary)
    primary["support_evidence"] = [duplicate, secondary]
    monkeypatch.setattr(web, "conversation_history", lambda *_args: [{
        "turn_id": "turn-fixture",
        "question": "Compare both papers.", "answer": "A supported comparison.",
        "subquestions": ["What method does Paper A use?", "What result does Paper B report?"],
        "claims": [{"text": "Shared claim.", "evidence": primary}],
        "coverage_complete": True, "coverage_gaps": [],
    }])
    app = _local_demo_app(tmp_path / "workspace.sqlite3", tmp_path / "uploads")
    app.config.update(TESTING=True)

    response = app.test_client().get("/?conversation_id=example")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert html.count("Primary source quote.") == 1
    assert html.count("Secondary source quote.") == 1
    assert "版本 v1" in html and "版本 v2" in html
    assert "PDF 第 2 页" in html
    assert "PDF 第 7 页" in html
    assert "覆盖审查：完整" in html
    assert "问题拆解：" in html
    assert "What method does Paper A use?" in html
    assert 'href="/api/answer-eval/example.jsonl"' in html
    assert "保存人工评分" in html


def test_local_web_learning_loop_upload_qa_notes_comparison_report_and_delete(tmp_path):
    db = tmp_path / "workspace.sqlite3"
    uploads = tmp_path / "uploads"
    app = _local_demo_app(db, uploads)
    app.config.update(TESTING=True)
    client = app.test_client()

    page = client.get("/")
    assert page.status_code == 200
    assert b"PaperTrail" in page.data
    token = _csrf(page)
    rejected = client.post("/notes", data={"concept": "x", "body": "y"})
    assert rejected.status_code == 400

    a_bytes = _pdf("CTGAN Categorical Noise A", [
        "CTGAN evaluates mixed continuous and discrete columns with reliable likelihood and utility measurements.",
        "This method uses multinomial noise for categorical features and Gaussian noise for continuous variables.",
    ])
    b_bytes = _pdf("CTGAN Categorical Noise B", [
        "This approach avoids multinomial noise for categorical features and uses continuous feature values.",
    ])
    for name, payload in (("paper-a.pdf", a_bytes), ("paper-b.pdf", b_bytes)):
        response = client.post("/uploads", data={"_csrf": token,
            "pdf": (io.BytesIO(payload), name)}, content_type="multipart/form-data", follow_redirects=True)
        assert response.status_code == 200
        assert "后台索引任务已排队" in response.get_data(as_text=True)
        assert _wait_for_job(client, response)["state"] == "succeeded"
        token = _csrf(response)
    assert len(list_uploads(db)) == 2

    response = client.post("/ask", data={"_csrf": token, "question": "What does CTGAN evaluate?"},
                           follow_redirects=True)
    assert response.status_code == 200
    assert "PDF 第 1 页" in response.get_data(as_text=True)
    token = _csrf(response)

    response = client.post("/notes", data={"_csrf": token, "concept": "私人概念",
        "body": "personal-private-marker should never enter paper retrieval."}, follow_redirects=True)
    assert response.status_code == 200 and "私人概念".encode() in response.data
    assert search(db, "personal-private-marker", source_type="original_pdf") == []
    token = _csrf(response)

    response = client.post("/compare", data={"_csrf": token, "topic": "categorical noise",
        "claim": "uses multinomial noise for categorical features"}, follow_redirects=True)
    assert response.status_code == 200
    assert b"unclassified" in response.data
    token = _csrf(response)
    report_response = client.get("/reports/study.json")
    report = json.loads(report_response.data)
    assert report["progress"]["documents"] == 2
    assert report["progress"]["personal_notes"] == 1
    assert report["question_turns"] and report["comparisons"]
    assert "personal-private-marker" in json.dumps(report["personal_notes"], ensure_ascii=False)
    assert "E:\\" not in report_response.get_data(as_text=True)
    assert all("path" not in evidence for comparison in report["comparisons"]
               for evidence in comparison["evidence"])

    upload = list_uploads(db)[0]
    path = upload["stored_path"]
    response = client.post(f"/uploads/{upload['upload_id']}/delete", data={"_csrf": token}, follow_redirects=True)
    assert response.status_code == 200
    assert len(list_uploads(db)) == 1
    assert not Path(path).exists()


def test_web_can_index_explicit_authorized_selection(tmp_path):
    root = tmp_path / "authorized"
    root.mkdir()
    source = root / "configured.pdf"
    source.write_bytes(_pdf("Configured Research Paper", [
        "A configured paper provides enough text to establish an indexable native PDF source."
    ]))
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "approved", "path": str(root)}]}), encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    selection.write_text(json.dumps({"root_id": "approved", "file_name": source.name,
        "relative_path": source.name, "sha256": _hash(source), "kind": "pdf",
        "source_type": "original_pdf"}) + "\n", encoding="utf-8")
    app = _local_demo_app(tmp_path / "workspace.sqlite3", tmp_path / "uploads", config, selection)
    app.config.update(TESTING=True)
    client = app.test_client()
    page = client.get("/")
    response = client.post("/index-selected", data={"_csrf": _csrf(page)}, follow_redirects=True)
    assert response.status_code == 200
    assert _wait_for_job(client, response)["state"] == "succeeded"
    response = client.get("/")
    assert b"Configured Research Paper" in response.data
    response = client.post("/uploads", data={"_csrf": _csrf(response),
        "pdf": (io.BytesIO(source.read_bytes()), "duplicate.pdf")},
        content_type="multipart/form-data", follow_redirects=True)
    assert response.status_code == 200
    assert len(library_documents(tmp_path / "workspace.sqlite3")) == 1
    duplicate = list_uploads(tmp_path / "workspace.sqlite3")[0]
    response = client.post(f"/uploads/{duplicate['upload_id']}/delete",
                           data={"_csrf": _csrf(response)}, follow_redirects=True)
    assert response.status_code == 200
    assert len(library_documents(tmp_path / "workspace.sqlite3")) == 1
    assert search(tmp_path / "workspace.sqlite3", "configured paper", source_type="original_pdf")


def test_personal_uploads_are_scoped_to_trusted_principal(tmp_path):
    from papertrail.access import Principal

    database = tmp_path / "workspace.sqlite3"
    upload_root = tmp_path / "uploads"
    upload_root.mkdir()
    path_a, path_b = upload_root / "a.pdf", upload_root / "b.pdf"
    path_a.write_bytes(b"synthetic A")
    path_b.write_bytes(b"synthetic B")
    register_upload(database, "upload-a", "a" * 64, "owned-a.pdf", path_a,
                    owner_id="user-a")
    register_upload(database, "upload-b", "b" * 64, "owned-b.pdf", path_b,
                    owner_id="user-b")

    identity = {"user_id": "user-a"}
    app = create_app(database, upload_root,
                     principal_provider=lambda: Principal(identity["user_id"]))
    client = app.test_client()
    page = client.get("/")
    page_text = page.get_data(as_text=True)
    assert "owned-a.pdf" in page_text and "owned-b.pdf" not in page_text
    response = client.post("/uploads/upload-b/delete", data={"_csrf": _csrf(page)})
    assert response.status_code == 302
    assert path_b.is_file()
    assert [row["upload_id"] for row in list_uploads(database, "user-b")] == ["upload-b"]

    identity["user_id"] = "user-b"
    page = client.get("/")
    page_text = page.get_data(as_text=True)
    assert "owned-b.pdf" in page_text and "owned-a.pdf" not in page_text
    response = client.post("/uploads/upload-b/delete", data={"_csrf": _csrf(page)})
    assert response.status_code == 302
    assert not path_b.exists()
    assert [row["upload_id"] for row in list_uploads(database, "user-a")] == ["upload-a"]


def test_web_cannot_list_or_delete_another_principals_upload(tmp_path, monkeypatch):
    from papertrail.access import Principal
    import papertrail.jobs as jobs

    identity = {"user_id": "user-a"}
    database = tmp_path / "workspace.sqlite3"
    upload_root = tmp_path / "uploads"
    app = create_app(database, upload_root,
                     principal_provider=lambda: Principal(identity["user_id"]))
    app.config.update(TESTING=True)
    monkeypatch.setattr(jobs, "_wake", lambda _database: None)
    client = app.test_client()
    page = client.get("/")
    response = client.post("/uploads", data={
        "_csrf": _csrf(page),
        "pdf": (io.BytesIO(_pdf("Synthetic owner A", [
            "Synthetic PDF upload content for owner isolation regression."])), "owner-a.pdf"),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert response.status_code == 200
    upload = list_uploads(database, "user-a")[0]
    stored_path = Path(upload["stored_path"])
    with sqlite3.connect(database) as conn:
        job_id = conn.execute("SELECT job_id FROM index_jobs").fetchone()[0]
    assert client.get(f"/jobs/{job_id}").status_code == 200

    identity["user_id"] = "user-b"
    page = client.get("/")
    assert "owner-a.pdf" not in page.get_data(as_text=True)
    assert client.get(f"/jobs/{job_id}").status_code == 404
    response = client.post(f"/uploads/{upload['upload_id']}/delete",
                           data={"_csrf": _csrf(page)})
    assert response.status_code == 302
    assert stored_path.is_file()
    assert list_uploads(database, "user-a")


def test_legacy_upload_rows_migrate_to_local_dev_owner(tmp_path):
    database = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE user_uploads (upload_id TEXT PRIMARY KEY, version_id TEXT, "
                     "sha256 TEXT NOT NULL, original_name TEXT NOT NULL, stored_path TEXT NOT NULL, "
                     "state TEXT NOT NULL, issue TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)")
        conn.execute("INSERT INTO user_uploads VALUES(?,?,?,?,?,?,?,?)",
                     ("legacy-upload", None, "c" * 64, "legacy.pdf", "legacy.pdf",
                      "indexed", "", "2026-11-15T00:00:00+00:00"))
    rows = list_uploads(database, "local-dev")
    assert len(rows) == 1 and rows[0]["owner_id"] == "local-dev"
    assert list_uploads(database, "user-a") == []


def test_web_uses_configured_retrieval_mode_and_evidence_limit(tmp_path, monkeypatch):
    import papertrail.web as web

    seen = {}
    def fake_ask(database, question, conversation_id, *, limit, mode, principal_id,
                 principal_tenant_id):
        seen.update(database=database, question=question, conversation_id=conversation_id,
                    limit=limit, mode=mode, principal_id=principal_id,
                    principal_tenant_id=principal_tenant_id)
        return {"claims": [{}], "conversation_id": "demo-conversation"}
    monkeypatch.setattr(web, "ask", fake_ask)
    app = _local_demo_app(tmp_path / "workspace.sqlite3", tmp_path / "uploads")
    app.config.update(TESTING=True, QA_MODE="hybrid_bge_wide", QA_LIMIT=8)
    client = app.test_client()
    page = client.get("/")
    response = client.post("/ask", data={"_csrf": _csrf(page), "question": "How does the method work?"})
    assert response.status_code == 302
    assert seen["mode"] == "hybrid_bge_wide"
    assert seen["limit"] == 8
    assert seen["principal_id"] == "local-dev"
    assert seen["principal_tenant_id"] is None


def test_web_requires_trusted_principal_when_authentication_is_required(tmp_path):
    app = create_app(tmp_path / "workspace.sqlite3", tmp_path / "uploads")
    app.config.update(TESTING=True)
    client = app.test_client()
    assert client.get("/").status_code == 401


def test_web_rejects_invalid_identity_provider_result(tmp_path):
    app = create_app(tmp_path / "workspace.sqlite3", tmp_path / "uploads",
                     principal_provider=lambda: None)
    app.config.update(TESTING=True)
    client = app.test_client()
    assert client.get("/reports/study.json").status_code == 401
    assert client.post("/compare/evidence/evidence-1/label").status_code == 401


def test_web_review_passes_trusted_principal_to_audit_record(tmp_path, monkeypatch):
    import papertrail.web as web
    from papertrail.access import Principal

    seen = {}
    def fake_label(_database, evidence_id, label, rationale, *, reviewer_id):
        seen.update(evidence_id=evidence_id, label=label, rationale=rationale, reviewer_id=reviewer_id)
    monkeypatch.setattr(web, "label_evidence", fake_label)
    app = create_app(tmp_path / "workspace.sqlite3", tmp_path / "uploads",
                     principal_provider=lambda: Principal("reviewer-a"))
    app.config.update(TESTING=True)
    client = app.test_client()
    page = client.get("/")
    response = client.post("/compare/evidence/evidence-1/label", data={
        "_csrf": _csrf(page), "comparison_id": "comparison-1", "label": "supports",
        "rationale": "Synthetic review."})
    assert response.status_code == 302
    assert seen["reviewer_id"] == "reviewer-a"


def test_web_rejects_cross_workspace_export_and_review_overrides(tmp_path):
    from papertrail.access import Principal

    app = create_app(tmp_path / "workspace.sqlite3", tmp_path / "uploads")
    app.config.update(TESTING=True, PRINCIPAL_PROVIDER=lambda: Principal("reviewer-a"))
    client = app.test_client()
    assert client.get("/reports/study.json?workspace_id=other").status_code == 403
    token = _csrf(client.get("/"))
    assert client.post("/compare/evidence/evidence-1/label", data={
        "_csrf": token, "workspace_id": "other", "comparison_id": "c",
        "label": "supports"}).status_code == 403


@pytest.mark.parametrize(("job_state", "safe_error"), [
    ("failed", "index_job_failed"),
    ("succeeded_with_issues", "index_job_completed_with_issues"),
])
def test_job_status_does_not_expose_internal_failure_details(tmp_path, monkeypatch, job_state, safe_error):
    import papertrail.jobs as jobs
    from papertrail.access import Principal

    database = tmp_path / "jobs.sqlite3"
    monkeypatch.setattr(jobs, "_wake", lambda _database: None)
    job_id = jobs.enqueue_index(database, tmp_path / "sources.yaml", tmp_path / "selection.jsonl",
                                owner_id="user-a")
    secret_detail = "RuntimeError: failed at C:/synthetic-private-root/document.pdf token=synthetic-secret"
    with jobs._connect(database) as conn:
        conn.execute("UPDATE index_jobs SET state=?,error=? WHERE job_id=?",
                     (job_state, secret_detail, job_id))

    app = create_app(database, tmp_path / "uploads",
                     principal_provider=lambda: Principal("user-a"))
    app.config.update(TESTING=True)
    response = app.test_client().get(f"/jobs/{job_id}")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["state"] == job_state
    assert payload["error"] == safe_error
    assert "synthetic-private-root" not in response.get_data(as_text=True)
    assert "synthetic-secret" not in response.get_data(as_text=True)


def test_same_user_in_other_tenant_cannot_list_export_or_review(tmp_path):
    from papertrail.access import Principal
    from papertrail.qa import ask

    db = tmp_path / "tenant.sqlite3"
    turn = ask(db, "RedOnlyMarker", generate=False, principal_id="reader", principal_tenant_id="red")
    cid = turn["conversation_id"]
    app = create_app(db, tmp_path / "uploads", principal_provider=lambda: Principal("reader", "blue"))
    client = app.test_client()
    home = client.get("/")
    assert home.status_code == 200 and b"RedOnlyMarker" not in home.data
    assert client.get(f"/?conversation_id={cid}").status_code == 404
    assert client.get(f"/api/answer-eval/{cid}.jsonl").status_code == 404
    assert client.post(f"/qa/{cid}/{turn['turn_id']}/review",
                       data={"_csrf": _csrf(home), "rating": "good"}).status_code == 404


def test_public_workbench_verified_followup_and_revocation(tmp_path, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from papertrail.qa import conversation_history
    from scripts.readiness_public import MANIFEST, load, sha

    monkeypatch.delenv("PAPERTRAIL_LLM_MODEL", raising=False)
    db = tmp_path / "web.sqlite3"
    client = _local_demo_app(db, tmp_path / "uploads").test_client()
    source = load(MANIFEST)["sources"][0]
    pdf = Path(source["local_pdf"])
    assert sha(pdf) == source["local_pdf_sha256"]
    token = _csrf(client.get("/"))
    upload = client.post("/uploads", data={"_csrf": token,
                         "pdf": (io.BytesIO(pdf.read_bytes()), pdf.name)}, follow_redirects=True)
    assert _wait_for_job(client, upload)["state"] == "succeeded"

    def ask(question, cid=""):
        resp = client.post("/ask", data={"_csrf": token, "conversation_id": cid,
                                         "question": question}, follow_redirects=True)
        assert resp.status_code == 200
        return parse_qs(urlsplit(resp.request.url).query)["conversation_id"][0]

    cid = ask("How should researchers disseminate research to their intended audience?")
    assert ask("Which audience?", cid) == cid
    turns = conversation_history(db, cid)
    assert len(turns) == 2
    for turn in turns:
        ref = turn["claims"][0]["evidence"]
        assert ref["pdf_page"] > 0 and ref["sha256"] == source["local_pdf_sha256"]
    missing = ask("Where is zephyriumXYZ90248?")
    assert not conversation_history(db, missing)[0]["claims"]
    uid = list_uploads(db)[0]["upload_id"]
    client.post(f"/uploads/{uid}/delete", data={"_csrf": token})
    assert client.get("/", query_string={"conversation_id": cid}).status_code == 404
