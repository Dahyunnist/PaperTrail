"""One frozen public development batch. No retries and no resumption."""
import argparse
import math
import os
from pathlib import Path
import time
import uuid

from scripts.readiness_public import DB, WORK, QUESTIONS, load, save, sha
from scripts.evaluate_pt15_public_four_arm_once import (
    _ledger_snapshot, _preflight, _local_answer_record, _safe_qa_diagnostics)
from papertrail.local_llm import (
    _max_request_cost, provider_request_budget, _assert_budget_ledger_allows_calls)

ARMS = {"bge": ("bge", False), "fusion": ("hybrid_bge", False),
        "dense": ("hybrid_bge_dense_rerank", False),
        "reflect": ("hybrid_bge_dense_rerank", True)}
CAP = 4
IDS = [f"PT7-{i:02}" for i in range(1, 7)]


def state(result):
    return {"complete": "success", "partial": "partial", "refused": "abstain",
            "budget_blocked": "budget_blocked"}.get(result.get("completion_state"), "error")


def run(project):
    from dotenv import load_dotenv
    from papertrail.qa import ask
    ledger = project / ".local/pt-master-usage-rebuilt-v5-20261203.json"
    load_dotenv(project / ".env", override=False)
    os.environ.update(PAPERTRAIL_LLM_PROVIDER="openai-compatible",
                      PAPERTRAIL_LLM_MODEL="deepseek-flash", HF_HUB_OFFLINE="1",
                      PAPERTRAIL_LLM_BUDGET_FILE=str(ledger.resolve()),
                      PAPERTRAIL_LLM_BUDGET_USD=str(min(1.50, float(load(ledger)["cap_usd"]))))
    frozen = {QUESTIONS: "649461b0d1303363218364ed1677a873c59a62984086d57557199d96f586be4b",
              DB: "3748de695549d00ea5450421b7dcacea58105d9e1f58d488680acd23c316e418",
              DB.with_suffix(".bge.joblib"): "30035c108c4a61333885d0ec9409e372a28f5c82ce8d9e851ee9b9a503fcbfa6"}
    if any(sha(path) != digest for path, digest in frozen.items()):
        raise RuntimeError("input drift")
    if (WORK / "gate.json").exists() or any(WORK.glob("*-PT7-*.json")):
        raise RuntimeError("batch already attempted")
    limit = len(IDS)*len(ARMS)*CAP
    reserve = limit*_max_request_cost(2400)
    if not 0 < reserve <= 0.58060801:
        raise RuntimeError("reserve out of scope")
    _assert_budget_ledger_allows_calls(load(ledger))
    gate = _preflight(ledger, reserve)
    if not math.isfinite(gate["provider_balance_usd"]) or gate["provider_balance_usd"] < reserve:
        raise RuntimeError("insufficient balance")
    save(WORK / "gate.json", dict(**gate, ids=IDS, arms=ARMS, request_cap=limit,
         model="deepseek-flash", retries=False, runner=sha(Path(__file__)),
         inputs={p.name: h for p, h in frozen.items()},
         labels="1e24ad54e66da7159bade793ee2513903c8c73ed95cc10034e3d836fc7863df4"))
    print("balance and ledger passed", flush=True)
    for q in load(QUESTIONS)[:6]:
        for arm, (mode, reflect) in ARMS.items():
            before = _ledger_snapshot(ledger)
            start = time.perf_counter()
            with provider_request_budget(CAP, disable_retries=True):
                try:
                    result = ask(DB, q["question"], conversation_id=str(uuid.uuid4()),
                                 mode=mode, limit=5, generate=True, reflect_enabled=reflect)
                    row = _local_answer_record(q["id"], arm, result)
                    row.update(state=state(result), diagnostics=_safe_qa_diagnostics(result))
                except Exception as exc:
                    row = dict(question_id=q["id"], arm=arm, state="error",
                               exception=type(exc).__name__)
            after = _ledger_snapshot(ledger)
            row.update(ms=round((time.perf_counter()-start)*1000), requests=after[0]-before[0],
                       cost_upper_usd=round(after[1]-before[1], 9),
                       input_tokens=after[2]-before[2], output_tokens=after[3]-before[3])
            save(WORK / f"{arm}-{q['id']}.json", row)
            print(q["id"], arm, row["state"], row["requests"], flush=True)
            _assert_budget_ledger_allows_calls(load(ledger))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--approved-project", type=Path, required=True)
    run(parser.parse_args().approved_project)
