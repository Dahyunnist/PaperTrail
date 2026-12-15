import json

import pytest
import yaml

from papertrail import s1_index
from papertrail.audit import _hash


@pytest.mark.parametrize("search_name", ["search", "search_or", "search_content_shadow"])
@pytest.mark.parametrize("limit", [0, -1])
def test_fts_search_modes_return_no_rows_for_nonpositive_limit(tmp_path, search_name, limit):
    root = tmp_path / "source"
    root.mkdir()
    source = root / "tiny.md"
    source.write_text(
        "# Synthetic zero limit\n\nZERO_LIMIT_MARKER authorized content for FTS.\n",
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
    assert s1_index.index_selection(database, sources, selection)["added"] == 1

    search_fn = getattr(s1_index, search_name)
    assert search_fn(database, "ZERO_LIMIT_MARKER", limit=limit) == []
