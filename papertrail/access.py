"""Shared principal and collection authorization for evidence reads."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .acl_sql import collection_read_params, collection_read_predicate
from .s1_index import open_database, search as bm25_search


@dataclass(frozen=True)
class Principal:
    user_id: str
    tenant_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.user_id, str) or not self.user_id.strip():
            raise ValueError("principal user_id must be non-empty")
        if self.tenant_id is not None and (not isinstance(self.tenant_id, str) or not self.tenant_id.strip()):
            raise ValueError("principal tenant_id must be non-empty when provided")


LOCAL_PRINCIPAL = Principal("local-dev")


def create_collection(database: Path, collection_id: str, owner_id: str,
                     tenant_id: str | None = None) -> None:
    if not collection_id.strip() or not owner_id.strip() or (tenant_id is not None and not tenant_id.strip()):
        raise ValueError("collection_id, owner_id, and optional tenant_id must be non-empty")
    tenant = tenant_id or owner_id
    conn = open_database(database)
    try:
        conn.execute("INSERT INTO collections(collection_id,owner_id,tenant_id) VALUES(?,?,?)",
                     (collection_id, owner_id, tenant))
        conn.execute("INSERT INTO collection_memberships(collection_id,tenant_id,user_id,access_level) "
                     "VALUES(?,?,?,'owner')", (collection_id, tenant, owner_id))
        conn.commit()
    finally:
        conn.close()


def assign_version_to_collection(database: Path, version_id: str, collection_id: str) -> None:
    conn = open_database(database)
    try:
        cursor = conn.execute("UPDATE paper_versions SET collection_id=? WHERE version_id=?",
                              (collection_id, version_id))
        if cursor.rowcount != 1:
            raise ValueError("paper version not found")
        conn.commit()
    finally:
        conn.close()


def search_papers(database: Path, query: str, principal: Principal,
                  limit: int = 5) -> list[dict[str, Any]]:
    """Filter by collection owner inside SQL before ranked results are returned."""
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit must be a positive integer")
    current: list[dict[str, Any]] = []
    seen_current_chunks: set[str] = set()
    source_status: dict[tuple[str, str], bool] = {}
    fetch_limit = max(limit, limit * 4)
    while True:
        rows = bm25_search(database, query, limit=fetch_limit, source_type="original_pdf",
                           readonly=True, principal_id=principal.user_id,
                           principal_tenant_id=principal.tenant_id)
        for row in rows:
            path = row.get("path")
            digest = row.get("sha256")
            key = (str(path), str(digest))
            if key not in source_status:
                source_status[key] = (isinstance(path, str) and isinstance(digest, str)
                                      and _source_matches_sha(Path(path), digest))
            if source_status[key]:
                chunk_id = row["chunk_id"]
                if chunk_id in seen_current_chunks:
                    continue
                seen_current_chunks.add(chunk_id)
                current.append(row)
                if len(current) >= limit:
                    break
        if len(current) >= limit or len(rows) < fetch_limit:
            break
        fetch_limit *= 2
    from .trace import emit
    emit("access.checked", operation="search_papers", allowed=True,
         principal_hash=hashlib.sha256(principal.user_id.encode()).hexdigest())
    return current


def grant_collection_access(database: Path, collection_id: str, tenant_id: str,
                            user_id: str, access_level: str = "reader", *, granted_by: str) -> None:
    if access_level not in {"editor", "reader"}:
        raise ValueError("access_level must be editor or reader")
    if any(not isinstance(value, str) or not value.strip()
           for value in (collection_id, tenant_id, user_id, granted_by)):
        raise ValueError("collection_id, tenant_id, user_id, and granted_by must be non-empty")
    conn = open_database(database)
    try:
        collection = conn.execute("SELECT tenant_id FROM collections WHERE collection_id=?",
                                  (collection_id,)).fetchone()
        if not collection or collection["tenant_id"] != tenant_id:
            raise ValueError("collection not found in tenant")
        grantor = conn.execute(
            "SELECT 1 FROM collection_memberships WHERE collection_id=? AND tenant_id=? "
            "AND user_id=? AND access_level='owner'",
            (collection_id, tenant_id, granted_by),
        ).fetchone()
        if not grantor:
            raise PermissionError("collection owner required to change membership")
        conn.execute("INSERT INTO collection_memberships(collection_id,tenant_id,user_id,access_level) "
                     "VALUES(?,?,?,?) ON CONFLICT(collection_id,user_id) DO UPDATE SET "
                     "tenant_id=excluded.tenant_id,access_level=excluded.access_level",
                     (collection_id, tenant_id, user_id, access_level))
        conn.commit()
    finally:
        conn.close()


def authorized_version_ids(database: Path, principal_id: str,
                           tenant_id: str | None = None) -> set[str]:
    conn = open_database(database, readonly=True)
    try:
        conn.execute("PRAGMA query_only=ON")
        return {row[0] for row in conn.execute(
            "SELECT v.version_id FROM paper_versions v JOIN collections col "
            "ON col.collection_id=v.collection_id WHERE " + collection_read_predicate("col"),
            collection_read_params(principal_id, tenant_id))}
    finally:
        conn.close()


def _authorized_document(database: Path, sha256: str, principal: Principal
                         ) -> tuple[dict[str, Any], Path] | None:
    conn = open_database(database, readonly=True)
    try:
        conn.execute("PRAGMA query_only=ON")
        row = conn.execute(
            "SELECT v.version_id,v.sha256,v.parse_status,v.page_count,p.title_candidate "
            "FROM paper_versions v JOIN papers p ON p.paper_id=v.paper_id "
            "JOIN collections col ON col.collection_id=v.collection_id "
            "WHERE v.sha256=? AND v.source_type='original_pdf' AND " + collection_read_predicate("col"),
            (sha256, *collection_read_params(principal.user_id, principal.tenant_id)),
        ).fetchone()
        if not row:
            return None
        location = conn.execute(
            "SELECT absolute_path FROM source_locations WHERE version_id=? LIMIT 1",
            (row["version_id"],),
        ).fetchone()
        if not location:
            return None
        return dict(row), Path(location["absolute_path"])
    finally:
        conn.close()


def _source_matches_sha(path: Path, sha256: str) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == sha256


def read_evidence(database: Path, sha256: str, page_number: int,
                  principal: Principal) -> dict[str, Any]:
    if (not isinstance(sha256, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", sha256)
            or not isinstance(page_number, int) or isinstance(page_number, bool) or page_number < 1):
        raise ValueError("invalid SHA-256 or page")
    match = _authorized_document(database, sha256.lower(), principal)
    if not match:
        from .trace import emit
        emit("access.checked", operation="read_evidence", allowed=False,
             principal_hash=hashlib.sha256(principal.user_id.encode()).hexdigest())
        raise ValueError("original paper not found")
    from .trace import emit
    emit("access.checked", operation="read_evidence", allowed=True,
         principal_hash=hashlib.sha256(principal.user_id.encode()).hexdigest())
    metadata, path = match
    try:
        pdf_bytes = path.read_bytes()
    except OSError:
        raise ValueError("source file changed or is unavailable") from None
    if hashlib.sha256(pdf_bytes).hexdigest() != sha256.lower():
        raise ValueError("source file changed or is unavailable")
    import pymupdf
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        if page_number > doc.page_count:
            raise ValueError("page is outside source document")
        text = doc[page_number - 1].get_text("text")
    return {"sha256": sha256.lower(), "page": page_number, "title": metadata["title_candidate"],
            "text": text, "text_origin": "native_pdf_page"}


def document_metadata(database: Path, sha256: str, principal: Principal) -> dict[str, Any]:
    match = _authorized_document(database, sha256, principal)
    if not match:
        raise ValueError("original paper not found")
    metadata, path = match
    if not _source_matches_sha(path, sha256.lower()):
        raise ValueError("source file changed or is unavailable")
    return {"sha256": metadata["sha256"], "title": metadata["title_candidate"],
            "page_count": metadata["page_count"], "parse_status": metadata["parse_status"]}
