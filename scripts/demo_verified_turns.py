"""Offline synthetic calibration. Run from repo root with python -m scripts.demo_verified_turns."""
import hashlib
import json
import tempfile
from pathlib import Path

import pymupdf as fitz
import yaml

from papertrail.qa import ask, _validate_quote
from papertrail.s1_index import index_selection, search

CASES = {"topic": "Zebracal", "versions": [42, 73], "missing": "Unindexedomega"}


def publish(root, value):
    source = root / "sample.pdf"
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((50, 60), "Synthetic calibration", fontsize=16)
        page.insert_text((50, 110), f"{CASES['topic']} measured exactly {value} units under controlled conditions.")
        source.write_bytes(doc.tobytes(no_new_id=True))
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = root / "sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "demo", "path": str(root)}]}), encoding="utf8")
    selection = root / "selection.jsonl"
    selection.write_text(json.dumps({"root_id": "demo", "file_name": source.name,
                                    "relative_path": source.name, "sha256": digest,
                                    "kind": "pdf", "source_type": "original_pdf"}), encoding="utf8")
    index_selection(root / "demo.db", config, selection, reconcile=True)
    return digest


def run(root):
    database = root / "demo.db"
    turns = []
    cid = None
    previous = None
    for value in CASES["versions"]:
        digest = publish(root, value)
        hits = search(database, CASES["topic"], limit=5)
        question = "And its measurement?" if cid else "What did Zebracal measure?"
        result = ask(database, question, cid, generate=False)
        candidates = result["retrieval_trace"]["candidate_chunk_ids"][:5]
        targets = {h["chunk_id"] for h in hits if h["sha256"] == digest and h["pdf_page"] == 1}
        rank = next((i for i, chunk in enumerate(candidates, 1) if chunk in targets), None)
        cid = result["conversation_id"]
        evidence = result["claims"][0]["evidence"] if result["claims"] else None
        valid = bool(evidence and evidence["sha256"] == digest and evidence["pdf_page"] == 1 and
                     _validate_quote(evidence["path"], digest, 1, evidence["quote"], {}))
        supported = valid and f"measured exactly {value} units" in evidence["quote"]
        stale_rejected = previous is None or not _validate_quote(
            previous["path"], previous["sha256"], 1, previous["quote"], {})
        turns.append(dict(rank=rank, citation_valid=valid, exact_fact_supported=supported,
                          stale_rejected=stale_rejected, followup=bool(result["context_query"]),
                          status=result["status"], sha256=digest))
        previous = evidence
    missing = ask(database, CASES["missing"], generate=False)
    return dict(synthetic_only=True, model_calls=0, turns=turns,
                recall_at_5=sum(bool(t["rank"]) for t in turns) / len(turns),
                mrr_at_5=sum(1 / t["rank"] if t["rank"] else 0 for t in turns) / len(turns),
                refused=missing["status"] == "abstained" and not missing["claims"],
                semantic_accuracy=None)


if __name__ == "__main__":
    print(json.dumps(run(Path(tempfile.mkdtemp(prefix="pt-demo-"))), indent=2))
