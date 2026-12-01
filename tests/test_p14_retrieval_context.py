import json

from scripts.evaluate_p14_retrieval_context import QUESTIONS_PATH, ROOT, run


def test_p14_targeted_retrieval_keeps_source_context_without_claiming_answer_accuracy(tmp_path):
    report = run(tmp_path / "p14-retrieval-report.json")

    assert report["status"] == "completed"
    assert report["synthetic_only"] is True
    assert report["model_calls"] == 0
    assert report["answer_correctness_evaluated"] is False
    assert report["question_count"] == 2
    assert {row["case_id"] for row in report["cases"]} == {"P14-01", "P14-07"}
    assert {row["mode"] for row in report["cases"]} == {"bm25", "bm25_expanded"}
    assert all(row["target_rank"] is not None for row in report["cases"])
    assert all(row["target_page_numbers"] == [1] for row in report["cases"])
    assert all(row["target_context_sha256"] for row in report["cases"])
    assert all(row["context_complete"] for row in report["cases"])
    assert "答案正确" in report["sample_boundary"]
    assert report["question_sha256"] == __import__("hashlib").sha256(
        QUESTIONS_PATH.read_bytes()).hexdigest()
    manifest = json.loads((ROOT / "evals/p14-challenge-manifest-20261023.json").read_text())
    assert report["manifest_sha256"] == __import__("hashlib").sha256(
        (ROOT / "evals/p14-challenge-manifest-20261023.json").read_bytes()).hexdigest()
    assert report["corpus_pdf_sha256"] == manifest["documents"]
