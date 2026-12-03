import json

import pytest

from papertrail.local_llm import ModelResponseTruncated, chat_json


def test_local_chat_client_uses_ollama_json_api_with_injected_transport(monkeypatch):
    import papertrail.local_llm as llm
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({"message": {"content": "{\"ok\":true}"},
                               "prompt_eval_count": 4, "eval_count": 2}).encode()

    def mock_open(request, timeout):
        seen["url"] = request.full_url
        seen["payload"] = json.loads(request.data)
        seen["timeout"] = timeout
        return Response()

    monkeypatch.setenv("PAPERTRAIL_OLLAMA_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("PAPERTRAIL_LLM_TIMEOUT", "9")
    monkeypatch.setattr(llm, "urlopen", mock_open)
    result = chat_json("local-test-model", "system", "prompt")
    assert result["ok"] is True
    assert result["_usage"]["eval_count"] == 2
    assert seen["url"] == "http://127.0.0.1:11434/api/chat"
    assert seen["timeout"] == 9
    assert seen["payload"]["model"] == "local-test-model"
    assert seen["payload"]["format"] == "json"


def test_timeout_and_budget_guards_emit_trace_without_network(tmp_path, monkeypatch):
    import json
    import papertrail.local_llm as llm
    from papertrail.local_llm import model_turn_budget

    target = tmp_path / "trace.jsonl"
    monkeypatch.setenv("PAPERTRAIL_TRACE_JSONL", str(target))
    monkeypatch.setattr(llm, "urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(RuntimeError):
        llm.chat_json("synthetic-model", "system", "prompt")
    with model_turn_budget() as budget:
        budget["calls"] = budget["max_calls"]
        with pytest.raises(RuntimeError):
            llm._reserve_turn_call("system", "prompt")
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert [row["event_name"] for row in rows] == ["timeout", "budget_exceeded"]
    from papertrail.run_manifest import validate_trace_event
    assert all(validate_trace_event(row) == [] for row in rows)


def test_ollama_json_contract_with_injected_transport(monkeypatch):
    import papertrail.local_llm as llm
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self):
            return json.dumps({"message": {"content": "{\"ok\":true}"},
                               "prompt_eval_count": 7, "eval_count": 3}).encode()

    def mock_open(request, timeout):
        seen["url"] = request.full_url
        seen["timeout"] = timeout
        seen["payload"] = json.loads(request.data)
        return Response()

    monkeypatch.delenv("PAPERTRAIL_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("PAPERTRAIL_OLLAMA_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("PAPERTRAIL_LLM_TIMEOUT", "9")
    monkeypatch.setattr(llm, "urlopen", mock_open)
    result = chat_json("fixture-model", "system", "prompt")
    assert result["ok"] is True
    assert result["_usage"]["prompt_eval_count"] == 7
    assert seen["url"] == "http://127.0.0.1:11434/api/chat"
    assert seen["timeout"] == 9
    assert seen["payload"]["model"] == "fixture-model"
    assert seen["payload"]["format"] == "json"
    assert seen["payload"]["stream"] is False


def test_openai_compatible_client_enforces_model_budget_and_redacts_key(tmp_path, monkeypatch):
    seen = {}
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self):
            return json.dumps({"choices": [{"message": {"content": "{\"ok\":true}"}}],
                               "usage": {"prompt_tokens": 100, "completion_tokens": 20}}).encode()

    ledger = tmp_path / "budget.json"
    monkeypatch.setenv("PAPERTRAIL_LLM_PROVIDER", "openai-compatible")
    monkeypatch.setenv("PAPERTRAIL_OPENAI_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("PAPERTRAIL_OPENAI_API_KEY_ENV", "TEST_DEEPSEEK_KEY")
    monkeypatch.setenv("TEST_DEEPSEEK_KEY", "secret-test-key")
    monkeypatch.setenv("PAPERTRAIL_LLM_BUDGET_FILE", str(ledger))
    monkeypatch.setenv("PAPERTRAIL_LLM_BUDGET_USD", "1.50")
    import papertrail.local_llm as llm
    def mock_open(request, timeout):
        seen["url"] = request.full_url
        seen["authorization"] = request.get_header("Authorization")
        seen["payload"] = json.loads(request.data)
        return Response()

    monkeypatch.setattr(llm, "urlopen", mock_open)
    result = chat_json("deepseek-flash", "system", "prompt")
    assert result["ok"] is True
    assert result["_usage"]["prompt_eval_count"] == 100
    assert seen["url"] == "https://api.deepseek.com/chat/completions"
    assert seen["authorization"] == "Bearer secret-test-key"
    assert seen["payload"]["max_tokens"] == 800
    assert seen["payload"]["temperature"] == 0.0
    assert "secret-test-key" not in ledger.read_text(encoding="utf-8")
    ledger.write_text('{"spent_upper_bound_usd": 1.4999, "requests": []}', encoding="utf-8")
    seen.clear()
    import pytest
    with pytest.raises(RuntimeError, match="budget cap"):
        chat_json("deepseek-flash", "system", "prompt")
    assert not seen


def test_openai_compatible_client_marks_length_limited_json_and_records_usage(tmp_path, monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self):
            return json.dumps({
                "choices": [{"finish_reason": "length", "message": {"content": "{\\\"claims\\\":"}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 800},
            }).encode()

    ledger = tmp_path / "budget.json"
    monkeypatch.setenv("PAPERTRAIL_LLM_PROVIDER", "openai-compatible")
    monkeypatch.setenv("PAPERTRAIL_OPENAI_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("PAPERTRAIL_OPENAI_API_KEY_ENV", "TEST_DEEPSEEK_KEY")
    monkeypatch.setenv("TEST_DEEPSEEK_KEY", "test-key")
    monkeypatch.setenv("PAPERTRAIL_LLM_BUDGET_FILE", str(ledger))
    monkeypatch.setenv("PAPERTRAIL_LLM_BUDGET_USD", "0.50")
    import papertrail.local_llm as llm
    monkeypatch.setattr(llm, "urlopen", lambda *_args, **_kwargs: Response())

    import pytest
    with pytest.raises(ModelResponseTruncated, match="finish_reason=length") as caught:
        chat_json("deepseek-flash", "system", "prompt")

    assert caught.value.usage["prompt_eval_count"] == 120
    assert json.loads(ledger.read_text(encoding="utf-8"))["requests"][0]["completion_tokens"] == 800


def test_transport_error_keeps_peak_reserve_and_blocks_replay(tmp_path, monkeypatch):
    from urllib.error import URLError

    ledger = tmp_path / "budget.json"
    monkeypatch.setenv("PAPERTRAIL_LLM_PROVIDER", "openai-compatible")
    monkeypatch.setenv("PAPERTRAIL_OPENAI_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("PAPERTRAIL_OPENAI_API_KEY_ENV", "TEST_DEEPSEEK_KEY")
    monkeypatch.setenv("TEST_DEEPSEEK_KEY", "test-key")
    monkeypatch.setenv("PAPERTRAIL_LLM_BUDGET_FILE", str(ledger))
    monkeypatch.setenv("PAPERTRAIL_LLM_BUDGET_USD", "1.50")
    import papertrail.local_llm as llm
    calls = []

    def fail_transport(*_args, **_kwargs):
        calls.append(True)
        raise URLError("connection reset")

    monkeypatch.setattr(llm, "urlopen", fail_transport)
    with pytest.raises(RuntimeError, match="URLError"):
        chat_json("deepseek-flash", "system", "prompt")
    data = json.loads(ledger.read_text(encoding="utf-8"))
    assert data["requests"][0]["reservation_status"] == "uncertain"
    assert data["spent_upper_bound_usd"] == data["requests"][0]["cost_upper_bound_usd"]
    with pytest.raises(RuntimeError, match="unresolved usage"):
        chat_json("deepseek-flash", "system", "prompt")
    assert len(calls) == 1


def test_one_qa_turn_blocks_model_call_17_before_network(monkeypatch):
    import pytest
    import papertrail.local_llm as llm

    monkeypatch.setenv("PAPERTRAIL_LLM_PROVIDER", "ollama")
    with llm.model_turn_budget() as budget:
        for _ in range(16):
            llm._reserve_turn_call("system", "prompt")
        with pytest.raises(RuntimeError, match="QA turn model-call budget"):
            llm._reserve_turn_call("system", "prompt")
    assert budget["calls"] == 16


def test_one_hosted_qa_turn_reserves_peak_cost_before_call(monkeypatch):
    import pytest
    import papertrail.local_llm as llm

    monkeypatch.setenv("PAPERTRAIL_LLM_PROVIDER", "openai-compatible")
    with llm.model_turn_budget() as budget:
        while True:
            calls_before = budget["calls"]
            reserved_before = budget["reserved_usd"]
            try:
                llm._reserve_turn_call("s" * 100, "p" * 2_200)
            except RuntimeError as exc:
                assert "QA turn model-cost budget" in str(exc)
                assert budget["calls"] == calls_before
                assert budget["reserved_usd"] == reserved_before
                break
            assert budget["reserved_usd"] <= 0.05
    assert budget["reserved_usd"] <= 0.05
