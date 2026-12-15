"""Verify the frozen continuation without reading answer text or reference labels elsewhere."""
from collections import Counter
import hashlib
import json
from pathlib import Path


def score(prior, report):
    data = json.loads(report.read_bytes())
    before = json.loads(prior.read_bytes())
    if data["continued_from_sha256"] != hashlib.sha256(prior.read_bytes()).hexdigest():
        raise ValueError("continuation source changed")
    if data["continuation_plan_sha256"] != "22700eefcbcb40b143a8f55288d1db2c95a633061598eab718a6cdf4f977e64e":
        raise ValueError("unexpected run plan")
    if len(before["arms"]) != 4 or set(data["arms"]) != set(before["arms"]):
        raise ValueError("arm mismatch")
    cohort = [r["id"] for r in next(iter(before["arms"].values()))["question_results"]]
    arms = {}
    new = []
    for name, old in before["arms"].items():
        rows = data["arms"][name]["question_results"]
        if [r["id"] for r in rows] != cohort or len(rows) != 15:
            raise ValueError("incomplete or changed cohort")
        prefix = old["question_results"]
        if rows[:len(prefix)] != prefix or len({r["id"] for r in rows}) != len(rows):
            raise ValueError("overwritten or duplicate attempt")
        extra = rows[len(prefix):]
        if extra and not name.endswith("Reflect"):
            raise ValueError("unexpected continuation")
        new.extend(extra)
        completed = [r for r in rows if r["evaluation_state"] == "completed"]
        answers = [r for r in completed if not r["expected_refusal"]]
        refusals = [r for r in completed if r["expected_refusal"]]
        arms[name] = dict(attempted=len(rows), states=dict(Counter(r["evaluation_state"] for r in rows)),
                          answerable_completed=len(answers), refused_expected_completed=len(refusals),
                          correct_refusals=sum(bool(r["correct_refusal"]) for r in refusals),
                          model_complete=sum(r["model_reported_complete"] is True for r in answers),
                          cited_expected_page=sum(bool(r["expected_page_cited"]) for r in answers),
                          semantic_accuracy=None)
    requests = sum(r["request_count"] for r in new)
    cost = round(sum(r["cost_upper_bound_usd"] for r in new), 8)
    if not (requests == data["continuation_inference_requests"] <= 64 and
            abs(cost - data["continuation_actual_spend_usd"]) < 1e-7 and cost <= 0.387072):
        raise ValueError("usage mismatch")
    return dict(report_sha256=hashlib.sha256(report.read_bytes()).hexdigest(),
                prior_sha256=data["continued_from_sha256"], plan_sha256=data["continuation_plan_sha256"],
                arms=arms, added=len(new), requests=requests, cost_usd=cost,
                new_states=dict(Counter(r["evaluation_state"] for r in new)),
                prompt_tokens=sum(r["prompt_tokens"] for r in new),
                completion_tokens=sum(r["completion_tokens"] for r in new),
                new_latency_ms=[r["latency_ms"] for r in new])


if __name__ == "__main__":
    print(json.dumps(score(Path("reports/pt15-public-four-arm-resume-local-answers-2026-12-11.json"),
                           Path("reports/upgrade-evaluation/pt15-tail-20261215.json")), indent=2))
