"""Deterministic preflight gate for human-reviewed evaluation inputs."""
from __future__ import annotations

import re
from typing import Any


def assess_acceptance(gold_source: str | None, annotations: list[dict[str, Any]],
                      evidence_spans: list[dict[str, Any]]) -> dict[str, Any]:
    issues: list[str] = []
    if not isinstance(gold_source, str) or not gold_source.strip():
        issues.append("gold_source_missing")
    if not isinstance(annotations, list):
        issues.append("annotations_invalid")
        annotations = []
    if not annotations:
        issues.append("annotations_missing")
    if not isinstance(evidence_spans, list):
        issues.append("evidence_spans_invalid")
        evidence_spans = []
    annotation_ids: set[str] = set()
    for row in annotations:
        if not isinstance(row, dict):
            issues.append("annotation_row_invalid")
            continue
        task_id = row.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip() or task_id in annotation_ids:
            issues.append("annotation_task_id_missing_or_duplicate")
            continue
        annotation_ids.add(task_id)
        if row.get("answerability") not in ("answerable", "unanswerable"):
            issues.append(f"answerability_invalid:{task_id}")
        annotator, reviewer = row.get("annotator"), row.get("reviewer")
        if (not isinstance(annotator, str) or not annotator.strip()
                or not isinstance(reviewer, str) or not reviewer.strip()
                or annotator.strip() == reviewer.strip()
                or row.get("review_status") != "approved"):
            issues.append(f"double_review_incomplete:{task_id}")
    spans_by_task: dict[str, list[dict[str, Any]]] = {}
    for span in evidence_spans:
        if not isinstance(span, dict):
            issues.append("evidence_span_invalid")
            continue
        task_id = span.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            issues.append("evidence_span_task_id_invalid")
            continue
        if task_id not in annotation_ids:
            issues.append(f"evidence_span_task_unknown:{task_id}")
            continue
        spans_by_task.setdefault(task_id, []).append(span)
        page = span.get("pdf_page")
        if (not isinstance(page, int) or isinstance(page, bool) or page < 1
                or not isinstance(span.get("quote"), str) or not span["quote"].strip()
                or span.get("page_verified") is not True
                or span.get("quote_verified") is not True
                or not isinstance(span.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", span["sha256"])):
            issues.append(f"evidence_span_unverified:{task_id}")
    for row in annotations:
        if not isinstance(row, dict):
            continue
        task_id = row.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            continue
        if row.get("answerability") == "answerable" and not spans_by_task.get(task_id):
            issues.append(f"evidence_span_missing:{task_id}")
    issues = list(dict.fromkeys(issues))
    blocked = bool(issues)
    return {"status": "blocked" if blocked else "ready",
            "synthetic_only": gold_source == "synthetic_fixture",
            "issues": issues, "accuracy": None}
