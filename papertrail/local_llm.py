"""Small Ollama-compatible local chat client; no hosted fallback."""

from __future__ import annotations

import json
import os
import threading
import uuid
from contextvars import ContextVar
from contextlib import contextmanager
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from typing import Any
from datetime import datetime, timezone
from pathlib import Path

_BUDGET_LOCK = threading.Lock()
_FLASH_PEAK_INPUT_PER_M = 0.30
_FLASH_PEAK_OUTPUT_PER_M = 3.96
_MAX_PROMPT_CHARS = 2_400
_MAX_OUTPUT_TOKENS = 800
_MAX_BUDGET_USD = 1.50
_MAX_TOKENS_PER_CHAR = 4
_TURN_MAX_CALLS = 16
_TURN_MAX_COST_USD = 0.05
_turn_budget: ContextVar[dict[str, Any] | None] = ContextVar("papertrail_turn_budget", default=None)
_provider_request_budget: ContextVar[dict[str, Any] | None] = ContextVar("papertrail_provider_request_budget", default=None)
_REQUEST_BUDGET_LOCK = threading.Lock()


class ProviderRequestBudgetExceeded(RuntimeError):
    """The run-level provider request cap blocked a call before transport."""


class ModelResponseTruncated(RuntimeError):
    """A provider stopped at its output limit before completing the JSON response."""

    def __init__(self, message: str, usage: dict[str, Any] | None = None):
        super().__init__(message)
        self.usage = usage or {}


@contextmanager
def model_turn_budget():
    """Bound all model calls made while answering one question."""
    budget = {"calls": 0, "reserved_usd": 0.0, "max_calls": _TURN_MAX_CALLS,
              "max_reserved_usd": _TURN_MAX_COST_USD}
    token = _turn_budget.set(budget)
    try:
        yield budget
    finally:
        _turn_budget.reset(token)


@contextmanager
def provider_request_budget(max_provider_requests: int | None = None, *, disable_retries: bool = False):
    """Share a hard provider-request cap across one run and its child QA turns."""
    if max_provider_requests is not None and (
            isinstance(max_provider_requests, bool) or not isinstance(max_provider_requests, int)
            or max_provider_requests < 0):
        raise ValueError("max_provider_requests must be a non-negative integer or None")
    budget = {"max_provider_requests": max_provider_requests, "reserved_requests": 0,
              "disable_retries": bool(disable_retries)}
    token = _provider_request_budget.set(budget)
    try:
        yield budget
    finally:
        _provider_request_budget.reset(token)


def provider_request_budget_snapshot() -> dict[str, int | bool | None] | None:
    budget = _provider_request_budget.get()
    return dict(budget) if budget is not None else None


def provider_retries_disabled() -> bool:
    budget = _provider_request_budget.get()
    return bool(budget and budget["disable_retries"])


def _reserve_turn_call(system: str, prompt: str) -> None:
    from .trace import emit
    budget = _turn_budget.get()
    calls = budget["calls"] if budget is not None else 0
    hosted = os.environ.get("PAPERTRAIL_LLM_PROVIDER") == "openai-compatible"
    reserve = (_max_request_cost(len(system) + len(prompt) + len("\nReturn a valid JSON object only."))
               if hosted else 0.0)
    run_budget = _provider_request_budget.get()
    with _REQUEST_BUDGET_LOCK:
        if run_budget is not None:
            limit = run_budget["max_provider_requests"]
            if limit is not None and run_budget["reserved_requests"] >= limit:
                emit("budget_exceeded", budget_type="provider_requests", limit=limit)
                raise ProviderRequestBudgetExceeded(
                    "Run-level provider-request budget reached; request blocked before sending")
        if budget is not None and calls >= _TURN_MAX_CALLS:
            emit("budget_exceeded", budget_type="model_calls", limit=_TURN_MAX_CALLS)
            raise RuntimeError("QA turn model-call budget reached; request blocked before sending")
        if budget is not None and budget["reserved_usd"] + reserve > _TURN_MAX_COST_USD:
            emit("budget_exceeded", budget_type="turn_cost_usd", limit=_TURN_MAX_COST_USD)
            raise RuntimeError("QA turn model-cost budget reached; request blocked before sending")
        if run_budget is not None:
            run_budget["reserved_requests"] += 1
        if budget is not None:
            budget["calls"] += 1
            budget["reserved_usd"] = round(budget["reserved_usd"] + reserve, 8)


def configured_model() -> str | None:
    return os.environ.get("PAPERTRAIL_LLM_MODEL") or None


def chat_json(model: str, system: str, prompt: str, *, thinking: bool | None = None) -> dict[str, Any]:
    _reserve_turn_call(system, prompt)
    if os.environ.get("PAPERTRAIL_LLM_PROVIDER", "ollama") == "openai-compatible":
        return _openai_compatible_json(model, system, prompt, thinking=thinking)
    base = os.environ.get("PAPERTRAIL_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    payload = json.dumps({"model": model, "stream": False, "format": "json",
                          "messages": [{"role": "system", "content": system},
                                       {"role": "user", "content": prompt}]}, ensure_ascii=False).encode()
    request = Request(base + "/api/chat", data=payload,
                      headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=float(os.environ.get("PAPERTRAIL_LLM_TIMEOUT", "45"))) as response:
            result = json.loads(response.read())
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
            from .trace import emit
            emit("timeout", operation="model_request", provider="ollama")
        raise RuntimeError(f"本机模型调用失败：{type(exc).__name__}") from exc
    try:
        content = json.loads(result["message"]["content"])
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        if result.get("done_reason") == "length":
            raise ModelResponseTruncated("本机模型输出达到长度限制，JSON 不完整", {
                key: result.get(key) for key in ("prompt_eval_count", "eval_count", "total_duration")
            }) from exc
        raise RuntimeError("本机模型没有返回有效 JSON") from exc
    if not isinstance(content, dict):
        raise RuntimeError("本机模型 JSON 顶层必须是对象")
    if result.get("done_reason") == "length":
        raise ModelResponseTruncated("本机模型输出达到长度限制，JSON 不完整", {
            key: result.get(key) for key in ("prompt_eval_count", "eval_count", "total_duration")
        })
    content["_usage"] = {key: result.get(key) for key in ("prompt_eval_count", "eval_count", "total_duration")}
    return content


def _budget_file() -> Path:
    return Path(os.environ.get("PAPERTRAIL_LLM_BUDGET_FILE", ".local/p6-api-usage.json"))


def _assert_budget_ledger_allows_calls(data: dict[str, Any]) -> None:
    if data.get("schema_version") == 2 and data.get("model_calls_allowed") is not True:
        raise RuntimeError("Reconciled model budget ledger blocks model calls")
    if any(row.get("reservation_status") in {"pending", "uncertain"}
           for row in data.get("requests", [])):
        raise RuntimeError("A prior model request has unresolved usage; model calls blocked")


def _max_request_cost(prompt_chars: int) -> float:
    prompt_token_ceiling = prompt_chars * _MAX_TOKENS_PER_CHAR
    return (prompt_token_ceiling * _FLASH_PEAK_INPUT_PER_M
            + _MAX_OUTPUT_TOKENS * _FLASH_PEAK_OUTPUT_PER_M) / 1_000_000


def _reserve_usage(model: str, prompt_chars: int, reserved: float, cap: float) -> str:
    path = _budget_file()
    request_id = str(uuid.uuid4())
    with _BUDGET_LOCK:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"cap_usd": cap, "spent_upper_bound_usd": 0.0, "requests": []}
        _assert_budget_ledger_allows_calls(data)
        spent = float(data.get("spent_upper_bound_usd", 0.0))
        if spent + reserved > min(cap, float(data.get("cap_usd", cap))):
            from .trace import emit
            emit("budget_exceeded", budget_type="hosted_cost_usd", limit=cap)
            raise RuntimeError("Hosted model budget cap reached; request blocked before sending")
        row = {"request_id": request_id, "at": datetime.now(timezone.utc).isoformat(),
               "model": model, "prompt_chars": prompt_chars,
               "prompt_tokens": prompt_chars * _MAX_TOKENS_PER_CHAR,
               "completion_tokens": _MAX_OUTPUT_TOKENS,
               "cost_upper_bound_usd": reserved,
               "usage_basis": "conservative_peak_token_reserve",
               "reservation_status": "pending"}
        data["spent_upper_bound_usd"] = round(spent + reserved, 8)
        data.setdefault("requests", []).append(row)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return request_id


def _settle_usage(request_id: str, usage: dict[str, Any], reserved: float,
                  *, uncertain: bool = False) -> dict[str, Any]:
    path = _budget_file()
    with _BUDGET_LOCK:
        data = json.loads(path.read_text(encoding="utf-8"))
        row = next((item for item in data.get("requests", [])
                    if item.get("request_id") == request_id), None)
        if row is None or row.get("reservation_status") != "pending":
            raise RuntimeError("Model request reservation is missing or already settled")
        if uncertain:
            row["reservation_status"] = "uncertain"
            row["usage_basis"] = "conservative_peak_token_reserve_after_transport_error"
            path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            return {"prompt_eval_count": None, "eval_count": None,
                    "estimated_usd": reserved, "usage_basis": row["usage_basis"]}
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        if isinstance(prompt_tokens, int) and isinstance(completion_tokens, int):
            cost = (prompt_tokens * _FLASH_PEAK_INPUT_PER_M + completion_tokens * _FLASH_PEAK_OUTPUT_PER_M) / 1_000_000
        else:
            cost = reserved
        data["spent_upper_bound_usd"] = round(float(data["spent_upper_bound_usd"]) - reserved + cost, 8)
        row.update({"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                    "cost_upper_bound_usd": round(cost, 8), "usage_basis": "provider_response_usage",
                    "reservation_status": "settled"})
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return {"prompt_eval_count": prompt_tokens, "eval_count": completion_tokens,
                "estimated_usd": round(cost, 8), "usage_basis": "provider_response_usage"}


def _openai_compatible_json(model: str, system: str, prompt: str,
                            *, thinking: bool | None = None) -> dict[str, Any]:
    from .trace import emit
    system = system + "\nReturn a valid JSON object only."
    prompt_chars = len(system) + len(prompt)
    if prompt_chars > _MAX_PROMPT_CHARS:
        emit("budget_exceeded", budget_type="prompt_chars", limit=_MAX_PROMPT_CHARS)
        raise RuntimeError("Hosted prompt exceeds 2,400-character safety limit")
    reserved = _max_request_cost(prompt_chars)
    cap = min(_MAX_BUDGET_USD, float(os.environ.get("PAPERTRAIL_LLM_BUDGET_USD", _MAX_BUDGET_USD)))
    key_name = os.environ.get("PAPERTRAIL_OPENAI_API_KEY_ENV", "DEEPSEEK_API_KEY")
    api_key = os.environ.get(key_name)
    if not api_key:
        raise RuntimeError(f"Missing API key environment variable: {key_name}")
    base = os.environ.get("PAPERTRAIL_OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/")
    if base != "https://api.deepseek.com" or model != "deepseek-flash":
        raise RuntimeError("P6 budget profile only permits DeepSeek deepseek-flash at api.deepseek.com")
    payload = json.dumps({"model": model, "stream": False, "max_tokens": _MAX_OUTPUT_TOKENS,
                          "temperature": 0.0,
                          "response_format": {"type": "json_object"},
                          "messages": [{"role": "system", "content": system},
                                       {"role": "user", "content": prompt}],
                          **({"thinking": {"type": "disabled" if not thinking else "enabled"}}
                             if thinking is not None else {})}, ensure_ascii=False).encode()
    request = Request(base + "/chat/completions", data=payload,
                      headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}, method="POST")
    reservation_id = _reserve_usage(model, prompt_chars, reserved, cap)
    try:
        with urlopen(request, timeout=float(os.environ.get("PAPERTRAIL_LLM_TIMEOUT", "60"))) as response:
            result = json.loads(response.read())
    except HTTPError as exc:
        _settle_usage(reservation_id, {}, reserved, uncertain=True)
        try:
            error_body = json.loads(exc.read())
            detail = error_body.get("error", {}).get("message", "")
            if not isinstance(detail, str):
                detail = ""
            detail = detail.replace(api_key, "[redacted]")[:180]
        except (json.JSONDecodeError, AttributeError, TypeError):
            detail = ""
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(f"OpenAI-compatible model request failed: HTTP {exc.code}{suffix}") from None
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        _settle_usage(reservation_id, {}, reserved, uncertain=True)
        if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
            from .trace import emit
            emit("timeout", operation="model_request", provider="openai-compatible")
        raise RuntimeError(f"OpenAI-compatible model request failed: {type(exc).__name__}") from exc
    usage = result.get("usage", {})
    cost_data = _settle_usage(reservation_id, usage, reserved)
    try:
        choice = result["choices"][0]
        raw_content = choice["message"]["content"]
        if not isinstance(raw_content, str):
            raise TypeError("content is not text")
        content = json.loads(raw_content)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        reason = result.get("choices", [{}])[0].get("finish_reason", "unknown") if result.get("choices") else "no_choice"
        length = len(raw_content) if "raw_content" in locals() and isinstance(raw_content, str) else 0
        if reason == "length":
            raise ModelResponseTruncated(
                f"Hosted model did not return valid JSON (finish_reason={reason}, chars={length})", cost_data
            ) from exc
        raise RuntimeError(f"Hosted model did not return valid JSON (finish_reason={reason}, chars={length})") from exc
    if not isinstance(content, dict):
        raise RuntimeError("Hosted model JSON top-level must be an object")
    if choice.get("finish_reason") == "length":
        raise ModelResponseTruncated(
            f"Hosted model did not return valid JSON (finish_reason=length, chars={len(raw_content)})", cost_data
        )
    content["_usage"] = cost_data
    return content
