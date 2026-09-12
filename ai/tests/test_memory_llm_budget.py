"""Memory-pipeline LLM budget: a reasoning model must not look like "nothing to say".

Regression coverage for the 2026-09-10 finding: the live model spends
1000-1700 completion tokens on its chain-of-thought before writing anything,
so a 1024 cap came back finish_reason="length" with EMPTY content. Every
memory caller reads "" as "there was nothing to do", which silently starved
the compiled-memory sections (facts/longterm/today/week were never written)
and dropped whole extraction windows.

These tests pin the two halves of the fix:
  1. adapter.generate_text() honors its timeout and retries a truncated empty
     reply once at a relaxed budget instead of returning "" forever;
  2. the memory modules ask for a budget at or above the measured floor.
"""

from types import SimpleNamespace

import pytest

from app.models.http_adapters import OpenAILLMAdapter


def _fake_adapter_client(create):
    """Wrap a create(**kwargs) callable as the OpenAI SDK client shape."""
    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )


def _fake_completion(content="", finish_reason="stop"):
    message = SimpleNamespace(content=content, reasoning_content=None, tool_calls=[])
    usage = SimpleNamespace(
        prompt_tokens=10, completion_tokens=5, total_tokens=15,
        prompt_tokens_details=None,
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)],
        usage=usage,
        model="deepseek-v4-flash",
    )


def _make_adapter(create):
    adapter = object.__new__(OpenAILLMAdapter)
    adapter._model = "deepseek-v4-flash"
    adapter._max_tool_rounds = 5
    adapter._temperature = 0.3
    adapter._vision_enabled = False
    adapter._client = _fake_adapter_client(create)
    return adapter


# ── adapter.generate_text: truncation retry + timeout forwarding ──────────

def test_truncated_empty_reply_is_retried_at_a_relaxed_budget():
    """finish_reason=length + empty content → one retry, then real content."""
    calls: list[dict] = []

    def create(**kw):
        calls.append(kw)
        if len(calls) == 1:
            return _fake_completion(content="", finish_reason="length")
        return _fake_completion(content="用户是软件开发人员。", finish_reason="stop")

    result = _make_adapter(create).generate_text(
        system="digest", user="facts", max_tokens=1024)

    assert result == "用户是软件开发人员。"
    assert [c["max_tokens"] for c in calls] == [1024, 2048]


def test_retry_budget_has_a_floor_and_a_ceiling():
    """A tiny caller cap is lifted to the measured floor; a huge one is bounded."""
    seen: list[int] = []

    def create(**kw):
        seen.append(kw["max_tokens"])
        return _fake_completion(content="", finish_reason="length")

    adapter = _make_adapter(create)
    assert adapter.generate_text(system="s", user="u", max_tokens=512) == ""
    assert seen == [512, 2048]

    seen.clear()
    assert adapter.generate_text(system="s", user="u", max_tokens=4096) == ""
    assert seen == [4096, 4096]


def test_empty_reply_with_stop_is_not_retried():
    """An empty but *complete* reply is a real answer — do not pay twice."""
    calls: list[dict] = []

    def create(**kw):
        calls.append(kw)
        return _fake_completion(content="", finish_reason="stop")

    result = _make_adapter(create).generate_text(system="s", user="u", max_tokens=1024)

    assert result == ""
    assert len(calls) == 1


def test_timeout_is_forwarded_to_the_request():
    """The timeout argument used to be accepted and silently dropped."""
    captured: dict = {}

    def create(**kw):
        captured.update(kw)
        return _fake_completion(content="ok")

    _make_adapter(create).generate_text(
        system="s", user="u", max_tokens=2048, timeout=15)

    assert captured["timeout"] == 15


def test_call_failure_returns_empty_without_raising():
    def create(**kw):
        raise RuntimeError("connection reset")

    assert _make_adapter(create).generate_text(system="s", user="u") == ""


def test_code_fences_are_still_stripped():
    def create(**kw):
        return _fake_completion(content="```json\n[{\"fact\": \"x\"}]\n```")

    out = _make_adapter(create).generate_text(system="s", user="u", max_tokens=2048)
    assert out == '[{"fact": "x"}]'


def test_failure_is_logged(caplog):
    """Silence is what let an empty pipeline go unnoticed for days."""
    def create(**kw):
        raise RuntimeError("connection reset")

    with caplog.at_level("WARNING"):
        _make_adapter(create).generate_text(system="s", user="u")

    assert any("generate_text: call failed" in r.getMessage()
               for r in caplog.records)


# ── memory modules ask for a budget above the measured reasoning floor ────

class _CapturingAdapter:
    """Minimal generate_text sink recording the kwargs it was handed."""

    def __init__(self, reply: str = "ok"):
        self.calls: list[dict] = []
        self._reply = reply

    def generate_text(self, **kwargs):
        self.calls.append(kwargs)
        return self._reply


MEASURED_FLOOR = 2048


def test_compiler_asks_for_a_budget_above_the_reasoning_floor(monkeypatch):
    from app.memory import compiler

    adapter = _CapturingAdapter()
    monkeypatch.setattr(compiler, "_llm_adapter_global", adapter)

    compiler._call_llm("system", "user")

    assert adapter.calls[0]["max_tokens"] >= MEASURED_FLOOR


def test_extractor_asks_for_a_budget_above_the_reasoning_floor():
    from app.memory.extractor import _call_llm

    adapter = _CapturingAdapter()
    _call_llm("system", "user", adapter)

    assert adapter.calls[0]["max_tokens"] >= MEASURED_FLOOR


def test_merger_asks_for_a_budget_above_the_reasoning_floor():
    from app.memory.merger import _call_llm

    adapter = _CapturingAdapter()
    _call_llm("system", "user", adapter)

    assert adapter.calls[0]["max_tokens"] >= MEASURED_FLOOR


def test_reflection_and_arbitrator_keep_their_budgets():
    """These two were already fixed for the same failure mode — pin them."""
    import inspect

    from app.memory import arbitrator, reflection

    assert "max_tokens=2000" in inspect.getsource(reflection._call_llm)
    assert "max_tokens=1600" in inspect.getsource(arbitrator._call_llm)


# ── a truncated extraction reply must not vanish silently ────────────────

def test_unparsable_extraction_reply_is_logged(caplog):
    from app.memory.extractor import extract_facts

    class _Truncated:
        def generate_text(self, **kwargs):
            return '[{"fact": "用户习惯深夜活跃", "type": "fact", "subject": "us'

    with caplog.at_level("WARNING"):
        facts, rows = extract_facts("摘要内容足够长了" * 3, _Truncated(),
                                    character_id="c", return_rows=True)

    assert (facts, rows) == ([], [])
    assert any("dropping this window's facts" in r.getMessage()
               for r in caplog.records)


def test_empty_extraction_reply_still_unpacks_for_return_rows_callers():
    """The bug that crashed the whole background cycle: bare [] vs ([], [])."""
    from app.memory.extractor import extract_facts

    class _Silent:
        def generate_text(self, **kwargs):
            return ""

    assert extract_facts("摘要内容足够长了" * 3, _Silent()) == []
    assert extract_facts("摘要内容足够长了" * 3, _Silent(), return_rows=True) == ([], [])
