from scripts.evaluate_pt_retrieval_ablation_dev import _summary_only_report
from scripts.prepare_pt_public_ablation_indexes import GROUPS, prepare_indexes
import json
import sqlite3


def test_summary_only_report_keeps_aggregates_and_drops_question_gold():
    source = {
        "scope": {"answerable_questions": 1, "model_calls": 0},
        "variants": {"bm25@20": {"gold_pages": 1, "page_hits": 1}},
        "groups": [{"questions": [{
            "question": "private question text",
            "targets": [{"quote": "private gold quote", "sha256": "source hash"}],
        }]}],
    }

    result = _summary_only_report(source)

    assert result["scope"] == source["scope"]
    assert result["variants"] == source["variants"]
    assert "groups" not in result


def test_prepare_indexes_migrates_copies_and_preserves_source(tmp_path):
    source = tmp_path / "source"
    output = tmp_path / "copy"
    source.mkdir()
    source_hashes = {}
    for group in GROUPS:
        path = source / f"{group}-development.sqlite3"
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TABLE marker(value TEXT)")
            connection.execute("INSERT INTO marker VALUES('local source data')")
        source_hashes[path.name] = path.read_bytes()

    manifest = prepare_indexes(source, output)

    assert manifest["source_unchanged"] is True
    assert all((source / name).read_bytes() == data for name, data in source_hashes.items())
    assert all((output / f"{group}-development.sqlite3").is_file() for group in GROUPS)
    saved = json.loads((output / "copy-manifest.json").read_text(encoding="utf-8"))
    assert saved["source_unchanged"] is True
    assert "local source data" not in json.dumps(saved)
