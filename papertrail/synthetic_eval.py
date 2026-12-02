"""Safety contracts for an isolated synthetic-only PT3 evaluation runner."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable
from urllib.request import Request, urlopen

PROJECT_MODEL_CAP_USD = 0.75
MANIFEST_SHA256 = "ee55073797490edac7e7aec9ceaba7b3d43d0648e8364378bb47e6a363c32c47"
CONSERVATIVE_CNY_PER_USD = 7.5


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_frozen_inputs(root: Path, manifest_path: Path, gold_path: Path) -> dict[str, Any]:
    root = root.resolve()
    manifest_path = manifest_path.resolve()
    gold_path = gold_path.resolve()
    if root not in manifest_path.parents or root not in gold_path.parents:
        raise ValueError("frozen inputs must stay inside the project")
    manifest_bytes = manifest_path.read_bytes()
    manifest_hash = _sha256(manifest_bytes)
    if manifest_hash != MANIFEST_SHA256:
        raise ValueError("frozen manifest hash mismatch")
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    if manifest.get("source_type") != "synthetic_only" or manifest.get("cloud_evaluation_allowed") is not True:
        raise ValueError("evaluation inputs must be approved synthetic-only data")
    gold_bytes = gold_path.read_bytes()
    gold_hash = _sha256(gold_bytes)
    if manifest.get("gold_file") != gold_path.name or manifest.get("gold_sha256") != gold_hash:
        raise ValueError("frozen synthetic gold hash mismatch")
    count = sum(bool(line.strip()) for line in gold_bytes.splitlines())
    if count != manifest.get("question_count"):
        raise ValueError("frozen question count mismatch")
    sources_root = root / "evals/fixtures/pt3-synthetic"
    source_hashes = {}
    for name, expected in manifest.get("sources", {}).items():
        if Path(name).name != name or not name.lower().endswith(".pdf"):
            raise ValueError("manifest source must be a PDF basename")
        source_path = (sources_root / name).resolve()
        if sources_root.resolve() not in source_path.parents:
            raise ValueError("synthetic PDF path escaped fixture directory")
        actual = _sha256(source_path.read_bytes())
        if actual != expected:
            raise ValueError(f"frozen synthetic PDF hash mismatch: {name}")
        source_hashes[name] = actual
    if not source_hashes:
        raise ValueError("manifest has no frozen synthetic PDFs")
    return {"manifest_sha256": manifest_hash, "gold_sha256": gold_hash,
            "question_count": count, "source_sha256": source_hashes}


def build_model_payload(question: dict[str, Any], retrieved_chunks: list[dict[str, Any]]) -> dict[str, Any]:
    if question.get("source_type") != "synthetic_only":
        raise ValueError("question must be synthetic_only")
    if any(chunk.get("source_type") != "synthetic_only" for chunk in retrieved_chunks):
        raise ValueError("all retrieved chunks must be synthetic_only")
    if not isinstance(question.get("question"), str):
        raise ValueError("question text is required")
    evidence = []
    for chunk in retrieved_chunks:
        digest = chunk.get("sha256")
        page = chunk.get("page")
        if (not isinstance(chunk.get("text"), str) or not isinstance(digest, str)
                or len(digest) != 64 or not isinstance(page, int) or page < 1):
            raise ValueError("synthetic evidence metadata is invalid")
        evidence.append({"text": chunk["text"], "sha256": digest, "page": page})
    return {"question": question["question"], "evidence": evidence}


def validate_cap(cap_usd: float) -> float:
    cap = float(cap_usd)
    if not 0 < cap <= PROJECT_MODEL_CAP_USD:
        raise ValueError("cap must be positive and no greater than project $0.75 cap")
    return cap


def preflight_balance(balance_reader: Callable[[], float], cap_usd: float,
                      reserve_usd: float) -> dict[str, float | bool]:
    cap = validate_cap(cap_usd)
    reserve = float(reserve_usd)
    if reserve < 0 or reserve > cap:
        raise ValueError("reserve must be within cap")
    available = float(balance_reader())
    return {"cap_usd": cap, "reserve_usd": reserve,
            "available_usd": available, "can_run": available >= reserve}


def full_run_reserve(question_count: int, arm_count: int = 4,
                     calls_per_turn: int = 16) -> float:
    from .local_llm import _max_request_cost, _MAX_PROMPT_CHARS

    if min(question_count, arm_count, calls_per_turn) <= 0:
        raise ValueError("evaluation dimensions must be positive")
    return round(question_count * arm_count * calls_per_turn
                 * _max_request_cost(_MAX_PROMPT_CHARS), 8)


def read_deepseek_balance_usd(opener: Callable[..., Any] = urlopen) -> float:
    key_name = os.environ.get("PAPERTRAIL_OPENAI_API_KEY_ENV", "DEEPSEEK_API_KEY")
    api_key = os.environ.get(key_name)
    if not api_key:
        raise RuntimeError("provider credential unavailable")
    base = os.environ.get("PAPERTRAIL_OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/")
    if base != "https://api.deepseek.com":
        raise RuntimeError("balance preflight permits only api.deepseek.com")
    request = Request(base + "/user/balance", headers={"Authorization": f"Bearer {api_key}"})
    with opener(request, timeout=10) as response:
        data = json.loads(response.read())
    balances = data.get("balance_infos")
    if not isinstance(balances, list):
        raise RuntimeError("provider balance response invalid")
    cny = [float(row["total_balance"]) for row in balances
           if row.get("currency") == "CNY" and row.get("total_balance") is not None]
    if not cny:
        raise RuntimeError("provider CNY balance unavailable")
    return round(sum(cny) / CONSERVATIVE_CNY_PER_USD, 8)


def preflight_ledger(ledger_path: Path, cap_usd: float, reserve_usd: float) -> dict[str, Any]:
    cap = validate_cap(cap_usd)
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("local usage ledger unavailable or invalid") from exc
    if ledger.get("schema_version") != 2 or ledger.get("model_calls_allowed") is not True:
        reasons = ledger.get("block_reasons", [])
        raise RuntimeError("local usage ledger blocks calls" +
                           (": " + ",".join(str(x) for x in reasons) if reasons else ""))
    ledger_cap = float(ledger.get("cap_usd", 0))
    spent = float(ledger.get("spent_upper_bound_usd", float("inf")))
    if ledger_cap <= 0 or ledger_cap > cap or spent < 0 or spent + reserve_usd > ledger_cap:
        raise RuntimeError("full-run reserve exceeds reconciled ledger capacity")
    return {"ledger_status": ledger.get("status"), "ledger_cap_usd": ledger_cap,
            "spent_upper_bound_usd": spent, "remaining_usd": round(ledger_cap - spent, 8),
            "reserve_usd": reserve_usd}


def run_preflight(root: Path, manifest_path: Path, gold_path: Path, ledger_path: Path,
                  balance_reader: Callable[[], float], cap_usd: float = PROJECT_MODEL_CAP_USD
                  ) -> dict[str, Any]:
    inputs = verify_frozen_inputs(root, manifest_path, gold_path)
    reserve = full_run_reserve(inputs["question_count"])
    cap = validate_cap(cap_usd)
    result: dict[str, Any] = {"status": "blocked", "synthetic_only": True,
                              "model_calls": 0, "external_provider_requests": 0,
                              "cap_usd": cap, "full_run_peak_reserve_usd": reserve,
                              "frozen_inputs": inputs}
    block_reasons = []
    if reserve > cap:
        block_reasons.append("full_run_peak_reserve_exceeds_project_cap")
    try:
        ledger_data = json.loads(ledger_path.read_text(encoding="utf-8"))
        result["ledger_status"] = ledger_data.get("status", "unknown")
        result["ledger_model_calls_allowed"] = ledger_data.get("model_calls_allowed") is True
        result["ledger_block_reasons"] = ledger_data.get("block_reasons", [])
        if ledger_data.get("schema_version") != 2 or ledger_data.get("model_calls_allowed") is not True:
            block_reasons.append("local_usage_ledger_blocks_calls")
        elif reserve <= cap:
            result.update(preflight_ledger(ledger_path, cap, reserve))
    except RuntimeError as exc:
        block_reasons.append(str(exc))
    except (OSError, UnicodeError, json.JSONDecodeError):
        result["ledger_status"] = "unavailable_or_invalid"
        result["ledger_model_calls_allowed"] = False
        result["ledger_block_reasons"] = []
        block_reasons.append("local_usage_ledger_unavailable_or_invalid")
    if reserve <= cap and not block_reasons and "ledger_status" in result:
        if result["ledger_status"] == "unknown":
            block_reasons.append("local_usage_ledger_status_unknown")
    if block_reasons:
        result["block_reasons"] = block_reasons
        return result
    try:
        available = float(balance_reader())
    except Exception as exc:
        result["block_reasons"] = [f"provider_balance_unavailable:{type(exc).__name__}"]
        return result
    result["external_provider_requests"] = 1
    result["provider_available_usd"] = available
    if available < reserve:
        result["block_reasons"] = ["provider_balance_below_full_run_reserve"]
        return result
    result["status"] = "preflight_passed_no_inference_run"
    return result
