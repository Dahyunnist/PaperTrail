"""Durable, single-process background index queue."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_EVENTS: dict[str, threading.Event] = {}
_THREADS: dict[str, threading.Thread] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect(database: Path) -> sqlite3.Connection:
    database.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(database, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("""CREATE TABLE IF NOT EXISTS index_jobs (
        job_id TEXT PRIMARY KEY, state TEXT NOT NULL, payload_json TEXT NOT NULL,
        progress_json TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        owner_id TEXT NOT NULL DEFAULT 'local-dev')""")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(index_jobs)")}
    if "owner_id" not in columns:
        conn.execute("ALTER TABLE index_jobs ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local-dev'")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_index_jobs_owner_created "
                 "ON index_jobs(owner_id,created_at DESC)")
    return conn


def recover_jobs(database: Path) -> int:
    with _connect(database) as conn:
        cursor = conn.execute("UPDATE index_jobs SET state='queued',updated_at=? WHERE state='running'", (_now(),))
        resumed_count = cursor.rowcount
    if resumed_count:
        from .trace import emit
        emit("checkpoint_resume", component="index_jobs", resumed_count=resumed_count)
    return resumed_count


def enqueue_index(database: Path, sources: Path, selection: Path,
                  upload_id: str | None = None, reconcile: bool = False, *,
                  owner_id: str = "local-dev") -> str:
    if not isinstance(owner_id, str) or not owner_id.strip():
        raise ValueError("job owner_id must be non-empty")
    job_id = str(uuid.uuid4())
    payload = {"sources": str(sources.resolve()), "selection": str(selection.resolve()),
               "upload_id": upload_id, "reconcile": reconcile}
    with _connect(database) as conn:
        conn.execute("INSERT INTO index_jobs "
                     "(job_id,state,payload_json,progress_json,attempts,error,created_at,updated_at,owner_id) "
                     "VALUES(?,?,?,?,0,NULL,?,?,?)",
                     (job_id, "queued", json.dumps(payload), json.dumps({"completed": 0, "total": 0}),
                      _now(), _now(), owner_id))
    _wake(database)
    return job_id


def get_job(database: Path, job_id: str, owner_id: str = "local-dev") -> dict[str, Any] | None:
    with _connect(database) as conn:
        row = conn.execute("SELECT * FROM index_jobs WHERE job_id=? AND owner_id=?",
                           (job_id, owner_id)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["progress"] = json.loads(item.pop("progress_json"))
    item.pop("payload_json", None)
    return item


def recent_jobs(database: Path, limit: int = 10, owner_id: str = "local-dev") -> list[dict[str, Any]]:
    with _connect(database) as conn:
        ids = [row[0] for row in conn.execute(
            "SELECT job_id FROM index_jobs WHERE owner_id=? ORDER BY created_at DESC LIMIT ?",
            (owner_id, limit))]
    return [job for job_id in ids if (job := get_job(database, job_id, owner_id))]


def _index_result_summary(result: dict[str, Any]) -> dict[str, int | float]:
    """Expose aggregate indexing counters without paths or source text."""
    numeric_fields = (
        "selected", "added", "duplicates", "sections", "chunks", "low_text_documents",
        "reused_pages", "reparsed_pages", "extracted_pages", "layout_parsed_pages",
        "layout_reused_pages", "elapsed_ms",
    )
    summary: dict[str, int | float] = {}
    for field in numeric_fields:
        value = result.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            summary[field] = value
    issues = result.get("issues")
    if isinstance(issues, list):
        summary["issue_count"] = len(issues)
    return summary


def _wake(database: Path) -> None:
    key = str(database.resolve())
    with _LOCK:
        event = _EVENTS.setdefault(key, threading.Event())
        event.set()
        thread = _THREADS.get(key)
        if thread and thread.is_alive():
            return
        thread = threading.Thread(target=_run, args=(database, event), daemon=True,
                                  name=f"papertrail-index-{database.stem}")
        _THREADS[key] = thread
        thread.start()


def _run(database: Path, event: threading.Event) -> None:
    key = str(database.resolve())
    recover_jobs(database)
    while True:
        event.clear()
        with _connect(database) as conn:
            row = conn.execute("SELECT * FROM index_jobs WHERE state='queued' ORDER BY created_at LIMIT 1").fetchone()
            if row:
                conn.execute("UPDATE index_jobs SET state='running',attempts=attempts+1,updated_at=? WHERE job_id=?",
                             (_now(), row["job_id"]))
        if not row:
            event.wait()
            continue
        job_id = row["job_id"]
        payload = json.loads(row["payload_json"])
        try:
            from .s1_index import index_selection, inspect_document
            from .workspace import update_upload

            def progress(done: int, total: int, current: str) -> None:
                with _connect(database) as conn:
                    conn.execute("UPDATE index_jobs SET progress_json=?,updated_at=? WHERE job_id=?",
                                 (json.dumps({"completed": done, "total": total, "current": current}, ensure_ascii=False),
                                  _now(), job_id))

            result = index_selection(Path(database), Path(payload["sources"]), Path(payload["selection"]),
                                     progress_callback=progress,
                                     reconcile=bool(payload.get("reconcile", False)))
            issues = result.get("issues", [])
            state = "succeeded" if not issues else "succeeded_with_issues"
            error = json.dumps(issues, ensure_ascii=False) if issues else None
            with _connect(database) as conn:
                row_progress = conn.execute("SELECT progress_json FROM index_jobs WHERE job_id=?",
                                             (job_id,)).fetchone()
                progress_data = json.loads(row_progress[0]) if row_progress else {}
                progress_data["index_summary"] = _index_result_summary(result)
                conn.execute("UPDATE index_jobs SET progress_json=?,updated_at=? WHERE job_id=?",
                             (json.dumps(progress_data, ensure_ascii=False), _now(), job_id))
            if payload.get("upload_id"):
                upload_id = payload["upload_id"]
                upload = _upload_row(database, upload_id)
                version = inspect_document(database, upload["sha256"][:16]) if upload else None
                upload_state = "indexed" if version and not issues else "needs_attention"
                update_upload(database, upload_id, upload_state, error or "",
                              version["version_id"] if version else None)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if row["attempts"] < 2:
                state = "queued"
            else:
                state = "failed"
        with _connect(database) as conn:
            conn.execute("UPDATE index_jobs SET state=?,error=?,updated_at=? WHERE job_id=?",
                         (state, error, _now(), job_id))
        if state == "queued":
            event.set()
        if payload.get("upload_id") and state != "queued":
            if state == "failed":
                from .workspace import update_upload
                update_upload(database, payload["upload_id"], "failed", error or "index job failed")
            Path(payload["sources"]).unlink(missing_ok=True)
            Path(payload["selection"]).unlink(missing_ok=True)


def _upload_row(database: Path, upload_id: str) -> dict[str, Any] | None:
    # Upload schemas are owned by workspace; query only after it initialized the table.
    with _connect(database) as conn:
        try:
            row = conn.execute("SELECT sha256 FROM user_uploads WHERE upload_id=?", (upload_id,)).fetchone()
        except sqlite3.OperationalError:
            return None
    return dict(row) if row else None
