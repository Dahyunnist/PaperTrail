import json
from pathlib import Path

from papertrail.run_manifest import validate_manifest, validate_trace_event

ROOT = Path(__file__).resolve().parents[1]


def _manifest():
    return {"schema_version": 1, "run_id": "synthetic-run", "trace_id": "trace-1",
            "git_sha": "1234567", "dataset_sha256": "a" * 64, "prompt_sha256": None,
            "scorer_sha256": "b" * 64, "split": "synthetic-fixture",
            "runtime": {"python": "CPython 3.12", "platform": "Windows", "lock_sha256": "c" * 64},
            "model_id": None, "gold_source": "synthetic_fixture",
            "budget": {"cap_usd": None, "spent_usd": None, "status": "not_applicable"},
            "cost_usd": None, "status": "passed", "started_at": "2026-11-12T00:00:00Z",
            "completed_at": "2026-11-12T00:00:01Z"}


def test_run_manifest_rejects_fabricated_required_ids_and_naive_timestamps():
    row = _manifest() | {"run_id": [], "trace_id": " "}
    row["started_at"] = "2026-11-12T00:00:00"

    issues = validate_manifest(row)

    assert "invalid:run_id" in issues
    assert "invalid:trace_id" in issues
    assert "invalid:started_at" in issues
    missing_ids = _manifest()
    missing_ids.pop("run_id")
    missing_ids.pop("trace_id")
    assert {"missing:run_id", "missing:trace_id"} <= set(validate_manifest(missing_ids))


def test_run_manifest_rejects_boolean_schema_version():
    assert "schema_version must be 1" in validate_manifest(_manifest() | {"schema_version": True})


def test_trace_rejects_fabricated_required_fields():
    event = {"run_id": "r", "trace_id": "t", "span_id": "s",
             "event_name": "citation.validated", "timestamp": "2026-11-12T00:00:00Z"}
    for field, value, expected in (("run_id", [], "invalid:run_id"),
                                   ("trace_id", " ", "invalid:trace_id"),
                                   ("span_id", False, "invalid:span_id"),
                                   ("timestamp", "yesterday", "invalid:timestamp"),
                                   ("event_name", [], "invalid:event_name")):
        malformed = {**event, field: value}
        assert expected in validate_trace_event(malformed)
    missing_ids = {key: value for key, value in event.items()
                   if key not in {"run_id", "trace_id", "span_id"}}
    assert {"missing:run_id", "missing:trace_id", "missing:span_id"} <= set(
        validate_trace_event(missing_ids))


def test_shared_synthetic_manifests_and_traces_validate():
    manifests = [json.loads(line) for line in (ROOT / "evals/synthetic-run-manifests-v1.jsonl").read_text().splitlines()]
    traces = [json.loads(line) for line in (ROOT / "evals/synthetic-run-traces-v1.jsonl").read_text().splitlines()]
    assert len(manifests) == 2
    assert all(validate_manifest(row) == [] for row in manifests)
    assert all(validate_trace_event(row) == [] for row in traces)
    assert {row["event_name"] for row in traces} == {
        "retrieval.completed", "rerank.completed", "generation.completed",
        "citation.validated", "access.checked", "human.reviewed"}


def test_manifest_rejects_missing_provenance_and_non_synthetic_values():
    row = _manifest()
    del row["scorer_sha256"]
    row["gold_source"] = "private_pdf"
    row["model_id"] = "remote-model"
    row["cost_usd"] = 0.1
    issues = validate_manifest(row)
    assert "missing:scorer_sha256" in issues
    assert "synthetic run must declare gold_source=synthetic_fixture" in issues
    assert "offline run must declare model_id=null" in issues
    assert "offline run cost_usd must be null" in issues


def test_manifest_rejects_invalid_git_split_status_and_budget():
    row = _manifest() | {"git_sha": "bad", "split": " ", "status": "unknown"}
    row["budget"] = {"cap_usd": -1, "spent_usd": 0, "status": "ok"}
    issues = validate_manifest(row)
    assert "invalid:git_sha" in issues
    assert "invalid:split" in issues
    assert "invalid:status" in issues
    assert "invalid:budget.cap_usd" in issues


def test_manifest_and_trace_reject_secrets_paths_prompts_and_text():
    manifest = _manifest() | {"private_path": "C:\\Users\\person\\paper.pdf", "api_key": "secret"}
    assert any(issue.startswith("forbidden_field") for issue in validate_manifest(manifest))
    event = {"run_id": "r", "trace_id": "t", "span_id": "s", "event_name": "citation.validated",
             "timestamp": "2026-11-12T00:00:00Z", "attributes": {"raw_prompt": "question", "full_text": "paper"}}
    assert len([issue for issue in validate_trace_event(event) if issue.startswith("forbidden_field")]) == 2


def test_manifest_and_trace_reject_private_fields_nested_in_lists():
    manifest = _manifest() | {"extensions": [{"nested": [{"api_key": "synthetic-secret"}]}]}
    assert any(issue.startswith("forbidden_field:extensions") for issue in validate_manifest(manifest))
    event = {"run_id": "r", "trace_id": "t", "span_id": "s",
             "event_name": "evaluation.failed", "timestamp": "2026-11-12T00:00:00Z",
             "stage": "compare_modes", "error_type": "RuntimeError",
             "details": [{"source": "C:\\synthetic\\private.pdf"}]}
    issues = validate_trace_event(event)
    assert "private_path:details.[0].source" in issues


def test_manifest_and_trace_reject_unc_network_paths_in_values():
    manifest = _manifest() | {"runtime": {"python": "CPython 3.12",
                                          "platform": r"\\fileserver\private\fixture",
                                          "lock_sha256": "c" * 64}}
    assert "private_path:runtime.platform" in validate_manifest(manifest)
    event = {"run_id": "r", "trace_id": "t", "span_id": "s",
             "event_name": "timeout", "timestamp": "2026-11-12T00:00:00Z",
             "operation": r"\\fileserver\private\fixture", "provider": "synthetic"}
    assert "private_path:operation" in validate_trace_event(event)


def test_trace_requires_standard_ids_and_event_name():
    issues = validate_trace_event({"run_id": "r", "trace_id": "t", "event_name": "custom"})
    assert "missing:span_id" in issues
    assert "missing:timestamp" in issues
    assert "invalid:event_name" in issues


def test_trace_rejects_unallowlisted_attributes():
    event = {"run_id": "r", "trace_id": "t", "span_id": "s",
             "event_name": "evaluation.failed", "timestamp": "2026-11-12T00:00:00Z",
             "stage": "compare_modes", "error_type": "RuntimeError",
             "error_message": "private details"}
    assert "unsupported_field:error_message" in validate_trace_event(event)


def test_evaluation_usage_trace_requires_observed_zero_request_counts():
    event = {"run_id": "r", "trace_id": "t", "span_id": "s",
             "event_name": "evaluation.usage", "timestamp": "2026-11-12T00:00:00Z",
             "request_count": 0, "response_count": 0, "cost_usd_estimate": 0,
             "usage_status": "observed_zero_requests"}
    assert validate_trace_event(event) == []
    event["request_count"] = 1
    assert "invalid:evaluation_usage" in validate_trace_event(event)
