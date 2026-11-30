import pytest

from papertrail.acceptance_gate import assess_acceptance


def _fixture():
    annotations = [{"task_id": "SYN-01", "answerability": "answerable",
                    "annotator": "reviewer-a", "reviewer": "reviewer-b",
                    "review_status": "approved"}]
    spans = [{"task_id": "SYN-01", "pdf_page": 1,
              "quote": "Synthetic fixture quote.", "sha256": "a" * 64,
              "page_verified": True, "quote_verified": True}]
    return annotations, spans


def test_acceptance_gate_marks_complete_synthetic_inputs_ready_without_accuracy():
    annotations, spans = _fixture()

    result = assess_acceptance("synthetic_fixture", annotations, spans)

    assert result == {"status": "ready", "synthetic_only": True, "issues": [], "accuracy": None}


@pytest.mark.parametrize("missing", ["gold_source", "reviewer", "page", "quote", "span"])
def test_acceptance_gate_blocks_missing_provenance_review_or_verified_evidence(missing):
    annotations, spans = _fixture()
    source = "synthetic_fixture"
    if missing == "gold_source":
        source = None
    elif missing == "reviewer":
        annotations[0]["reviewer"] = annotations[0]["annotator"]
    elif missing == "page":
        spans[0]["pdf_page"] = True
    elif missing == "quote":
        spans[0]["quote_verified"] = False
    elif missing == "span":
        spans = []

    result = assess_acceptance(source, annotations, spans)

    assert result["status"] == "blocked"
    assert result["accuracy"] is None
    assert result["issues"]


def test_acceptance_gate_blocks_unapproved_annotation():
    annotations, spans = _fixture()
    annotations[0]["review_status"] = "pending"
    result = assess_acceptance("synthetic_fixture", annotations, spans)
    assert result["status"] == "blocked" and result["accuracy"] is None


@pytest.mark.parametrize("answerability", [None, "answerble", "unknown"])
def test_acceptance_gate_blocks_missing_or_invalid_answerability(answerability):
    annotations, spans = _fixture()
    annotations[0]["answerability"] = answerability

    result = assess_acceptance("synthetic_fixture", annotations, spans)

    assert result["status"] == "blocked"
    assert result["accuracy"] is None
    assert "answerability_invalid:SYN-01" in result["issues"]


@pytest.mark.parametrize("malformed", ["annotation", "evidence_span"])
def test_acceptance_gate_blocks_non_object_rows_without_crashing(malformed):
    annotations, spans = _fixture()
    if malformed == "annotation":
        annotations = [None]
        expected_issue = "annotation_row_invalid"
    else:
        spans = [None]
        expected_issue = "evidence_span_invalid"

    result = assess_acceptance("synthetic_fixture", annotations, spans)

    assert result["status"] == "blocked"
    assert result["accuracy"] is None
    assert expected_issue in result["issues"]


@pytest.mark.parametrize("malformed", ["annotations_container", "evidence_container", "span_task_id"])
def test_acceptance_gate_blocks_malformed_evidence_inputs(malformed):
    annotations, spans = _fixture()
    if malformed == "annotations_container":
        annotations = None
        expected_issue = "annotations_invalid"
    elif malformed == "evidence_container":
        spans = None
        expected_issue = "evidence_spans_invalid"
    else:
        spans[0]["task_id"] = []
        expected_issue = "evidence_span_task_id_invalid"

    result = assess_acceptance("synthetic_fixture", annotations, spans)

    assert result["status"] == "blocked"
    assert result["accuracy"] is None
    assert expected_issue in result["issues"]


def test_acceptance_gate_blocks_evidence_for_unknown_task():
    annotations, spans = _fixture()
    spans.append({**spans[0], "task_id": "SYN-UNKNOWN"})

    result = assess_acceptance("synthetic_fixture", annotations, spans)

    assert result["status"] == "blocked"
    assert result["accuracy"] is None
    assert "evidence_span_task_unknown:SYN-UNKNOWN" in result["issues"]


def test_acceptance_gate_blocks_unhashable_annotation_task_id_without_crashing():
    annotations, spans = _fixture()
    annotations[0]["task_id"] = []

    result = assess_acceptance("synthetic_fixture", annotations, spans)

    assert result["status"] == "blocked"
    assert result["accuracy"] is None
    assert "annotation_task_id_missing_or_duplicate" in result["issues"]
