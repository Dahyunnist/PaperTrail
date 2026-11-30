from pathlib import Path

import pytest

from papertrail import retrieval


@pytest.mark.parametrize("entrypoint", ["retrieve", "vector_search", "hybrid_search"])
@pytest.mark.parametrize("limit", [0, -1, True, 1.5, "2"])
def test_retrieval_entrypoints_reject_invalid_limit_before_io(
        entrypoint, limit, tmp_path, monkeypatch):
    def unexpected_io(*_args, **_kwargs):
        raise AssertionError("invalid limit reached retrieval or index IO")

    monkeypatch.setattr(retrieval, "bm25_search", unexpected_io)
    monkeypatch.setattr(retrieval, "_vector_dependencies", unexpected_io)
    monkeypatch.setattr(retrieval, "authorized_version_ids", unexpected_io)
    call = getattr(retrieval, entrypoint)
    kwargs = {"mode": "bm25"} if entrypoint == "retrieve" else {}

    with pytest.raises(ValueError, match="limit must be >= 1"):
        call(Path(tmp_path / "unused.sqlite3"), "synthetic query", limit=limit, **kwargs)
