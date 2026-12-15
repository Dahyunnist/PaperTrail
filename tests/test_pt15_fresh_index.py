from __future__ import annotations

import sqlite3

import pytest


def test_pt15_execution_builds_and_keeps_group_isolated_public_indexes(tmp_path, monkeypatch):
    from scripts import evaluate_pt15_public_four_arm_once as runner
    from papertrail import retrieval, semantic
    import scripts.evaluate_pt_public_bge_ablation as public_index

    monkeypatch.setattr(runner, "ROOT", tmp_path)
    calls = []

    def prepare(database_dir, *, groups):
        group = groups[0]
        calls.append((group, database_dir))
        database_dir.mkdir(parents=True)
        database = database_dir / "public-development.sqlite3"
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE paper_versions(parser_version TEXT)")
            connection.execute("INSERT INTO paper_versions VALUES('synthetic-parser-v1')")
        return {"selected": 3, "added": 3,
                "source_manifest_sha256": {group: f"manifest-{group}"}}

    def build(_database, artifact):
        artifact.write_bytes(b"synthetic-index")
        return {"chunks": 1}

    monkeypatch.setattr(public_index, "prepare_public_index", prepare)
    monkeypatch.setattr(retrieval, "build_vector_index", build)
    monkeypatch.setattr(semantic, "build_bge_index", build)

    work_dir = tmp_path / ".tmp" / "pt15-fresh-index-test"
    databases, provenance = runner._prepare_fresh_public_indexes(work_dir, groups=("pt7", "pt8"))

    assert set(databases) == {"pt7", "pt8"}
    assert [group for group, _ in calls] == ["pt7", "pt8"]
    assert all(database.is_file() for database in databases.values())
    assert all(database.with_name(database.stem + suffix).is_file()
               for database in databases.values()
               for suffix in (".vectors.joblib", ".bge.joblib"))
    assert provenance["build_mode"] == "fresh_per_group_from_hash_verified_public_pdfs"
    assert provenance["groups"]["pt7"]["indexed_pdf_count"] == 3
    assert provenance["groups"]["pt7"]["parser_version"] == "synthetic-parser-v1"
    assert work_dir.is_dir()


def test_pt15_fresh_index_builder_rejects_partial_public_source_index(tmp_path, monkeypatch):
    from scripts import evaluate_pt15_public_four_arm_once as runner
    import scripts.evaluate_pt_public_bge_ablation as public_index

    monkeypatch.setattr(runner, "ROOT", tmp_path)

    def incomplete(_database_dir, *, groups):
        return {"selected": 3, "added": 2,
                "source_manifest_sha256": {groups[0]: "manifest"}}

    monkeypatch.setattr(public_index, "prepare_public_index", incomplete)

    with pytest.raises(RuntimeError, match="fresh public index was incomplete"):
        runner._prepare_fresh_public_indexes(
            tmp_path / ".tmp" / "pt15-partial-index-test", groups=("pt7",))


def test_pt15_fresh_index_builder_never_reuses_or_overwrites_workspace(tmp_path, monkeypatch):
    from scripts import evaluate_pt15_public_four_arm_once as runner

    monkeypatch.setattr(runner, "ROOT", tmp_path)
    work_dir = tmp_path / ".tmp" / "pt15-existing-index-test"
    work_dir.mkdir(parents=True)
    marker = work_dir / "keep.txt"
    marker.write_text("preserve", encoding="utf-8")

    with pytest.raises(FileExistsError, match="already exists"):
        runner._prepare_fresh_public_indexes(work_dir, groups=("pt7",))

    assert marker.read_text(encoding="utf-8") == "preserve"
