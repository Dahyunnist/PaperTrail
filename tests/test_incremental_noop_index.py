import json
import sqlite3

import pytest
import yaml

from papertrail import s1_index
from papertrail.audit import _hash


@pytest.mark.parametrize("reconcile", [False, True])
def test_current_unchanged_document_skips_parser_and_preserves_index(tmp_path, monkeypatch, reconcile):
    root = tmp_path / "source"
    root.mkdir()
    source = root / "stable.md"
    source.write_text(
        "# Stable synthetic source\n\nNOOP_INDEX_MARKER keeps this indexed content stable.\n",
        encoding="utf-8",
    )
    sources = tmp_path / "sources.yaml"
    sources.write_text(yaml.safe_dump({"roots": [{"id": "synthetic", "path": str(root)}]}),
                       encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    selection.write_text(json.dumps({
        "root_id": "synthetic",
        "file_name": source.name,
        "relative_path": source.name,
        "sha256": _hash(source),
        "kind": "markdown",
        "source_type": "reading_note",
    }) + "\n", encoding="utf-8")
    database = tmp_path / "papers.sqlite3"

    initial = s1_index.index_selection(database, sources, selection, reconcile=reconcile)
    assert initial["added"] == 1
    before = s1_index.search(database, "NOOP_INDEX_MARKER")
    assert before
    with sqlite3.connect(database) as conn:
        revision_before = conn.execute(
            "SELECT value FROM app_metadata WHERE key='index_revision'").fetchone()[0]

    def fail_if_parsed(*_args, **_kwargs):
        raise AssertionError("unchanged current document was parsed again")

    monkeypatch.setattr(s1_index, "parse_markdown", fail_if_parsed)
    repeated = s1_index.index_selection(database, sources, selection, reconcile=reconcile)

    assert repeated["added"] == 0
    assert repeated["duplicates"] == 1
    assert repeated["extracted_pages"] == 0
    assert repeated["chunks"] == 0
    assert repeated["issues"] == []
    assert s1_index.search(database, "NOOP_INDEX_MARKER") == before
    with sqlite3.connect(database) as conn:
        revision_after = conn.execute(
            "SELECT value FROM app_metadata WHERE key='index_revision'").fetchone()[0]
    assert revision_after == revision_before
