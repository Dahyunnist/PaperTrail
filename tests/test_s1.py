import json
import sqlite3
import shutil
from pathlib import Path

import fitz
import yaml
import pytest

from papertrail.audit import _hash
from papertrail.s1_index import (_reading_order_blocks, _title_from_pdf, database_summary,
                                index_selection, inspect_document, parse_pdf, search, PARSER_VERSION)
from papertrail.retrieval import build_vector_index, hybrid_search, retrieve, vector_search
from papertrail.qa import _attach_parent_context


def _pdf(path: Path, second_page: str = "latepagekeyword appears on the second physical page.") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((40, 50), "Synthetic Benchmark Paper", fontsize=18)
    page.insert_text((40, 84), "1 Introduction", fontsize=14)
    page.insert_text((40, 110), "DOI: 10.4242/test.1234", fontsize=10)
    page.insert_text((40, 135), "CTGAN evaluates mixed continuous and discrete columns with enough words for reliable text-page classification.", fontsize=10)
    page.insert_text((40, 170), "Dataset       Metric       Score", fontsize=10)
    page.insert_text((40, 188), "Adult          AUC           0.91", fontsize=10)
    next_page = doc.new_page()
    next_page.insert_text((40, 50), second_page + " The held-out page records a separate observation for physical page verification.", fontsize=10)
    doc.set_metadata({"title": "Synthetic Benchmark Paper"})
    doc.save(path)
    doc.close()


def test_s1_indexes_text_pages_notes_versions_and_exact_duplicates(tmp_path):
    root_a = tmp_path / "root-a"
    root_b = tmp_path / "root-b"
    original = root_a / "paper.pdf"
    duplicate = root_b / "paper-copy.pdf"
    version = root_b / "paper-revision.pdf"
    note = root_a / "paper-note.md"
    _pdf(original)
    root_b.mkdir(parents=True)
    shutil.copyfile(original, duplicate)
    _pdf(version, "revisedversionmarker appears on the second physical page.")
    note.write_text(
        "# Synthetic Benchmark Paper\n\n## Personal reading note\n\nMy note says CTGAN is a reading clue, not original paper evidence.\n",
        encoding="utf-8",
    )
    sources = tmp_path / "sources.yaml"
    sources.write_text(yaml.safe_dump({"roots": [
        {"id": "a", "path": str(root_a), "kinds": ["pdf", "md"]},
        {"id": "b", "path": str(root_b), "kinds": ["pdf"]},
    ]}, allow_unicode=True), encoding="utf-8")
    selected = [
        {"root_id": "a", "file_name": original.name, "sha256": _hash(original), "kind": "pdf", "source_type": "original_pdf"},
        {"root_id": "b", "file_name": duplicate.name, "sha256": _hash(duplicate), "kind": "pdf", "source_type": "original_pdf"},
        {"root_id": "b", "file_name": version.name, "sha256": _hash(version), "kind": "pdf", "source_type": "original_pdf"},
        {"root_id": "a", "file_name": note.name, "sha256": _hash(note), "kind": "md", "source_type": "reading_note"},
    ]
    manifest = tmp_path / "selection.jsonl"
    manifest.write_text("".join(json.dumps(row) + "\n" for row in selected), encoding="utf-8")
    db = tmp_path / "local" / "papertrail.sqlite3"

    first = index_selection(db, sources, manifest)
    assert first["added"] == 3
    assert first["duplicates"] == 1
    assert first["issues"] == []
    summary = database_summary(db)
    assert summary == {"documents": 3, "chunks": 15, "reading_notes": 1, "source_locations": 4}

    # A query may find useful note text, but callers can request original-paper sources only.
    notes = search(db, "reading clue", limit=5, source_type="reading_note")
    originals = search(db, "CTGAN", limit=5, source_type="original_pdf")
    assert notes and all(hit["source_type"] == "reading_note" and hit["pdf_page"] is None for hit in notes)
    assert originals and all(hit["source_type"] == "original_pdf" for hit in originals)

    page_hits = search(db, "latepagekeyword", limit=5, source_type="original_pdf")
    assert page_hits and page_hits[0]["pdf_page"] == 2
    doi_hits = search(db, "10.4242/test.1234", limit=5, source_type="original_pdf")
    assert doi_hits and doi_hits[0]["pdf_page"] == 1
    assert "AUC" in search(db, "AUC", limit=5)[0]["text"]
    inflection_hits = search(db, "appear physical page", limit=12, source_type="original_pdf")
    assert any(hit["pdf_page"] == 2 and "appears" in hit["text"] for hit in inflection_hits)
    artifact = tmp_path / "local" / "vectors.joblib"
    built = build_vector_index(db, artifact)
    assert built["chunks"] == 15
    vector_hits = vector_search(db, "latepagekeyword", limit=3, source_type="original_pdf", artifact=artifact)
    hybrid_hits = hybrid_search(db, "latepagekeyword", limit=3, source_type="original_pdf", artifact=artifact)
    assert vector_hits and all(hit["source_type"] == "original_pdf" for hit in vector_hits)
    assert hybrid_hits and hybrid_hits[0]["rank_score"] > 0
    incremental_note = root_a / "new-note.md"
    incremental_note.write_text("# Incremental note\n\nA newly indexed local semantic retrieval marker.\n", encoding="utf-8")
    selected.append({"root_id": "a", "file_name": incremental_note.name,
                     "sha256": _hash(incremental_note), "kind": "md", "source_type": "reading_note"})
    manifest.write_text("".join(json.dumps(row) + "\n" for row in selected), encoding="utf-8")
    assert index_selection(db, sources, manifest)["added"] == 1
    refreshed_hits = vector_search(db, "newly indexed local semantic retrieval marker", limit=3,
                                   source_type="reading_note", artifact=artifact)
    assert refreshed_hits and "newly indexed" in refreshed_hits[0]["text"]

    inspection = inspect_document(db, _hash(original)[:16])
    assert inspection is not None
    assert inspection["page_count"] == 2
    assert len(inspection["locations"]) == 2
    assert inspection["identity_status"] == "provisional"
    assert inspection["parse_status"] == "text"


def test_selection_rejects_relative_path_escape_before_database_creation(tmp_path):
    root = tmp_path / "approved"
    root.mkdir()
    outside = tmp_path / "outside.pdf"
    _pdf(outside)
    sources = tmp_path / "sources.yaml"
    sources.write_text(yaml.safe_dump({"roots": [{"id": "approved", "path": str(root)}]}),
                       encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    selection.write_text(json.dumps({
        "root_id": "approved", "file_name": outside.name, "relative_path": "../outside.pdf",
        "sha256": _hash(outside), "kind": "pdf", "source_type": "original_pdf",
    }) + "\n", encoding="utf-8")
    database = tmp_path / "index.sqlite3"

    with pytest.raises(ValueError, match="路径越出授权源目录"):
        index_selection(database, sources, selection)

    assert not database.exists()


def test_expanded_bm25_supplements_partial_and_query_hits(tmp_path):
    root = tmp_path / "corpus"
    root.mkdir()
    target = root / "target.pdf"
    decoy = root / "decoy.pdf"
    _pdf(target)
    _pdf(decoy, "CTGAN and latepagekeyword occur together in this decoy evidence sentence.")
    sources = tmp_path / "sources.yaml"
    sources.write_text(yaml.safe_dump({"roots": [{"id": "papers", "path": str(root)}]}),
                       encoding="utf-8")
    manifest = tmp_path / "selection.jsonl"
    manifest.write_text("".join(json.dumps({
        "root_id": "papers", "file_name": path.name, "sha256": _hash(path),
        "kind": "pdf", "source_type": "original_pdf",
    }) + "\n" for path in (target, decoy)), encoding="utf-8")
    db = tmp_path / "expanded.sqlite3"
    index_selection(db, sources, manifest)

    strict = retrieve(db, "CTGAN latepagekeyword", 20, "original_pdf", "bm25")
    expanded = retrieve(db, "CTGAN latepagekeyword", 20, "original_pdf", "bm25_expanded")
    target_pages = {(row["sha256"], row["pdf_page"]) for row in expanded}

    assert not any(row["sha256"] == _hash(target) and row["pdf_page"] == 2 for row in strict)
    assert (_hash(target), 2) in target_pages


def test_pdf_title_ignores_publisher_banner():
    path = Path("fallback-paper.pdf")
    title = _title_from_pdf(path, {"title": "Published as a conference paper at ICLR 2026"},
                            "Published as a conference paper at ICLR 2026\n\nA Useful Scientific Paper Title\n")
    assert title == "A Useful Scientific Paper Title"


def test_reconcile_updates_changed_paths_and_removes_deleted_sources(tmp_path):
    from papertrail.s1_index import open_database
    from papertrail.workspace import library_documents

    root = tmp_path / "papers"
    root.mkdir()
    source = root / "paper.pdf"
    _pdf(source, "oldversionmarker is on the second page with enough words for indexing.")
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "approved", "path": str(root)}]}), encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    def save_selection():
        selection.write_text(json.dumps({"root_id": "approved", "file_name": source.name,
            "relative_path": source.name, "sha256": _hash(source), "kind": "pdf",
            "source_type": "original_pdf"}) + "\n", encoding="utf-8")
    db = tmp_path / "index.sqlite3"
    save_selection()
    assert index_selection(db, config, selection, reconcile=True)["added"] == 1
    assert index_selection(db, config, selection, reconcile=True)["added"] == 0
    old_hash = _hash(source)
    source.unlink()
    _pdf(source, "newversionmarker is on the second page with enough words for indexing.")
    stale = index_selection(db, config, selection, reconcile=True)
    assert stale["added"] == 0 and stale["issues"][0]["issue"] == "source_missing_or_changed"
    assert not inspect_document(db, old_hash)
    save_selection()
    assert index_selection(db, config, selection, reconcile=True)["added"] == 1
    assert not inspect_document(db, old_hash)
    assert search(db, "oldversionmarker", source_type="original_pdf") == []
    assert search(db, "newversionmarker", source_type="original_pdf")
    replacement_hash = _hash(source)
    replacement_bytes = source.read_bytes()
    source.unlink()
    selection.write_text("", encoding="utf-8")
    assert index_selection(db, config, selection, reconcile=True)["added"] == 0
    assert library_documents(db) == []
    assert not inspect_document(db, replacement_hash)
    assert search(db, "newversionmarker", source_type="original_pdf") == []
    conn = open_database(db, readonly=True)
    try:
        revision = int(conn.execute("SELECT value FROM app_metadata WHERE key='index_revision'").fetchone()[0])
        assert revision == 4
    finally:
        conn.close()

    source.write_bytes(replacement_bytes)
    save_selection()
    assert index_selection(db, config, selection, reconcile=True)["added"] == 1
    assert inspect_document(db, replacement_hash)
    assert search(db, "newversionmarker", source_type="original_pdf")


def test_reconcile_parse_failure_keeps_published_index_then_retry_succeeds(tmp_path, monkeypatch):
    import papertrail.s1_index as indexer
    root = tmp_path / "papers"
    root.mkdir()
    paths = [root / "one.pdf", root / "two.pdf"]
    _pdf(paths[0], "original first anchor appears in this synthetic source document.")
    _pdf(paths[1], "original second anchor appears in this synthetic source document.")
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "approved", "path": str(root)}]}), encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    def write_selection():
        selection.write_text("".join(json.dumps({"root_id": "approved", "file_name": p.name,
            "relative_path": p.name, "sha256": _hash(p), "kind": "pdf", "source_type": "original_pdf"}) + "\n"
            for p in paths), encoding="utf-8")
    db = tmp_path / "index.sqlite3"
    write_selection()
    indexer.index_selection(db, config, selection, reconcile=True)
    before = db.read_bytes()
    old_hashes = [_hash(p) for p in paths]
    for i, p in enumerate(paths):
        p.unlink()
        _pdf(p, f"revised version {i} contains new synthetic anchor for retry validation.")
    write_selection()
    original_parse = indexer.parse_pdf
    calls = 0
    def fail_second(path, source_type, ocr_fallback=False):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected second document parse failure")
        return original_parse(path, source_type, ocr_fallback)
    monkeypatch.setattr(indexer, "parse_pdf", fail_second)
    with pytest.raises(RuntimeError, match="injected second"):
        indexer.index_selection(db, config, selection, reconcile=True)
    assert db.read_bytes() == before
    monkeypatch.setattr(indexer, "parse_pdf", original_parse)
    result = indexer.index_selection(db, config, selection, reconcile=True)
    assert result["added"] == 2 and not result["issues"]
    assert indexer.search(db, "new synthetic anchor retry validation", source_type="original_pdf")
    assert all(not indexer.inspect_document(db, digest) for digest in old_hashes)
    conn = indexer.open_database(db, readonly=True)
    try:
        assert conn.execute("SELECT count(*) FROM paper_versions").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM chunks_fts").fetchone()[0] > 0
    finally:
        conn.close()


def test_reconcile_write_failure_rolls_back_entire_batch_then_retry_succeeds(tmp_path, monkeypatch):
    import papertrail.s1_index as indexer

    root = tmp_path / "papers"
    root.mkdir()
    paths = [root / "one.pdf", root / "two.pdf"]
    _pdf(paths[0], "published first anchor remains available after transaction rollback.")
    _pdf(paths[1], "published second anchor remains available after transaction rollback.")
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "approved", "path": str(root)}]}), encoding="utf-8")
    selection = tmp_path / "selection.jsonl"

    def write_selection():
        selection.write_text("".join(json.dumps({
            "root_id": "approved", "file_name": path.name, "relative_path": path.name,
            "sha256": _hash(path), "kind": "pdf", "source_type": "original_pdf",
        }) + "\n" for path in paths), encoding="utf-8")

    db = tmp_path / "index.sqlite3"
    write_selection()
    indexer.index_selection(db, config, selection, reconcile=True)

    def snapshot():
        conn = sqlite3.connect(db)
        try:
            tables = ("papers", "paper_versions", "source_locations", "sections", "chunks",
                      "chunks_fts", "version_dois", "app_metadata")
            return {table: conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                    for table in tables}
        finally:
            conn.close()

    before = snapshot()
    old_hashes = [_hash(path) for path in paths]
    for index, path in enumerate(paths):
        path.unlink()
        _pdf(path, f"replacement batch {index} has a new anchor after successful retry.")
    write_selection()

    original_insert = indexer._insert_document
    calls = 0

    def fail_second_insert(conn, item, parsed):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected second document write failure")
        return original_insert(conn, item, parsed)

    monkeypatch.setattr(indexer, "_insert_document", fail_second_insert)
    with pytest.raises(RuntimeError, match="injected second document write failure"):
        indexer.index_selection(db, config, selection, reconcile=True)

    assert snapshot() == before
    assert indexer.search(db, "published first anchor", source_type="original_pdf")
    assert indexer.search(db, "published second anchor", source_type="original_pdf")
    assert not indexer.search(db, "replacement batch", source_type="original_pdf")

    monkeypatch.setattr(indexer, "_insert_document", original_insert)
    result = indexer.index_selection(db, config, selection, reconcile=True)
    assert result["added"] == 2 and not result["issues"]
    assert indexer.search(db, "replacement batch", source_type="original_pdf")
    assert all(not indexer.inspect_document(db, digest) for digest in old_hashes)


def test_two_column_blocks_are_ordered_by_column_with_full_width_anchor():
    def block(text, bbox):
        return {"type": 0, "bbox": bbox, "text": text}

    rows = [
        block("Full width heading", (40, 30, 560, 50)),
        block("left paragraph one", (50, 100, 250, 130)),
        block("right paragraph one", (350, 105, 550, 135)),
        block("left paragraph two", (50, 180, 250, 210)),
        block("right paragraph two", (350, 185, 550, 215)),
        block("left paragraph three", (50, 260, 250, 290)),
        block("right paragraph three", (350, 265, 550, 295)),
    ]

    ordered = _reading_order_blocks(rows, 600)

    assert [row["text"] for row in ordered] == [
        "Full width heading", "left paragraph one", "left paragraph two",
        "left paragraph three", "right paragraph one", "right paragraph two",
        "right paragraph three",
    ]


def test_parser_version_change_reindexes_existing_source(tmp_path):
    source = tmp_path / "corpus" / "paper.pdf"
    _pdf(source)
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "papers", "path": str(source.parent)}]}),
                      encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    selection.write_text(json.dumps({"root_id": "papers", "file_name": source.name,
                                     "relative_path": source.name, "sha256": _hash(source),
                                     "kind": "pdf", "source_type": "original_pdf"}) + "\n",
                         encoding="utf-8")
    db = tmp_path / "local" / "paper.sqlite3"
    index_selection(db, config, selection)
    conn = sqlite3.connect(db)
    conn.execute("UPDATE paper_versions SET parser_version='papertrail-s1-3'")
    conn.commit()
    conn.close()

    result = index_selection(db, config, selection)

    conn = sqlite3.connect(db)
    stored_version = conn.execute("SELECT parser_version FROM paper_versions").fetchone()[0]
    conn.close()
    assert result["added"] == 1
    assert stored_version == PARSER_VERSION == "papertrail-s1-4"


def test_ocr_fallback_records_unavailable_engine(tmp_path, monkeypatch):
    path = tmp_path / "short-text.pdf"
    doc = fitz.open()
    doc.new_page().insert_text((40, 50), "scan")
    doc.save(path)
    doc.close()

    def missing_tesseract(self, **kwargs):
        raise RuntimeError("Tesseract is not installed")

    monkeypatch.setattr(fitz.Page, "get_textpage_ocr", missing_tesseract, raising=False)
    parsed = parse_pdf(path, "original_pdf", ocr_fallback=True)
    assert parsed.low_text_pages == [1]
    assert not parsed.ocr_pages
    assert "Tesseract is not installed" in parsed.ocr_errors[0]


def test_parent_context_is_acl_scoped_and_keeps_child_hit(tmp_path):
    root = tmp_path / "parent-corpus"
    root.mkdir()
    source = root / "parent.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((40, 50), "Parent Context Synthetic Paper", fontsize=16)
    body = "evidence " * 350 + "childtarget " + "evidence " * 100
    body += "PARENT_FOLLOWUP_MARKER " + "context " * 220
    page.insert_textbox(fitz.Rect(40, 90, 550, 760), body, fontsize=7)
    doc.save(source)
    doc.close()
    sources = tmp_path / "sources.yaml"
    sources.write_text(yaml.safe_dump({"roots": [{"id": "root", "path": str(root),
                                                   "kinds": ["pdf"]}]}), encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    selection.write_text(json.dumps({"root_id": "root", "file_name": source.name,
                                     "sha256": _hash(source), "kind": "pdf",
                                     "source_type": "original_pdf"}) + "\n", encoding="utf-8")
    database = tmp_path / "parent.sqlite3"
    index_selection(database, sources, selection)
    hits = search(database, "childtarget", limit=3, source_type="original_pdf")
    assert hits
    _attach_parent_context(database, hits, "local-dev")
    assert any("PARENT_FOLLOWUP_MARKER" in row.get("parent_context", "") for row in hits)
    _attach_parent_context(database, hits, "other-tenant")
    assert all("parent_context" not in row for row in hits)
