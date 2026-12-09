import hashlib
import json
import sqlite3

import yaml

from papertrail import qa, s1_index
from papertrail.access import create_collection, grant_collection_access
from papertrail.audit import _hash
from papertrail.retrieval import build_vector_index, vector_search
from papertrail.s1_index import ParsedBlock, ParsedDocument


def _setup(tmp_path, name, body):
    root = tmp_path / name
    root.mkdir()
    source = root / "synthetic.md"
    source.write_text(body, encoding="utf-8")
    config = tmp_path / f"{name}-sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": name, "path": str(root)}]}), encoding="utf-8")
    selection = tmp_path / f"{name}-selection.jsonl"
    selection.write_text(json.dumps({"root_id": name, "file_name": source.name,
        "relative_path": source.name, "sha256": _hash(source), "kind": "markdown",
        "source_type": "reading_note"}) + "\n", encoding="utf-8")
    return source, config, selection


def test_markdown_page_adapter_reuses_unchanged_page_and_updates_changed_page(tmp_path, monkeypatch):
    source, config, selection = _setup(tmp_path, "pages", "synthetic revision one")
    database = tmp_path / "pages.sqlite3"
    texts = ["UNCHANGED_PAGE_MARKER stable synthetic page content.",
             "OLD_CHANGED_PAGE_MARKER prior synthetic page content."]
    calls = []

    def parse(_path, source_type, _ocr=False, page_layout_cache=None):
        calls.append(page_layout_cache or {})
        blocks = [ParsedBlock("Results", page, 0, text) for page, text in enumerate(texts, 1)]
        raw = {page: [block] for page, block in enumerate(blocks, 1)}
        return ParsedDocument("Synthetic pages", [], 2, 2, [], "text", source_type, blocks, [], [],
            raw, {page: hashlib.sha256(text.encode()).hexdigest() for page, text in enumerate(texts, 1)},
            {page: f"layout-{page}" for page in (1, 2)}, {1: ("Results", "Results"), 2: ("Results", "Results")})

    monkeypatch.setattr(s1_index, "parse_markdown", parse)
    assert s1_index.index_selection(database, config, selection)["added"] == 1
    old_sha = _hash(source)
    with sqlite3.connect(database) as conn:
        old_ids = {row[0]: row[1] for row in conn.execute(
            "SELECT page_number,content_id FROM chunks WHERE version_id=?", ("v_" + old_sha,))}

    texts[1] = "NEW_CHANGED_PAGE_MARKER revised synthetic page content."
    source.write_text("synthetic revision two", encoding="utf-8")
    selection.write_text(json.dumps({"root_id": "pages", "file_name": source.name,
        "relative_path": source.name, "sha256": _hash(source), "kind": "markdown",
        "source_type": "reading_note"}) + "\n", encoding="utf-8")
    result = s1_index.index_selection(database, config, selection)

    assert result["reused_pages"] == 1
    assert result["reparsed_pages"] == 1
    with sqlite3.connect(database) as conn:
        new_sha = _hash(source)
        new_ids = {row[0]: row[1] for row in conn.execute(
            "SELECT page_number,content_id FROM chunks WHERE version_id=?", ("v_" + new_sha,))}
    assert new_ids[1] == old_ids[1]
    assert new_ids[2] != old_ids[2]


def test_markdown_acl_filters_before_top_k_and_parent_context_tenant_scope(tmp_path):
    root = tmp_path / "acl"
    root.mkdir()
    foreign = root / "foreign.md"
    allowed = root / "allowed.md"
    foreign.write_text("# Foreign\n\n" + "ACL_CANDIDATE foreign-only marker. " * 20, encoding="utf-8")
    allowed.write_text("# Allowed\n\nACL_CANDIDATE authorized-only marker. " * 10, encoding="utf-8")
    config = tmp_path / "acl-sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "acl", "path": str(root)}]}), encoding="utf-8")
    selection = tmp_path / "acl-selection.jsonl"
    rows = [{"root_id": "acl", "file_name": path.name, "relative_path": path.name,
             "sha256": _hash(path), "kind": "markdown", "source_type": "reading_note",
             **({"collection_id": "tenant-red"} if path == allowed else {})}
            for path in (foreign, allowed)]
    selection.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    database = tmp_path / "acl.sqlite3"
    create_collection(database, "tenant-red", "tenant-owner", "tenant-red")
    s1_index.index_selection(database, config, selection)
    grant_collection_access(database, "tenant-red", "tenant-red", "tenant-reader", "reader",
                            granted_by="tenant-owner")
    hits = s1_index.search(database, "ACL_CANDIDATE", limit=1, principal_id="tenant-reader",
                           principal_tenant_id="tenant-red")
    assert len(hits) == 1 and hits[0]["path"].endswith("allowed.md")

    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE chunks SET page_number=1")
        conn.execute("UPDATE sections SET page_start=1,page_end=1,parent_text="
                     "(SELECT body || ' TENANT_PARENT_MARKER' FROM chunks "
                     "WHERE chunks.section_id=sections.section_id LIMIT 1)")
        conn.commit()
    allowed_hit = s1_index.search(database, "authorized-only", limit=1, principal_id="tenant-reader",
                                  principal_tenant_id="tenant-red")
    qa._attach_parent_context(database, allowed_hit, "tenant-reader", "tenant-red")
    assert "TENANT_PARENT_MARKER" in allowed_hit[0].get("parent_context", "")
    qa._attach_parent_context(database, allowed_hit, "tenant-reader", "tenant-blue")
    assert "parent_context" not in allowed_hit[0]

    stale_version_hit = [dict(allowed_hit[0], version_id="stale-version")]
    qa._attach_parent_context(database, stale_version_hit, "tenant-reader", "tenant-red")
    assert "parent_context" not in stale_version_hit[0]


def test_vector_acl_filters_foreign_high_score_before_top_k(tmp_path):
    root = tmp_path / "vector-acl"
    root.mkdir()
    documents = {
        "foreign.md": "VECTOR_ACL_PROBE alpha beta gamma " * 12,
        "allowed.md": "VECTOR_ACL_PROBE alpha beta gamma authorized " + "unrelated context words " * 30,
        "red-extra-1.md": "red collection support vocabulary alpha beta one two three four",
        "red-extra-2.md": "another red collection support vocabulary five six seven eight",
    }
    selection_rows = []
    for name, body in documents.items():
        source = root / name
        source.write_text(body, encoding="utf-8")
        collection_id = "tenant-blue" if name == "foreign.md" else "tenant-red"
        selection_rows.append({"root_id": "vector-acl", "file_name": name,
            "relative_path": name, "sha256": _hash(source), "kind": "markdown",
            "source_type": "reading_note", "collection_id": collection_id})

    config = tmp_path / "vector-acl-sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "vector-acl", "path": str(root)}]}),
                      encoding="utf-8")
    selection = tmp_path / "vector-acl-selection.jsonl"
    selection.write_text("".join(json.dumps(row) + "\n" for row in selection_rows), encoding="utf-8")
    database = tmp_path / "vector-acl.sqlite3"
    create_collection(database, "tenant-blue", "blue-owner", "tenant-blue")
    create_collection(database, "tenant-red", "red-owner", "tenant-red")
    grant_collection_access(database, "tenant-red", "tenant-red", "tenant-reader", "reader",
                            granted_by="red-owner")
    s1_index.index_selection(database, config, selection)
    artifact = tmp_path / "vector-acl.joblib"
    build_vector_index(database, artifact)

    query = "VECTOR_ACL_PROBE alpha beta gamma"
    blue_top = vector_search(database, query, limit=1, artifact=artifact,
                             principal_id="blue-owner", principal_tenant_id="tenant-blue")
    red_top = vector_search(database, query, limit=1, artifact=artifact,
                            principal_id="tenant-reader", principal_tenant_id="tenant-red")

    assert len(blue_top) == 1 and blue_top[0]["path"].endswith("foreign.md")
    assert len(red_top) == 1 and red_top[0]["path"].endswith("allowed.md")
    assert red_top[0]["version_id"] != blue_top[0]["version_id"]
