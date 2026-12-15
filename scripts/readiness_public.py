"""Public development only. Prepare labels separately from prediction."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import time

WORK = Path(".tmp/readiness")
DB = WORK / "public-development.sqlite3"
QUESTIONS = WORK / "questions.json"
LABELS = WORK / "local-labels.json"
MODES = ("bm25", "bge", "hybrid_bge", "hybrid_bge_dense_rerank")
MANIFEST = Path("evals/pt7-public-source-manifest-20261023.json")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, obj):
    with path.open("x", encoding="utf8") as f:
        json.dump(obj, f, indent=2)
        f.write("\n")


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def prepare():
    if hashlib.sha256(MANIFEST.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != "17a360878f723b4260f817c34c446a45dcf9b2b499519cc6c5c7f5d4b5cae819":
        raise ValueError("manifest drift")
    m = load(MANIFEST)
    gold = Path(m["gold_file"])
    if hashlib.sha256(gold.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != m["gold_sha256"]:
        raise ValueError("label drift")
    sources = {}
    for src in m["sources"]:
        p = Path(src["local_pdf"])
        if sha(p) != src["local_pdf_sha256"]:
            raise ValueError("source drift")
        sources[p.stem] = sha(p)
    rows = [json.loads(line) for line in gold.read_text(encoding="utf8").splitlines()]
    a, b, c = ("innovative-research-dissemination", "species-interaction-reporting",
               "analogue-science-games")
    extra = [
        ("When was the paper on analogue science games published?", "June 10, 2021",
         [(c, 1, "June 10, 2021")]),
        ("What are the titles of Rules 1 and 2 in innovative research dissemination?",
         "Get the basics right | Keep the right profile",
         [(a, 2, "Get the basics right"), (a, 4, "Keep the right profile")]),
        ("Compare Rule 1 in species interaction reporting and analogue science games.",
         "Everything is connected | Identify your topic",
         [(b, 2, "Everything is connected"), (c, 2, "Identify your topic")]),
        ("Subtract the publication year of analogue science games from that of species interaction reporting. Give the difference in years.",
         "1 year", [(b, 1, "August 11, 2022"), (c, 1, "June 10, 2021")])]
    for i, (q, answer, slots) in enumerate(extra, 7):
        rows.append(dict(id=f"DEV-{i}", question=q, abstain=False, expected_answer=answer,
                         evidence=[dict(sha256=sources[s], pdf_page=p, quote=t) for s, p, t in slots]))
    rows[-1].update(value=1, tolerance=0, unit="year")
    from scripts.evaluate_pt_public_bge_ablation import prepare_public_index
    prepare_public_index(WORK, ("pt7",))
    save(QUESTIONS, [{"id": r["id"], "question": r.pop("question")} for r in rows])
    save(LABELS, rows)


def predict():
    from papertrail.retrieval import retrieve
    os.environ["HF_HUB_OFFLINE"] = "1"
    if not DB.with_suffix(".bge.joblib").exists():
        from papertrail.semantic import build_bge_index
        build_bge_index(DB, DB.with_suffix(".bge.joblib"))
    results = {}
    for mode in MODES:
        results[mode] = {}
        for row in load(QUESTIONS):
            start = time.perf_counter()
            hits = retrieve(DB, row["question"], 10, source_type="original_pdf", mode=mode)
            results[mode][row["id"]] = dict(ms=round((time.perf_counter()-start)*1000, 2),
                                            hits=hits)
    save(WORK / "ranks.json", results)


def rank(slot, hits, chunk):
    from papertrail.gold import _normalize_excerpt as norm
    for i, h in enumerate(hits, 1):
        if (slot["sha256"], slot["pdf_page"]) == (h["sha256"], h["pdf_page"]):
            if not chunk or norm(slot["quote"]) in norm(h["text"]):
                return i
    return None


def metrics(groups):
    ranks = [v for g in groups for v in g]
    result = dict(slots=len(ranks), answerable=len(groups),
                  mrr10=round(statistics.mean(1/min(v or 11 for v in g)
                                              if any(g) else 0 for g in groups), 5))
    for k in (5, 10):
        result[f"recall{k}"] = round(sum(bool(v and v <= k) for v in ranks)/len(ranks), 5)
        result[f"full{k}"] = sum(all(v and v <= k for v in g) for g in groups)
    return result


def score():
    report = dict(scope="exposed_development_retrieval_only", external_calls=0,
                  manifest=sha(MANIFEST), questions=sha(QUESTIONS), labels=sha(LABELS), arms={})
    for mode, preds in load(WORK / "ranks.json").items():
        cases = []
        for r in load(LABELS):
            pred = preds[r["id"]]
            cases.append(dict(id=r["id"], ms=pred["ms"], status="success",
                              **{key: [rank(s, pred["hits"], key == "chunk") for s in r["evidence"]]
                                 for key in ("page", "chunk")}))
        ms = sorted(c["ms"] for c in cases)
        report["arms"][mode] = dict(cases=cases, p50=statistics.median(ms),
                                    p95=ms[math.ceil(len(ms)*.95)-1],
                                    **{k: metrics([c[k] for c in cases if c[k]])
                                       for k in ("page", "chunk")})
        print(mode, report["arms"][mode]["page"], report["arms"][mode]["chunk"])
    save(WORK / "retrieval.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["prepare", "predict", "score"])
    parser.add_argument("--run", default="readiness")
    args = parser.parse_args()
    if not args.run.isidentifier():
        parser.error("--run requires a simple identifier")
    WORK = Path(".tmp") / args.run
    DB = WORK / DB.name
    QUESTIONS = WORK / QUESTIONS.name
    LABELS = WORK / LABELS.name
    globals()[args.step]()
