import json
import sqlite3

import fitz
import pytest
import yaml

import papertrail.s1_index as s1_index
import papertrail.workspace as workspace
from papertrail.access import Principal, read_evidence
from papertrail.audit import _hash
from papertrail.s1_index import (
    _migrate_content_schema,
    index_selection,
    open_database,
    search_content_shadow,
    search_or,
)


def _pdf(path, page_texts):
    doc = fitz.open()
    for text in page_texts:
        page = doc.new_page()
        page.insert_text((40, 60), text, fontsize=12)
        page.insert_text((40, 90), "Synthetic page has enough words to pass the parser text threshold.", fontsize=10)
    doc.set_metadata({"title": "Synthetic Incremental Index"})
    doc.save(path)
    doc.close()


def _section_pdf(path, heading):
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((40, 60), heading, fontsize=14)
    page.insert_text((40, 90), "Section content remains synthetic and has enough words for indexing.", fontsize=10)
    page = doc.new_page()
    page.insert_text((40, 60), "Later page body remains identical and carries enough words for indexing.", fontsize=10)
    doc.set_metadata({"title": "Synthetic Section State"})
    doc.save(path)
    doc.close()


def _positioned_pdf(path, x_position):
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((x_position, 60), "Layout fingerprint keeps this exact text stable", fontsize=12)
    page.insert_text((40, 90), "Synthetic page has enough words to pass the parser text threshold.", fontsize=10)
    doc.set_metadata({"title": "Synthetic Layout Fingerprint"})
    doc.save(path)
    doc.close()


def _index(db, root, source, pdfs, reconcile=False, collection_ids=None):
    sources = root / "sources.yaml"
    sources.write_text(yaml.safe_dump({"roots": [{"id": "fixture", "path": str(source)}]}), encoding="utf-8")
    rows = [{"root_id": "fixture", "file_name": path.name, "relative_path": path.name,
             "sha256": _hash(path), "kind": "pdf", "source_type": "original_pdf",
             **({"collection_id": collection_ids[path.name]} if collection_ids and path.name in collection_ids else {})}
            for path in pdfs]
    selection = root / "selection.jsonl"
    selection.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return index_selection(db, sources, selection, reconcile=reconcile)


def test_page_content_reuses_unchanged_page_and_shadow_matches_legacy_candidates(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    original = source / "paper.pdf"
    preserved = source / "preserved-copy.pdf"
    _pdf(original, ["shared unchanged page marker alpha beta gamma", "old page marker delta epsilon zeta"])
    preserved.write_bytes(original.read_bytes())
    db = tmp_path / "index.sqlite"
    _index(db, tmp_path, source, [original, preserved])

    conn = open_database(db)
    try:
        old_version = conn.execute("SELECT version_id,sha256 FROM paper_versions").fetchone()
        old_page1 = conn.execute("SELECT content_id FROM chunks WHERE version_id=? AND page_number=1 LIMIT 1",
                                 (old_version["version_id"],)).fetchone()[0]
        old_content_count = conn.execute("SELECT count(*) FROM chunk_contents").fetchone()[0]
        old_pages = {row["physical_page"]: (row["normalized_text_sha256"], row["layout_sha256"])
                     for row in conn.execute(
            "SELECT physical_page,normalized_text_sha256,layout_sha256 FROM version_pages WHERE version_id=?",
            (old_version["version_id"],))}
    finally:
        conn.close()

    _pdf(original, ["shared unchanged page marker alpha beta gamma", "new page marker eta theta iota"])
    split_inputs = []
    layout_calls = []
    original_split = s1_index._split_long
    original_layout = s1_index._extract_layout_page

    def counted_split(text, limit=s1_index.MAX_CHUNK_CHARS):
        split_inputs.append(text)
        return original_split(text, limit)

    def counted_layout(page, page_no, current_section, origin, textpage, page_dict=None):
        layout_calls.append(page_no)
        return original_layout(page, page_no, current_section, origin, textpage, page_dict)

    monkeypatch.setattr(s1_index, "_split_long", counted_split)
    monkeypatch.setattr(s1_index, "_extract_layout_page", counted_layout)
    result = _index(db, tmp_path, source, [original, preserved], reconcile=True)
    assert result["reused_pages"] == 1
    assert result["reparsed_pages"] == 1
    assert result["extracted_pages"] == 2  # parse changed revision; unchanged duplicate source is content-addressed
    assert result["elapsed_ms"] > 0
    assert result["layout_reused_pages"] == 1
    assert result["layout_parsed_pages"] == 1
    assert layout_calls == [2]
    assert any("new page marker eta theta iota" in text for text in split_inputs)
    assert not any("shared unchanged page marker alpha beta gamma" in text for text in split_inputs)
    conn = open_database(db)
    try:
        new_version = conn.execute("SELECT version_id FROM paper_versions WHERE sha256=?", (_hash(original),)).fetchone()[0]
        page_rows = {row["physical_page"]: (row["normalized_text_sha256"], row["layout_sha256"])
                     for row in conn.execute(
            "SELECT physical_page,normalized_text_sha256,layout_sha256 FROM version_pages WHERE version_id=?",
            (new_version,))}
        new_page1 = conn.execute("SELECT content_id FROM chunks WHERE version_id=? AND page_number=1 LIMIT 1",
                                 (new_version,)).fetchone()[0]
        page2_content = conn.execute("SELECT content_id FROM chunks WHERE version_id=? AND page_number=2 LIMIT 1",
                                     (new_version,)).fetchone()[0]
        assert old_version["version_id"] != new_version
        assert page_rows[1] == old_pages[1]
        assert page_rows[2][0] != old_pages[2][0]
        assert new_page1 == old_page1
        assert page2_content != old_page1
        assert conn.execute("SELECT count(*) FROM chunk_contents").fetchone()[0] == old_content_count + 1
        assert conn.execute("SELECT count(*) FROM content_fts").fetchone()[0] == old_content_count + 1
        mapped = conn.execute("SELECT count(*) FROM version_chunk_map WHERE version_id=?", (new_version,)).fetchone()[0]
        assert mapped == conn.execute("SELECT count(*) FROM chunks WHERE version_id=?", (new_version,)).fetchone()[0]
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
        assert conn.execute("SELECT count(*) FROM version_page_blocks WHERE version_id=?", (new_version,)).fetchone()[0] > 0
    finally:
        conn.close()

    legacy = search_or(db, "shared unchanged page marker", limit=10)
    shadow = search_content_shadow(db, "shared unchanged page marker", limit=10)
    assert {(r["version_id"], r["pdf_page"], r["text"]) for r in legacy} == {
        (r["version_id"], r["pdf_page"], r["text"]) for r in shadow}


def test_deleted_page_mapping_disappears_and_old_citation_expires(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    paper = source / "paper.pdf"
    _pdf(paper, ["kept page marker alpha beta gamma", "deleted page marker omega sigma lambda"])
    db = tmp_path / "index.sqlite"
    _index(db, tmp_path, source, [paper])
    old_sha = _hash(paper)
    _pdf(paper, ["kept page marker alpha beta gamma"])
    _index(db, tmp_path, source, [paper], reconcile=True)

    conn = open_database(db)
    try:
        assert conn.execute("SELECT count(*) FROM version_pages WHERE physical_page=2").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM version_chunk_map WHERE physical_page=2").fetchone()[0] == 0
    finally:
        conn.close()
    assert search_content_shadow(db, "deleted omega sigma lambda", limit=10) == []
    assert search_or(db, "deleted omega sigma lambda", limit=10) == []
    try:
        read_evidence(db, old_sha, 2, Principal(user_id="local-dev"))
    except ValueError as exc:
        assert str(exc) == "original paper not found"
    else:
        raise AssertionError("citation for detached version stayed valid")


def test_existing_v2_database_auto_backfills_shadow_schema(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    paper = source / "paper.pdf"
    _pdf(paper, ["legacy migration synthetic page marker alpha beta gamma"])
    db = tmp_path / "index.sqlite"
    _index(db, tmp_path, source, [paper])

    conn = sqlite3.connect(db)
    conn.execute("DROP TABLE version_chunk_map")
    conn.execute("DROP TABLE version_page_blocks")
    conn.execute("DROP TABLE version_pages")
    conn.execute("DROP TABLE chunk_contents")
    conn.execute("DROP TABLE content_fts")
    conn.execute("UPDATE chunks SET content_id=NULL")
    conn.execute("PRAGMA user_version=2")
    conn.commit()
    conn.close()

    conn = open_database(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
        assert conn.execute("SELECT count(*) FROM chunk_contents").fetchone()[0] > 0
        assert conn.execute("SELECT count(*) FROM version_chunk_map").fetchone()[0] == conn.execute(
            "SELECT count(*) FROM chunks").fetchone()[0]
        assert conn.execute("SELECT DISTINCT fingerprint_kind FROM version_pages").fetchone()[0] == "legacy_reconstructed"
    finally:
        conn.close()
    assert search_content_shadow(db, "legacy migration synthetic", limit=5)


def test_v4_database_adds_layout_cache_count_without_rebuilding_content_fts(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    paper = source / "paper.pdf"
    _pdf(paper, ["v4 migration synthetic layout marker alpha beta gamma"])
    db = tmp_path / "index.sqlite"
    _index(db, tmp_path, source, [paper])
    conn = sqlite3.connect(db)
    before_fts = conn.execute("SELECT count(*) FROM content_fts").fetchone()[0]
    conn.execute("DROP TABLE version_page_blocks")
    conn.execute("ALTER TABLE version_pages DROP COLUMN raw_block_count")
    conn.execute("ALTER TABLE version_pages DROP COLUMN layout_sha256")
    conn.execute("PRAGMA user_version=4")
    conn.commit()
    conn.close()

    conn = open_database(db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
        assert conn.execute("SELECT count(*) FROM content_fts").fetchone()[0] == before_fts
        assert conn.execute("SELECT raw_block_count FROM version_pages").fetchone()[0] is None
        assert conn.execute("SELECT layout_sha256 FROM version_pages").fetchone()[0] is None
    finally:
        conn.close()


def test_shadow_acl_filters_version_mappings_before_limit(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    private = source / "private.pdf"
    allowed = source / "allowed.pdf"
    _pdf(private, ["aclprobe aclprobe aclprobe aclprobe aclprobe private tenant content"])
    _pdf(allowed, ["aclprobe authorized tenant content"])
    db = tmp_path / "index.sqlite"
    conn = open_database(db)
    conn.executemany("INSERT INTO collections(collection_id,owner_id) VALUES(?,?)",
                     [("tenant-a", "user-a"), ("tenant-b", "user-b")])
    conn.commit()
    conn.close()
    _index(db, tmp_path, source, [private, allowed],
           collection_ids={"private.pdf": "tenant-b", "allowed.pdf": "tenant-a"})

    user_a = search_content_shadow(db, "aclprobe tenant content", limit=1, principal_id="user-a")
    user_b = search_content_shadow(db, "aclprobe tenant content", limit=1, principal_id="user-b")
    assert len(user_a) == 1 and user_a[0]["path"].endswith("allowed.pdf")
    assert len(user_b) == 1 and user_b[0]["path"].endswith("private.pdf")


def test_changed_heading_invalidates_cached_downstream_section_state(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    paper = source / "sections.pdf"
    _section_pdf(paper, "1 Introduction")
    db = tmp_path / "index.sqlite"
    _index(db, tmp_path, source, [paper])
    _section_pdf(paper, "2 Methods")
    layout_calls = []
    original_layout = s1_index._extract_layout_page

    def counted_layout(page, page_no, current_section, origin, textpage, page_dict=None):
        layout_calls.append(page_no)
        return original_layout(page, page_no, current_section, origin, textpage, page_dict)

    monkeypatch.setattr(s1_index, "_extract_layout_page", counted_layout)
    result = _index(db, tmp_path, source, [paper], reconcile=True)
    assert result["layout_parsed_pages"] == 2
    assert result["layout_reused_pages"] == 0
    assert layout_calls == [1, 2]
    conn = open_database(db)
    try:
        current = conn.execute("SELECT version_id FROM paper_versions WHERE sha256=?", (_hash(paper),)).fetchone()[0]
        page2 = conn.execute("SELECT DISTINCT section_title FROM chunks WHERE version_id=? AND page_number=2",
                             (current,)).fetchone()[0]
    finally:
        conn.close()
    assert page2 == "2 Methods"


def test_layout_change_with_identical_text_invalidates_page_cache(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    paper = source / "layout.pdf"
    _positioned_pdf(paper, 40)
    db = tmp_path / "index.sqlite"
    _index(db, tmp_path, source, [paper])
    conn = open_database(db)
    try:
        old = conn.execute("SELECT version_id FROM paper_versions").fetchone()[0]
        old_page = conn.execute("SELECT normalized_text_sha256,source_text_sha256,layout_sha256 "
                                "FROM version_pages WHERE version_id=? AND physical_page=1", (old,)).fetchone()
    finally:
        conn.close()

    _positioned_pdf(paper, 240)
    layout_calls = []
    split_inputs = []
    original_layout = s1_index._extract_layout_page
    original_split = s1_index._split_long

    def counted_layout(page, page_no, current_section, origin, textpage, page_dict=None):
        layout_calls.append(page_no)
        return original_layout(page, page_no, current_section, origin, textpage, page_dict)

    def counted_split(text, limit=s1_index.MAX_CHUNK_CHARS):
        split_inputs.append(text)
        return original_split(text, limit)

    monkeypatch.setattr(s1_index, "_extract_layout_page", counted_layout)
    monkeypatch.setattr(s1_index, "_split_long", counted_split)
    result = _index(db, tmp_path, source, [paper], reconcile=True)
    assert layout_calls == [1]
    assert result["reparsed_pages"] == 1
    assert split_inputs

    conn = open_database(db)
    try:
        current = conn.execute("SELECT version_id FROM paper_versions WHERE sha256=?", (_hash(paper),)).fetchone()[0]
        new_page = conn.execute("SELECT normalized_text_sha256,source_text_sha256,layout_sha256 "
                                "FROM version_pages WHERE version_id=? AND physical_page=1", (current,)).fetchone()
    finally:
        conn.close()
    assert new_page["normalized_text_sha256"] == old_page["normalized_text_sha256"]
    assert new_page["source_text_sha256"] == old_page["source_text_sha256"]
    assert new_page["layout_sha256"] != old_page["layout_sha256"]


def test_content_schema_migration_rolls_back_all_ddl_on_failure(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    paper = source / "paper.pdf"
    _pdf(paper, ["legacy rollback synthetic marker alpha beta gamma"])
    db = tmp_path / "legacy.sqlite"
    _index(db, tmp_path, source, [paper])
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.execute("DROP TABLE version_chunk_map")
    conn.execute("DROP TABLE version_page_blocks")
    conn.execute("DROP TABLE version_pages")
    conn.execute("DROP TABLE chunk_contents")
    conn.execute("DROP TABLE content_fts")
    conn.execute("UPDATE chunks SET content_id=NULL")
    conn.execute("PRAGMA user_version=2")
    conn.commit()
    # Force failure after the migration has created its ordinary tables.
    conn.set_authorizer(lambda action, arg1, _arg2, _db, _source:
                        sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_CREATE_VTABLE else sqlite3.SQLITE_OK)
    try:
        try:
            _migrate_content_schema(conn)
        except sqlite3.DatabaseError:
            pass
        else:
            raise AssertionError("injected virtual-table failure did not fire")
    finally:
        conn.set_authorizer(None)
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "chunk_contents" not in names
    assert "version_pages" not in names
    assert "version_chunk_map" not in names
    assert "version_page_blocks" not in names
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM chunks_fts").fetchone()[0] > 0
    conn.close()
    assert search_or(db, "legacy rollback synthetic", limit=5)


def test_page_reuse_write_failure_rolls_back_mappings_and_content(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    papers = [source / "one.pdf", source / "two.pdf"]
    _pdf(papers[0], ["oldalpha original stable page words", "oldbeta original second page words"])
    _pdf(papers[1], ["oldgamma original stable page words", "olddelta original second page words"])
    db = tmp_path / "index.sqlite"
    _index(db, tmp_path, source, papers)

    tracked_tables = ("papers", "paper_versions", "source_locations", "sections", "chunks", "chunks_fts",
                      "version_dois", "version_pages", "version_page_blocks", "version_chunk_map",
                      "chunk_contents", "content_fts", "app_metadata")

    def snapshot():
        conn = open_database(db)
        try:
            snapshot_rows = {}
            for table in tracked_tables:
                column_count = len(conn.execute(f"PRAGMA table_info({table})").fetchall())
                order = ",".join(str(index) for index in range(1, column_count + 1))
                snapshot_rows[table] = [tuple(row) for row in conn.execute(
                    f"SELECT * FROM {table} ORDER BY {order}")]
            return snapshot_rows
        finally:
            conn.close()

    before = snapshot()
    _pdf(papers[0], ["newalpha replacement stable page words", "newbeta replacement second page words"])
    _pdf(papers[1], ["newgamma replacement stable page words", "newdelta replacement second page words"])
    original_insert = s1_index._insert_document
    calls = 0

    def fail_second_insert(conn, item, parsed):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("synthetic page-map write failure")
        return original_insert(conn, item, parsed)

    monkeypatch.setattr(s1_index, "_insert_document", fail_second_insert)
    with pytest.raises(RuntimeError, match="synthetic page-map write failure"):
        _index(db, tmp_path, source, papers, reconcile=True)

    after = snapshot()
    assert after == before
    assert search_or(db, "oldalpha", limit=5)
    assert search_content_shadow(db, "oldalpha", limit=5)


def test_incremental_single_document_write_failure_preserves_revision_and_old_index(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    paper = source / "paper.pdf"
    _pdf(paper, ["published old marker with enough synthetic evidence alpha beta gamma"])
    db = tmp_path / "index.sqlite"
    _index(db, tmp_path, source, [paper])
    tracked_tables = ("papers", "paper_versions", "source_locations", "sections", "chunks", "chunks_fts",
                      "version_dois", "version_pages", "version_page_blocks", "version_chunk_map",
                      "chunk_contents", "content_fts", "app_metadata")

    def snapshot():
        conn = open_database(db)
        try:
            rows = {}
            for table in tracked_tables:
                count = len(conn.execute(f"PRAGMA table_info({table})").fetchall())
                order = ",".join(str(index) for index in range(1, count + 1))
                rows[table] = [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY {order}")]
            return rows
        finally:
            conn.close()

    before = snapshot()
    old_sha = _hash(paper)
    _pdf(paper, ["replacement new marker with enough synthetic evidence delta epsilon zeta"])
    new_sha = _hash(paper)
    original_insert = s1_index._insert_document

    def fail_after_partial_insert(conn, item, parsed):
        original_insert(conn, item, parsed)
        raise RuntimeError("synthetic post-insert interruption")

    monkeypatch.setattr(s1_index, "_insert_document", fail_after_partial_insert)
    result = _index(db, tmp_path, source, [paper], reconcile=False)
    assert result["added"] == 0
    assert any("synthetic post-insert interruption" in issue["issue"] for issue in result["issues"])
    assert snapshot() == before
    assert search_or(db, "published old marker", limit=5)
    assert search_or(db, "newdelta epsilon zeta", limit=5) == []
    assert search_content_shadow(db, "published old marker", limit=5)
    assert search_content_shadow(db, "newdelta epsilon zeta", limit=5) == []
    assert s1_index.inspect_document(db, old_sha)
    assert not s1_index.inspect_document(db, new_sha)


def test_upload_delete_failure_rolls_back_version_fts_and_vector_revision(tmp_path, monkeypatch):
    from papertrail.retrieval import build_vector_index, vector_search
    from papertrail.workspace import register_upload, remove_upload

    source = tmp_path / "uploads"
    source.mkdir()
    uploaded = source / "synthetic-upload.pdf"
    retained = source / "retained.pdf"
    _pdf(uploaded, ["deleteprobe unique synthetic upload evidence alpha beta gamma"])
    _pdf(retained, ["retained document keeps vector vocabulary evidence alpha beta gamma",
                    "retained second page preserves vector vocabulary alpha beta gamma",
                    "retained third page keeps stable vector vocabulary alpha beta gamma",
                    "retained fourth page supplies additional vocabulary alpha beta gamma"])
    db = tmp_path / "index.sqlite"
    _index(db, tmp_path, source, [uploaded, retained])
    uploaded_sha = _hash(uploaded)
    retained_sha = _hash(retained)
    version = s1_index.inspect_document(db, uploaded_sha)
    assert version
    register_upload(db, "synthetic-upload", uploaded_sha, uploaded.name, uploaded,
                    version_id=version["version_id"])
    artifact = tmp_path / "vectors.joblib"
    build_vector_index(db, artifact)
    assert any(hit["sha256"] == uploaded_sha for hit in vector_search(
        db, "deleteprobe unique synthetic upload evidence", artifact=artifact))

    conn = open_database(db)
    try:
        previous_revision = int(conn.execute(
            "SELECT value FROM app_metadata WHERE key='index_revision'").fetchone()[0])
    finally:
        conn.close()

    collect_contents = workspace._collect_unreferenced_chunk_contents

    def fail_content_gc(_conn):
        raise RuntimeError("synthetic delete interruption")

    monkeypatch.setattr(workspace, "_collect_unreferenced_chunk_contents", fail_content_gc)
    with pytest.raises(RuntimeError, match="synthetic delete interruption"):
        remove_upload(db, "synthetic-upload", source)
    assert uploaded.is_file()
    assert search_or(db, "deleteprobe", limit=5)
    assert any(hit["sha256"] == uploaded_sha for hit in search_content_shadow(db, "deleteprobe", limit=5))
    assert any(hit["sha256"] == uploaded_sha for hit in vector_search(db, "deleteprobe", artifact=artifact))
    conn = open_database(db)
    try:
        assert int(conn.execute("SELECT value FROM app_metadata WHERE key='index_revision'").fetchone()[0]) == previous_revision
    finally:
        conn.close()

    monkeypatch.setattr(workspace, "_collect_unreferenced_chunk_contents", collect_contents)
    assert remove_upload(db, "synthetic-upload", source)
    assert not uploaded.exists()
    assert search_or(db, "deleteprobe", limit=5) == []
    assert search_content_shadow(db, "deleteprobe", limit=5) == []
    assert all(hit["sha256"] != uploaded_sha for hit in vector_search(db, "deleteprobe", artifact=artifact))
    conn = open_database(db)
    try:
        assert conn.execute("SELECT count(*) FROM paper_versions WHERE sha256=?", (uploaded_sha,)).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM chunks WHERE version_id=?", (version["version_id"],)).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM chunks_fts WHERE body MATCH 'deleteprobe'").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM version_pages WHERE version_id=?", (version["version_id"],)).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM version_chunk_map WHERE version_id=?", (version["version_id"],)).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM chunk_contents WHERE body LIKE '%deleteprobe%'").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM content_fts WHERE body MATCH 'deleteprobe'").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM paper_versions WHERE sha256=?", (retained_sha,)).fetchone()[0] == 1
    finally:
        conn.close()
