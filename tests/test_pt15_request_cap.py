from __future__ import annotations

import contextvars
import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest


def _fake_response():
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({"message": {"content": "{\"ok\":true}"}}).encode()

    return Response()


def test_run_request_cap_blocks_repeated_calls_before_transport(monkeypatch):
    import papertrail.local_llm as llm

    sent = []
    monkeypatch.setenv("PAPERTRAIL_LLM_PROVIDER", "ollama")
    monkeypatch.setattr(llm, "urlopen", lambda *_args, **_kwargs: (sent.append(True), _fake_response())[1])

    with llm.provider_request_budget(1) as budget:
        assert llm.chat_json("fake", "system", "first")["ok"]
        with pytest.raises(llm.ProviderRequestBudgetExceeded, match="blocked before sending"):
            llm.chat_json("fake", "system", "second")

    assert len(sent) == 1
    assert budget == {"max_provider_requests": 1, "reserved_requests": 1, "disable_retries": False}


def test_run_request_cap_is_atomic_under_concurrent_calls(monkeypatch):
    import papertrail.local_llm as llm

    sent = []
    sent_lock = threading.Lock()

    def fake_open(*_args, **_kwargs):
        with sent_lock:
            sent.append(True)
        return _fake_response()

    monkeypatch.setenv("PAPERTRAIL_LLM_PROVIDER", "ollama")
    monkeypatch.setattr(llm, "urlopen", fake_open)
    with llm.provider_request_budget(60) as budget:
        contexts = [contextvars.copy_context() for _ in range(100)]

        def call(context):
            try:
                return context.run(llm.chat_json, "fake", "system", "prompt")
            except llm.ProviderRequestBudgetExceeded:
                return None

        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(call, contexts))

    assert sum(result is not None for result in results) == 60
    assert len(sent) == 60
    assert budget["reserved_requests"] == 60


def test_reflect_second_provider_call_blocked_as_incomplete(monkeypatch):
    import papertrail.local_llm as llm
    from papertrail.qa import _reflect_evidence

    sent = []

    def fake_provider(_model, _system, _prompt):
        llm._reserve_turn_call("fake system", "fake prompt")
        sent.append(True)
        return {"ok": True}

    monkeypatch.setattr(llm, "chat_json", fake_provider)
    rows = [{"chunk_id": "child-1"}]
    calls = []

    def screen(_question, _rows, model):
        calls.append(model)
        llm.chat_json(model, "screen", "synthetic only")
        return {"relevant_ids": [0], "targeted_query": "second screen",
                "sufficient": False, "usage": {}}

    with llm.provider_request_budget(1) as budget:
        result = _reflect_evidence(
            "synthetic question", rows, "fake-model",
            lambda _query, _limit: [{"chunk_id": "child-2"}], 2,
            enabled=True, screen_fn=screen)

    assert sent == [True]
    assert len(calls) == 2
    assert result["screen"]["sufficient"] is False
    assert result["screen"]["reflect"]["outcome"] == "budget_blocked"
    assert result["screen"]["selected_chunk_ids"] == {"child-1"}
    assert budget["reserved_requests"] == 1


def test_disable_retries_stops_after_truncated_fake_provider_response(monkeypatch):
    import papertrail.qa as qa
    from papertrail.local_llm import ModelResponseTruncated, provider_request_budget

    sent = []

    def truncated(*_args, **_kwargs):
        sent.append(True)
        raise ModelResponseTruncated("synthetic truncated output")

    monkeypatch.setattr(qa, "chat_json", truncated)
    evidence = [{"quote": "synthetic evidence", "title": "Synthetic", "pdf_page": 1}]
    with provider_request_budget(5, disable_retries=True):
        with pytest.raises(ModelResponseTruncated):
            qa._synthesize_local("synthetic question", evidence, "fake-model")

    assert len(sent) == 1


def test_pt15_cap_report_preserves_reserve_actual_and_partial_states():
    from scripts.evaluate_pt15_public_four_arm_once import (
        _classify_arm, _classify_question_result, _classify_run, _positive_request_cap,
        _request_cap_reserve, _run_budget_report,
    )

    assert _positive_request_cap("60") == 60
    with pytest.raises(argparse.ArgumentTypeError):
        _positive_request_cap("0")
    assert _classify_arm([{"evaluation_state": "partial"}], 1) == "partial"
    assert _classify_arm([{"evaluation_state": "budget_blocked"}], 1) == "budget_blocked"
    assert _classify_arm([{"evaluation_state": "completed"}], 1) == "completed"
    assert _classify_arm([{"evaluation_state": "incomplete"}], 1) == "incomplete"
    assert _classify_question_result("complete", "generated_claims_reviewed") == "completed"
    assert _classify_question_result("refused", "abstained") == "completed"
    assert _classify_question_result("budget_blocked", "abstained") == "budget_blocked"
    assert _classify_question_result("partial", "generated_partial") == "partial"
    assert _classify_question_result("failed", "abstained") == "incomplete"
    assert _classify_run({"completed"}) == "completed"
    assert _classify_run({"budget_blocked", "incomplete"}) == "budget_blocked"
    assert _classify_run({"partial", "completed"}) == "partial"
    assert _classify_run({"completed"}, incomplete=True) == "incomplete"
    assert _request_cap_reserve(60, 1.5) == 0.36288
    assert _request_cap_reserve(None, 1.5) == 1.5
    summary = _run_budget_report(60, 60, 59, 0.36288, 0.271)
    assert summary == {
        "max_provider_requests": 60,
        "reserved_provider_requests": 60,
        "actual_provider_requests": 59,
        "peak_cost_reserve_usd": 0.36288,
        "actual_spend_usd": 0.271,
        "limit_reached": True,
    }


def test_pt15_cli_exposes_cap_and_retry_switch_without_loading_eval_data(monkeypatch, capsys):
    from scripts import evaluate_pt15_public_four_arm_once as runner

    monkeypatch.setattr(sys, "argv", ["evaluate_pt15_public_four_arm_once.py", "--help"])
    with pytest.raises(SystemExit) as caught:
        runner.main()
    assert caught.value.code == 0
    help_text = capsys.readouterr().out
    assert "--max-provider-requests" in help_text
    assert "--disable-retries" in help_text


def test_pt15_runtime_dependency_gate_blocks_before_balance_or_model(monkeypatch, tmp_path):
    from scripts import evaluate_pt15_public_four_arm_once as runner

    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({
        "schema_version": 2,
        "model_calls_allowed": True,
        "status": "reconciled",
        "unknown_cost_count": 0,
        "unresolved_request_count": 0,
        "cap_usd": 1.5,
        "spent_upper_bound_usd": 0.1,
    }), encoding="utf-8")

    def missing_fitz(module_name):
        if module_name == "fitz":
            raise ModuleNotFoundError("No module named 'fitz'", name="fitz")
        return object()

    monkeypatch.setattr(runner.importlib, "import_module", missing_fitz)
    monkeypatch.setattr(runner, "read_deepseek_balance_usd",
                        lambda: pytest.fail("balance lookup must not run after dependency failure"))
    with pytest.raises(RuntimeError, match="required runtime dependency unavailable: fitz"):
        runner._preflight(ledger, 0.2)


def test_pt15_request_error_report_adds_safe_missing_module_diagnostic():
    from scripts.evaluate_pt15_public_four_arm_once import _request_error_details

    error = ModuleNotFoundError("No module named 'fitz'", name="fitz")
    assert _request_error_details(error) == {
        "error_type": "ModuleNotFoundError", "error_module": "fitz"}
    assert _request_error_details(ValueError("synthetic")) == {
        "error_type": "ValueError", "error_module": None}


def test_pt15_qa_diagnostics_keep_counts_without_question_or_answer_text():
    from scripts.evaluate_pt15_public_four_arm_once import _safe_qa_diagnostics

    result = {"usage": {"_diagnostics": {
        "retrieved_pages": 4, "screen_selected_pages": 2, "evidence_pages": 2,
        "reviewed_claims": 3, "rejected_claims": 1, "unsupported_claims": 1,
        "coverage_complete": False, "generation_retry_used": True,
        "coverage_gaps": ["private gap text"],
        "coverage_requirements": ["private requirement text"],
        "subquestions": ["private question text"],
        "refusal_stage": "coverage_partial",
        "reflect": {"outcome": "insufficient", "raw": "private model text"},
        "planning_error": None, "synthesis_error": "private exception text",
    }}}

    diagnostics = _safe_qa_diagnostics(result)

    assert diagnostics == {
        "retrieved_pages": 4, "screen_selected_pages": 2, "evidence_pages": 2,
        "reviewed_claims": 3, "rejected_claims": 1, "unsupported_claims": 1,
        "coverage_complete": False, "generation_retry_used": True,
        "refusal_stage": "coverage_partial", "reflect_outcome": "insufficient",
        "coverage_gaps_count": 1, "coverage_requirements_count": 1,
        "subquestions_count": 1, "planning_error_present": False,
        "synthesis_error_present": True,
    }
    serialized = json.dumps(diagnostics)
    assert "private" not in serialized


def test_pt15_qa_diagnostics_ignore_invalid_values():
    from scripts.evaluate_pt15_public_four_arm_once import _safe_qa_diagnostics

    assert _safe_qa_diagnostics({"usage": {"_diagnostics": {
        "retrieved_pages": True, "coverage_complete": 1,
        "refusal_stage": ["untrusted text"], "reflect": {"outcome": {"raw": "text"}},
        "coverage_gaps": "not a list", "planning_error": None,
        "synthesis_error": "private error",
    }}}) == {"planning_error_present": False, "synthesis_error_present": True}


def test_pt15_local_answer_artifact_keeps_text_but_excludes_question_gold_and_source_text(tmp_path):
    from scripts.evaluate_pt15_public_four_arm_once import (
        _append_local_answer, _local_answer_record,
    )

    result = {
        "status": "generated_claims_reviewed",
        "completion_state": "complete",
        "answer": "A generated synthetic answer.",
        "question": "private question text",
        "gold": "private gold text",
        "claims": [{
            "text": "A generated claim.",
            "support_evidence": [{"sha256": "a" * 64, "pdf_page": 7,
                                  "quote": "private source quote", "path": "private.pdf"}],
        }],
    }

    record = _local_answer_record("PT7-01", "纯向量", result)
    path = tmp_path / "answers-local.jsonl"
    digest = _append_local_answer(path, record)
    saved = json.loads(path.read_text(encoding="utf-8"))
    serialized = json.dumps(saved, ensure_ascii=False)

    assert len(digest) == 64
    assert saved["answer"] == "A generated synthetic answer."
    assert saved["claims"] == [{"text": "A generated claim.",
                                "citations": [{"sha256": "a" * 64, "pdf_page": 7}]}]
    assert "private question text" not in serialized
    assert "private gold text" not in serialized
    assert "private source quote" not in serialized
    assert "private.pdf" not in serialized


def test_pt15_resume_cli_requires_source_and_new_output(monkeypatch, tmp_path):
    from scripts import evaluate_pt15_public_four_arm_once as runner

    monkeypatch.setattr(sys, "argv", ["runner", "--execute", "--resume", "--output",
                                      str(tmp_path / "new.json")])
    with pytest.raises(ValueError, match="--resume and --resume-from"):
        runner.main()


def test_pt15_arm_selection_defaults_to_four_and_accepts_two_arm_run():
    from scripts.evaluate_pt15_public_four_arm_once import ARMS, _select_arms

    assert list(_select_arms(None)) == list(ARMS)
    selected = _select_arms(["纯向量", "BM25+BGE+RRF"])
    assert list(selected) == ["纯向量", "BM25+BGE+RRF"]
    assert selected == {name: ARMS[name] for name in selected}
    with pytest.raises(ValueError, match="duplicates"):
        _select_arms(["纯向量", "纯向量"])


def test_pt15_selected_run_status_ignores_unselected_arms_and_duplicate_states():
    from scripts.evaluate_pt15_public_four_arm_once import _selected_run_status

    results = {"纯向量": {"status": "partial"},
               "BM25+BGE+RRF": {"status": "partial"},
               "完整Reflect": {"status": "budget_blocked"}}

    assert _selected_run_status(results, ["纯向量", "BM25+BGE+RRF"]) == "partial"
    assert _selected_run_status(results, ["纯向量"]) == "partial"
    assert _selected_run_status(results, ["Rerank"]) == "incomplete"


def test_pt15_resume_preserves_attempted_rows_and_only_pending_suffix():
    from scripts.evaluate_pt15_public_four_arm_once import (
        _resume_pending_items, _resume_rows_and_pending,
    )

    items = [{"id": f"Q{i}"} for i in range(4)]
    prior = [{"id": "Q0", "status": "generated_partial", "request_count": 3},
             {"id": "Q1", "status": "abstained", "request_count": 2}]
    assert _resume_pending_items(items, prior) == items[2:]
    assert _resume_pending_items(items, items) == []
    with pytest.raises(RuntimeError, match="unique prefix"):
        _resume_pending_items(items, [prior[1]])
    with pytest.raises(RuntimeError, match="unresolved"):
        _resume_pending_items(items, [{"id": "Q0", "status": "request_error",
                                       "request_count": 0, "unresolved_usage": True}])


def test_pt15_resume_retries_only_final_zero_request_budget_blocked_row():
    from scripts.evaluate_pt15_public_four_arm_once import _resume_rows_and_pending

    items = [{"id": f"Q{i}"} for i in range(4)]
    prior = [{"id": f"Q{i}", "status": "generated_partial", "request_count": 2}
             for i in range(3)]
    prior.append({"id": "Q3", "status": "abstained",
                  "completion_state": "budget_blocked", "request_count": 0,
                  "unresolved_usage": False})

    preserved, pending = _resume_rows_and_pending(items, prior)

    assert preserved == prior[:-1]
    assert pending == items[3:]


def test_pt15_resume_rejects_nonterminal_zero_request_budget_blocked_row():
    from scripts.evaluate_pt15_public_four_arm_once import _resume_rows_and_pending

    items = [{"id": f"Q{i}"} for i in range(3)]
    prior = [{"id": "Q0", "completion_state": "budget_blocked", "request_count": 0},
             {"id": "Q1", "status": "generated_partial", "request_count": 2}]

    with pytest.raises(RuntimeError, match="final resume row"):
        _resume_rows_and_pending(items, prior)
