import json
from pathlib import Path

import fitz
import pytest
import yaml

from papertrail.audit import _hash
from papertrail.compare import (add_gap_candidate, compare_papers, comparison_report,
                               label_evidence, validate_comparison_matrix)
from papertrail.s1_index import index_selection, open_database


def _paper(path: Path, title: str, sentence: str) -> None:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((40, 60), title, fontsize=16)
    page.insert_text((40, 100), sentence, fontsize=11)
    doc.set_metadata({"title": title})
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    doc.close()


def test_cross_paper_evidence_stays_unclassified_until_user_labels(tmp_path, monkeypatch):
    import json
    trace_path = tmp_path / "approval-trace.jsonl"
    monkeypatch.setenv("PAPERTRAIL_TRACE_JSONL", str(trace_path))
    root = tmp_path / "corpus"
    a, b = root / "paper-a.pdf", root / "paper-b.pdf"
    _paper(a, "Categorical Diffusion Paper A",
           "The method adds multinomial noise for categorical variables and Gaussian noise for continuous variables.")
    _paper(b, "Categorical Diffusion Paper B",
           "The method does not use categorical noise; it represents every feature as a continuous variable.")
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "papers", "path": str(root)}]}), encoding="utf-8")
    manifest = tmp_path / "selection.jsonl"
    manifest.write_text("".join(json.dumps({"root_id": "papers", "file_name": path.name,
        "relative_path": path.name, "sha256": _hash(path), "kind": "pdf", "source_type": "original_pdf"}) + "\n"
        for path in (a, b)), encoding="utf-8")
    db = tmp_path / "local" / "papers.sqlite3"
    assert index_selection(db, config, manifest)["added"] == 2

    result = compare_papers(db, "categorical diffusion", "uses multinomial noise for categorical variables", 4)
    assert result["paper_count"] == 2
    assert all(item["label"] == "unclassified" for item in result["evidence"])
    assert {item["sha256"] for item in result["evidence"]} == {_hash(a), _hash(b)}
    evidence = result["evidence"]
    assert len({item["evidence_id"] for item in evidence}) == len(evidence)
    assert len({item["paper_id"] for item in evidence}) == result["paper_count"] == 2
    conn = open_database(db, readonly=True)
    try:
        for item in evidence:
            indexed = conn.execute(
                "SELECT c.version_id,c.page_number,c.body,v.paper_id,v.sha256,l.absolute_path "
                "FROM chunks c JOIN paper_versions v USING(version_id) "
                "JOIN source_locations l USING(version_id) WHERE c.chunk_id=?",
                (item["chunk_id"],)).fetchone()
            assert indexed
            assert indexed["version_id"] == item["version_id"]
            assert indexed["paper_id"] == item["paper_id"]
            assert indexed["sha256"] == item["sha256"]
            assert indexed["page_number"] == item["pdf_page"]
            assert indexed["absolute_path"] == item["path"]
            assert " ".join(item["quote"].casefold().split()) in " ".join(
                indexed["body"].casefold().split())
    finally:
        conn.close()
    reviewed = label_evidence(db, evidence[0]["evidence_id"], "supports",
                              "Matches the claim's described method.", reviewer_id="reviewer-a")
    assert reviewed["reviewer_id"] == "reviewer-a" and reviewed["labeled_at"]
    approval_event = next(json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()
                          if json.loads(line)["event_name"] == "human.reviewed")
    assert approval_event["event_name"] == "human.reviewed"
    assert approval_event["label"] == "supports"
    assert "evidence_id_hash" in approval_event and "evidence_id" not in approval_event
    label_evidence(db, evidence[1]["evidence_id"], "contradicts", "The paper describes a different treatment.")
    add_gap_candidate(db, result["comparison_id"],
                      "The pilot contains no direct comparison of the two noise processes.",
                      [evidence[0]["evidence_id"], evidence[1]["evidence_id"]])
    report = comparison_report(db, result["comparison_id"])
    assert report["stance_summary"]["supports"] == 1
    assert report["stance_summary"]["contradicts"] == 1
    assert report["gap_candidates"][0]["status"] == "user_proposed"


def test_comparison_matrix_requires_sources_and_preserves_incompatible_conflicting_cells():
    papers = ["paper-a", "paper-b", "paper-c"]
    dimensions = ["effect", "direction"]
    spans = {}
    cells = []
    for paper_id, stance in zip(papers, ("supports", "contradicts", "unclassified")):
        span_id = f"{paper_id}-effect"
        spans[span_id] = {"paper_id": paper_id, "version_id": f"v-{paper_id}",
                          "sha256": ("a" if paper_id == "paper-a" else
                                     "b" if paper_id == "paper-b" else "c") * 64,
                          "pdf_page": 1, "chunk_id": f"chunk-{paper_id}",
                          "quote": f"Synthetic effect evidence from {paper_id}.", "stance": stance}
        cells.append({"paper_id": paper_id, "dimension": "effect", "status": "comparable",
                      "value": "12 units", "reason": None, "evidence_ids": [span_id]})
        dim_span = f"{paper_id}-direction"
        spans[dim_span] = {**spans[span_id], "chunk_id": f"chunk-{paper_id}-direction",
                           "quote": f"Synthetic direction evidence from {paper_id}."}
        cells.append({"paper_id": paper_id, "dimension": "direction", "status": "not_comparable",
                      "value": None, "reason": "不同测量定义", "evidence_ids": [dim_span]})

    matrix = validate_comparison_matrix(papers, dimensions, cells, spans)

    effect_cells = [cell for cell in matrix["cells"] if cell["dimension"] == "effect"]
    assert {cell["evidence_spans"][0]["stance"] for cell in effect_cells} == {
        "supports", "contradicts", "unclassified"}
    assert all(cell["value"] == "12 units" for cell in effect_cells)
    assert all(cell["status"] == "not_comparable" and cell["value"] is None
               and cell["reason"] == "不同测量定义" for cell in matrix["cells"]
               if cell["dimension"] == "direction")
    assert all(cell["evidence_spans"][0]["paper_id"] == cell["paper_id"]
               for cell in matrix["cells"])

    missing_span = [dict(cell, evidence_ids=[]) if cell["paper_id"] == "paper-a"
                    and cell["dimension"] == "effect" else cell for cell in cells]
    with pytest.raises(ValueError, match="every matrix cell requires source EvidenceSpan"):
        validate_comparison_matrix(papers, dimensions, missing_span, spans)
    with pytest.raises(ValueError, match="exactly one cell for every paper and dimension"):
        validate_comparison_matrix(papers, dimensions, cells[:-1], spans)
    wrong_paper = dict(spans["paper-a-effect"], paper_id="paper-b")
    with pytest.raises(ValueError, match="EvidenceSpan must match its paper"):
        validate_comparison_matrix(papers, dimensions, cells,
                                   {**spans, "paper-a-effect": wrong_paper})
    malformed_sha = dict(spans["paper-a-effect"], sha256="g" * 64)
    with pytest.raises(ValueError, match="EvidenceSpan must match its paper"):
        validate_comparison_matrix(papers, dimensions, cells,
                                   {**spans, "paper-a-effect": malformed_sha})
    invalid_stance = dict(spans["paper-a-effect"], stance="fabricated")
    with pytest.raises(ValueError, match="EvidenceSpan must match its paper"):
        validate_comparison_matrix(papers, dimensions, cells,
                                   {**spans, "paper-a-effect": invalid_stance})
    missing_stance = dict(spans["paper-a-effect"])
    missing_stance.pop("stance")
    with pytest.raises(ValueError, match="EvidenceSpan must match its paper"):
        validate_comparison_matrix(papers, dimensions, cells,
                                   {**spans, "paper-a-effect": missing_stance})
    missing_reason = [dict(cell, reason="") if cell["status"] == "not_comparable" else cell
                      for cell in cells]
    with pytest.raises(ValueError, match="not_comparable cell requires a reason"):
        validate_comparison_matrix(papers, dimensions, missing_reason, spans)


@pytest.mark.parametrize("papers,dimensions", [([[]], ["effect"]), (["paper-a"], [[]])])
def test_comparison_matrix_rejects_unhashable_ids_as_contract_errors(papers, dimensions):
    with pytest.raises(ValueError, match="paper_ids|dimensions"):
        validate_comparison_matrix(papers, dimensions, [], {})


@pytest.mark.parametrize("malformed", ["cells_container", "evidence_container", "cell_row",
                                       "cell_paper_id", "evidence_id"])
def test_comparison_matrix_rejects_malformed_cell_inputs(malformed):
    cell = {"paper_id": "paper-a", "dimension": "effect", "status": "comparable",
            "value": "12 units", "evidence_ids": ["span-a"]}
    cells, spans = [cell], {"span-a": {}}
    if malformed == "cells_container":
        cells = None
    elif malformed == "evidence_container":
        spans = None
    elif malformed == "cell_row":
        cells = [None]
    elif malformed == "cell_paper_id":
        cells = [dict(cell, paper_id=[])]
    else:
        cells = [dict(cell, evidence_ids=[[]])]

    with pytest.raises(ValueError):
        validate_comparison_matrix(["paper-a"], ["effect"], cells, spans)


@pytest.mark.parametrize("container", ["paper_ids", "dimensions"])
def test_comparison_matrix_rejects_string_id_containers(container):
    paper_ids, dimensions = ["paper-a"], ["effect"]
    paper_id, dimension = "paper-a", "effect"
    if container == "paper_ids":
        paper_ids, paper_id = "p", "p"
    else:
        dimensions, dimension = "x", "x"
    span_id = "synthetic-span"
    spans = {span_id: {"paper_id": paper_id, "version_id": "v1", "sha256": "a" * 64,
                      "pdf_page": 1, "chunk_id": "chunk-1", "quote": "Synthetic evidence."}}
    cells = [{"paper_id": paper_id, "dimension": dimension, "status": "comparable",
              "value": "12 units", "evidence_ids": [span_id]}]

    with pytest.raises(ValueError, match="paper_ids|dimensions"):
        validate_comparison_matrix(paper_ids, dimensions, cells, spans)
