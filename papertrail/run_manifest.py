"""Validate public-safe evaluation run manifests and event traces."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

EVENT_NAMES = {"retrieval.completed", "rerank.completed", "generation.completed",
               "citation.validated", "access.checked", "human.reviewed", "evaluation.failed",
               "evaluation.usage", "timeout", "retry", "budget_exceeded", "checkpoint_resume",
               "tool.selected", "tool.executed"}
FORBIDDEN_KEYS = {"prompt", "raw_prompt", "full_text", "document_text", "api_key", "secret", "token", "path", "absolute_path"}
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _privacy_issues(row: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    def walk(value: Any, prefix: str = "") -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if key.casefold() in FORBIDDEN_KEYS or "secret" in key.casefold() or "api_key" in key.casefold():
                    issues.append(f"forbidden_field:{prefix}{key}")
                walk(child, prefix + key + ".")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{prefix}[{index}].")
        elif isinstance(value, str) and re.search(
                r"(?:[A-Za-z]:[\\/]|/Users/|/home/|/private/|\\\\[^\\/]+[\\/][^\\/]+|//[^/]+/[^/]+)", value):
            issues.append(f"private_path:{prefix.rstrip('.')}" )
    walk(row)
    return issues


def validate_manifest(row: dict[str, Any]) -> list[str]:
    required = {"schema_version", "run_id", "trace_id", "git_sha", "dataset_sha256", "prompt_sha256", "scorer_sha256", "split", "runtime", "model_id", "gold_source", "budget", "cost_usd", "status", "started_at", "completed_at"}
    issues = [f"missing:{key}" for key in sorted(required - row.keys())]
    if type(row.get("schema_version")) is not int or row["schema_version"] != 1:
        issues.append("schema_version must be 1")
    for key in ("run_id", "trace_id"):
        if key in row and (not isinstance(row[key], str) or not row[key].strip()):
            issues.append(f"invalid:{key}")
    for key in ("dataset_sha256", "scorer_sha256"):
        if not isinstance(row.get(key), str) or not SHA256.fullmatch(row[key]):
            issues.append(f"invalid:{key}")
    if row.get("prompt_sha256") is not None and (not isinstance(row["prompt_sha256"], str) or not SHA256.fullmatch(row["prompt_sha256"])):
        issues.append("invalid:prompt_sha256")
    if row.get("cost_usd") is not None and (not isinstance(row["cost_usd"], (int, float)) or isinstance(row["cost_usd"], bool) or row["cost_usd"] < 0):
        issues.append("invalid:cost_usd")
    if row.get("gold_source") != "synthetic_fixture":
        issues.append("synthetic run must declare gold_source=synthetic_fixture")
    if row.get("model_id") is not None:
        issues.append("offline run must declare model_id=null")
    if row.get("cost_usd") is not None:
        issues.append("offline run cost_usd must be null")
    runtime = row.get("runtime")
    if (not isinstance(runtime, dict) or not isinstance(runtime.get("python"), str)
            or not isinstance(runtime.get("platform"), str)
            or not isinstance(runtime.get("lock_sha256"), str)
            or not SHA256.fullmatch(runtime["lock_sha256"])):
        issues.append("runtime provenance missing or invalid")
    if not isinstance(row.get("budget"), dict) or not {"cap_usd", "spent_usd", "status"} <= row["budget"].keys():
        issues.append("budget fields missing")
    git_sha = row.get("git_sha")
    if not isinstance(git_sha, str) or not re.fullmatch(r"[0-9a-f]{7,40}", git_sha):
        issues.append("invalid:git_sha")
    if not isinstance(row.get("split"), str) or not row["split"].strip():
        issues.append("invalid:split")
    if row.get("status") not in {"passed", "failed", "blocked"}:
        issues.append("invalid:status")
    for key in ("started_at", "completed_at"):
        value = row.get(key)
        try:
            if not isinstance(value, str):
                raise ValueError
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError
        except ValueError:
            issues.append(f"invalid:{key}")
    budget = row.get("budget")
    if isinstance(budget, dict):
        for key in ("cap_usd", "spent_usd"):
            value = budget.get(key)
            if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0):
                issues.append(f"invalid:budget.{key}")
    issues.extend(_privacy_issues(row))
    return issues


def validate_trace_event(row: dict[str, Any]) -> list[str]:
    issues = []
    for key in ("run_id", "trace_id", "span_id", "event_name", "timestamp"):
        if key not in row or row[key] is None or row[key] == "":
            issues.append(f"missing:{key}")
        elif not isinstance(row[key], str) or not row[key].strip():
            issues.append(f"invalid:{key}")
    event_name = row.get("event_name")
    if not isinstance(event_name, str) or event_name not in EVENT_NAMES:
        issues.append("invalid:event_name")
    else:
        from .trace import _ALLOWED
        allowed = {"run_id", "trace_id", "span_id", "event_name", "timestamp"} | _ALLOWED[event_name]
        issues.extend(f"unsupported_field:{key}" for key in sorted(row.keys() - allowed))
        specs = {
            "timeout": ("operation", "provider"),
            "retry": ("operation", "attempt"),
            "budget_exceeded": ("budget_type", "limit"),
            "checkpoint_resume": ("component", "resumed_count"),
            "tool.selected": ("tool_name", None),
            "tool.executed": ("tool_name", "status"),
        }
        if row["event_name"] in specs:
            first, second = specs[row["event_name"]]
            if not isinstance(row.get(first), str) or not row[first].strip():
                issues.append(f"invalid:{first}")
            value = row.get(second) if second else None
            if row["event_name"] == "tool.selected":
                value = None
            elif row["event_name"] == "tool.executed":
                if value not in {"completed", "rejected"}:
                    issues.append("invalid:status")
                if value == "rejected" and (not isinstance(row.get("error_type"), str)
                                              or not row["error_type"].strip()):
                    issues.append("invalid:error_type")
            elif row["event_name"] == "retry":
                if type(value) is not int or value < 2:
                    issues.append("invalid:attempt")
            elif row["event_name"] == "budget_exceeded":
                if (not isinstance(value, (int, float, str)) or isinstance(value, bool)
                        or (isinstance(value, (int, float)) and value <= 0)
                        or (isinstance(value, str) and not value)):
                    issues.append("invalid:limit")
            elif row["event_name"] == "checkpoint_resume":
                if type(value) is not int or value < 1:
                    issues.append("invalid:resumed_count")
            elif not isinstance(value, str) or not value.strip():
                issues.append("invalid:provider")
        if row["event_name"] == "evaluation.usage":
            if (type(row.get("request_count")) is not int or row["request_count"] != 0
                    or type(row.get("response_count")) is not int or row["response_count"] != 0
                    or not isinstance(row.get("cost_usd_estimate"), (int, float))
                    or isinstance(row.get("cost_usd_estimate"), bool)
                    or row["cost_usd_estimate"] != 0
                    or row.get("usage_status") != "observed_zero_requests"):
                issues.append("invalid:evaluation_usage")
    timestamp = row.get("timestamp")
    try:
        if not isinstance(timestamp, str):
            raise ValueError
        parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed_timestamp.tzinfo is None:
            raise ValueError
    except ValueError:
        issues.append("invalid:timestamp")
    return issues + _privacy_issues(row)
