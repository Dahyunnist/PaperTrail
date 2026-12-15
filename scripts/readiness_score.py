"""Local mechanical checks only. No provider access."""
import re
from collections import Counter
from scripts.readiness_public import LABELS, WORK, load, save, sha
from pathlib import Path


def checks(row, label):
    claims = row.get("claims", [])
    text = " ".join(c["text"] for c in claims).casefold()
    refs = {(s["sha256"], s["pdf_page"]) for c in claims for s in c["citations"]}
    wanted = {(s["sha256"], s["pdf_page"]) for s in label["evidence"]}
    valid = row["state"] in {"success", "abstain"}
    facts = None
    if valid and not label["abstain"]:
        facts = all(x.strip().casefold() in text for x in label["expected_answer"].split("|"))
        if "value" in label:
            numbers = re.findall(r"(?<![\w.])([-+]?\d+(?:\.\d+)?)\s+" +
                                 re.escape(label["unit"]) + r"s?\b", text)
            facts = len(numbers) == 1 and abs(float(numbers[0])-label["value"]) <= label["tolerance"]
    return dict(expected_refusal=label["abstain"], strict_literal_match=facts,
                correct_refusal=(row["state"] == "abstain" and not claims)
                if label["abstain"] and valid else None,
                citation_count=len(refs), target_pages=len(wanted), cited_pages=len(wanted & refs),
                all_target_pages=bool(wanted) and wanted <= refs, human_review="not_reviewed")


def score():
    labels = {r["id"]: r for r in load(LABELS)}
    report = load(WORK / "gate.json")
    if sha(LABELS) != report["labels"]:
        raise ValueError("label drift")
    cases = []
    for arm in report["arms"]:
        for qid in report["ids"]:
            path = WORK / f"{arm}-{qid}.json"
            row = load(path) if path.exists() else dict(state="not_run")
            if path.exists() and (row["question_id"], row["arm"]) != (qid, arm):
                raise ValueError("prediction mismatch")
            case = {k: row[k] for k in ("state", "ms", "requests", "input_tokens", "output_tokens",
                                        "cost_upper_usd", "diagnostics", "status", "completion_state",
                                        "exception") if k in row}
            cases.append(dict(id=qid, arm=arm, **case, **checks(row, labels[qid])))
    report.pop("provider_balance_usd", None)
    report["preflight"] = {k: report.pop(k) for k in
                           ("status", "inference_calls", "checked_at_utc", "models_ok")}
    report["inference_calls"] = sum(c.get("requests", 0) for c in cases)
    report["cost_upper_usd"] = round(sum(c.get("cost_upper_usd", 0) for c in cases), 9)
    report["status"] = ("partial" if any(c["state"] not in ("success", "abstain")
                                         for c in cases) else "completed")
    report.update(cases=cases, counts=dict(Counter(r["state"] for r in cases)),
                  answer_accuracy=None, scope="exposed_development", scorer=sha(Path(__file__)))
    save(Path("reports/resume-readiness/paired.json"), report)


if __name__ == "__main__":
    score()
