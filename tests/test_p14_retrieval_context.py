import json
import uuid

import pytest

from scripts import evaluate_p14_retrieval_context as runner
from scripts.evaluate_p14_retrieval_context import QUESTIONS_PATH, ROOT, _persistent_work_dir, run


def test_p14_targeted_retrieval_retains_persistent_artifacts_and_limits_claims():
    run_id = uuid.uuid4().hex
    work_dir = ROOT / ".tmp" / f"p14-retrieval-contract-{run_id}"
    report_path = ROOT / ".tmp" / f"p14-retrieval-report-{run_id}.json"
    report = run(report_path, work_dir=work_dir)

    assert report["status"] == "completed"
    assert report["synthetic_only"] is True
    assert report["model_calls"] == 0
    assert report["answer_correctness_evaluated"] is False
    assert report["abstention_correctness_evaluated"] is False
    assert report["persistent_work_dir"] == str(work_dir.relative_to(ROOT))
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
    assert report_path.is_file()
    assert (work_dir / "sources.yaml").is_file()
    assert (work_dir / "selection.jsonl").is_file()
    assert (work_dir / "retrieval-only.sqlite3").is_file()


def test_persistent_work_dir_rejects_outside_and_existing_paths_without_deleting():
    outside = ROOT / "reports" / f"p14-outside-{uuid.uuid4().hex}"
    with pytest.raises(ValueError, match="inside repository .tmp"):
        _persistent_work_dir(outside)
    assert not outside.exists()

    existing = ROOT / ".tmp" / f"p14-existing-{uuid.uuid4().hex}"
    existing.mkdir(parents=True)
    with pytest.raises(FileExistsError, match="unique, non-existing"):
        _persistent_work_dir(existing)
    assert existing.is_dir()


def test_omitting_work_dir_keeps_temporary_mode_contract(monkeypatch):
    run_id = uuid.uuid4().hex
    work_dir = ROOT / ".tmp" / f"p14-legacy-temp-contract-{run_id}"
    work_dir.mkdir(parents=True)
    report_path = ROOT / ".tmp" / f"p14-legacy-temp-report-{run_id}.json"
    events = []

    class RetainedTemporaryDirectory:
        def __enter__(self):
            events.append("entered")
            return str(work_dir)

        def __exit__(self, *_args):
            events.append("exited")
            return False

    monkeypatch.setattr(runner, "_load_inputs",
                        lambda: ({"documents": {}}, [], "a" * 64, "b" * 64))
    monkeypatch.setattr(runner, "_evaluate_in_directory",
                        lambda *_args: {"status": "completed", "synthetic_only": True, "model_calls": 0})
    monkeypatch.setattr(runner.tempfile, "TemporaryDirectory",
                        lambda **_kwargs: RetainedTemporaryDirectory())

    report = run(report_path)
    assert events == ["entered", "exited"]
    assert work_dir.is_dir()
    assert report["persistent_work_dir"] is None
    assert report_path.is_file()
