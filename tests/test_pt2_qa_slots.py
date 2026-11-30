import pytest

from papertrail import qa


def _passage(slot, *, paper_id="paper-synthetic", version_id="version-synthetic",
            chunk_id="passage-synthetic"):
    return {"paper_id": paper_id, "version_id": version_id,
            "chunk_id": chunk_id, "subquestion_ids": [slot]}


def test_decomposed_slot_requires_source_version_and_passage_ids():
    complete = [_passage(0, paper_id="source-a", version_id="version-a", chunk_id="passage-a"),
                _passage(1, paper_id="source-b", version_id="version-b", chunk_id="passage-b")]
    coverage = getattr(qa, "_missing_evidence_subquestions", None)
    assert callable(coverage), "slot coverage helper must validate evidence provenance"
    assert coverage(complete, ["Question A", "Question B"]) == []
    assert coverage(complete[:1], ["Question A", "Question B"]) == [1]

    for field in ("paper_id", "version_id", "chunk_id"):
        missing_identity = [*complete]
        missing_identity[1] = {**complete[1], field: " "}
        assert coverage(missing_identity, ["Question A", "Question B"]) == [1]


@pytest.mark.parametrize("bad_slot", [True, -1, 2, "1"])
def test_decomposed_slot_ignores_invalid_slot_ids(bad_slot):
    passages = [_passage(0), _passage(bad_slot)]
    coverage = getattr(qa, "_missing_evidence_subquestions", None)
    assert callable(coverage), "slot coverage helper must validate evidence provenance"
    assert coverage(passages, ["Question A", "Question B"]) == [1]
