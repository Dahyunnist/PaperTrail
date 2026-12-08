from pathlib import Path

import pytest

import papertrail.jobs as jobs


class _StopWorker(Exception):
    pass


class _StopWhenIdle:
    def clear(self):
        pass

    def set(self):
        pass

    def wait(self):
        raise _StopWorker


def test_recovered_upload_job_keeps_retry_inputs_until_terminal_state(tmp_path, monkeypatch):
    from papertrail.workspace import list_uploads, register_upload

    database = tmp_path / "library.sqlite3"
    sources = tmp_path / "sources.yaml"
    selection = tmp_path / "selection.jsonl"
    sources.write_text("synthetic sources", encoding="utf-8")
    selection.write_text("synthetic selection", encoding="utf-8")
    stored_upload = tmp_path / "uploads" / "synthetic.pdf"
    stored_upload.parent.mkdir()
    stored_upload.write_bytes(b"synthetic upload bytes")
    register_upload(database, "upload-1", "a" * 64, "synthetic.pdf", stored_upload)
    monkeypatch.setattr(jobs, "_wake", lambda _database: None)
    job_id = jobs.enqueue_index(database, sources, selection, upload_id="upload-1")
    with jobs._connect(database) as conn:
        conn.execute("UPDATE index_jobs SET state='running',attempts=1 WHERE job_id=?", (job_id,))

    attempts = []

    def index_selection(_database, received_sources, received_selection, **_kwargs):
        attempts.append((Path(received_sources).is_file(), Path(received_selection).is_file()))
        assert attempts[-1] == (True, True)
        if len(attempts) == 1:
            raise RuntimeError("synthetic transient failure")
        return {"issues": [], "selected": 1, "reused_pages": 3, "reparsed_pages": 1,
                "layout_reused_pages": 3, "layout_parsed_pages": 1,
                "elapsed_ms": 12.5, "source_path": "must-not-escape"}

    import papertrail.s1_index as indexer
    monkeypatch.setattr(indexer, "index_selection", index_selection)
    monkeypatch.setattr(indexer, "inspect_document", lambda *_args: {"version_id": "version-1"})

    with pytest.raises(_StopWorker):
        jobs._run(database, _StopWhenIdle())

    job = jobs.get_job(database, job_id)
    assert job["state"] == "succeeded"
    assert job["progress"]["index_summary"] == {
        "selected": 1, "reused_pages": 3, "reparsed_pages": 1,
        "layout_reused_pages": 3, "layout_parsed_pages": 1,
        "elapsed_ms": 12.5, "issue_count": 0,
    }
    assert "source_path" not in job["progress"]["index_summary"]
    assert attempts == [(True, True), (True, True)]
    upload = list_uploads(database)[0]
    assert upload["state"] == "indexed"
    assert upload["version_id"] == "version-1"
    assert not sources.exists()
    assert not selection.exists()


def test_terminally_failed_upload_job_updates_workspace_state(tmp_path, monkeypatch):
    from papertrail.workspace import list_uploads, register_upload

    database = tmp_path / "failed-upload.sqlite3"
    sources = tmp_path / "sources.yaml"
    selection = tmp_path / "selection.jsonl"
    sources.write_text("synthetic sources", encoding="utf-8")
    selection.write_text("synthetic selection", encoding="utf-8")
    stored_upload = tmp_path / "uploads" / "synthetic.pdf"
    stored_upload.parent.mkdir()
    stored_upload.write_bytes(b"synthetic upload bytes")
    register_upload(database, "upload-failed", "b" * 64, "synthetic.pdf", stored_upload)
    monkeypatch.setattr(jobs, "_wake", lambda _database: None)
    job_id = jobs.enqueue_index(database, sources, selection, upload_id="upload-failed")
    calls = []
    upload_states_during_retries = []

    def always_fail(_database, _sources, _selection, **_kwargs):
        calls.append(1)
        upload_states_during_retries.append(list_uploads(database)[0]["state"])
        raise RuntimeError("synthetic terminal index failure")

    import papertrail.s1_index as indexer
    monkeypatch.setattr(indexer, "index_selection", always_fail)

    with pytest.raises(_StopWorker):
        jobs._run(database, _StopWhenIdle())

    job = jobs.get_job(database, job_id)
    upload = list_uploads(database)[0]
    assert job["state"] == "failed"
    assert len(calls) > 1
    assert set(upload_states_during_retries) == {"processing"}
    assert upload["state"] == "failed"
    assert "synthetic terminal index failure" in upload["issue"]
    assert not sources.exists()
    assert not selection.exists()


def test_index_job_status_is_scoped_to_owner(tmp_path, monkeypatch):
    database = tmp_path / "jobs.sqlite3"
    monkeypatch.setattr(jobs, "_wake", lambda _database: None)
    job_id = jobs.enqueue_index(database, tmp_path / "sources.yaml", tmp_path / "selection.jsonl",
                                owner_id="user-a")
    assert jobs.get_job(database, job_id, "user-a")["owner_id"] == "user-a"
    assert jobs.get_job(database, job_id, "user-b") is None


def test_legacy_index_jobs_migrate_to_local_dev_owner(tmp_path):
    import sqlite3

    database = tmp_path / "legacy-jobs.sqlite3"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE index_jobs (job_id TEXT PRIMARY KEY, state TEXT NOT NULL, "
                     "payload_json TEXT NOT NULL, progress_json TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, "
                     "error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
        conn.execute("INSERT INTO index_jobs VALUES(?,?,?,?,?,?,?,?)",
                     ("legacy-job", "succeeded", "{}", "{}", 1, None,
                      "2026-11-15T00:00:00+00:00", "2026-11-15T00:00:00+00:00"))
    job = jobs.get_job(database, "legacy-job", "local-dev")
    assert job["owner_id"] == "local-dev"
    assert jobs.get_job(database, "legacy-job", "user-a") is None


def test_recover_jobs_emits_only_for_running_to_queued_transition(tmp_path, monkeypatch):
    import json
    target = tmp_path / "trace.jsonl"
    monkeypatch.setenv("PAPERTRAIL_TRACE_JSONL", str(target))
    database = tmp_path / "resume.sqlite3"
    with jobs._connect(database) as conn:
        conn.execute("INSERT INTO index_jobs VALUES(?,?,?,?,?,?,?,?,?)",
                     ("running-job", "running", "{}", "{}", 1, None, "now", "now", "local-dev"))
    assert jobs.recover_jobs(database) == 1
    assert jobs.recover_jobs(database) == 0
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["event_name"] == "checkpoint_resume"
    assert rows[0]["resumed_count"] == 1
    from papertrail.run_manifest import validate_trace_event
    assert validate_trace_event(rows[0]) == []


def test_index_result_summary_accepts_only_aggregate_numeric_fields():
    summary = jobs._index_result_summary({
        "reused_pages": 2, "reparsed_pages": 1, "elapsed_ms": 4.25,
        "selected": True, "file_name": "private-name.pdf", "issues": [{"detail": "source text"}],
    })
    assert summary == {"reused_pages": 2, "reparsed_pages": 1,
                       "elapsed_ms": 4.25, "issue_count": 1}
