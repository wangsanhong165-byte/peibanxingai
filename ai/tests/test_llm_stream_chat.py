"""Provider-level streaming: deltas stream, the canonical response still lands."""

from __future__ import annotations

import asyncio

from app.providers.llm.openai_adapter import OpenAILLMProvider


class _SyncAdapter:
    """Stands in for OpenAILLMAdapter's stream_chat generator."""

    def __init__(self, chunks: list[str], result: dict):
        self.chunks = chunks
        self.result = result
        self.calls = 0
        self.kwargs: dict = {}
        self.vision_enabled = True
        self.engine = "test"
        self.model = "test-model"

    def stream_chat(self, messages, **kwargs):
        self.calls += 1
        self.kwargs = kwargs
        for chunk in self.chunks:
            yield chunk
        return self.result


def _provider(adapter: _SyncAdapter) -> OpenAILLMProvider:
    provider = object.__new__(OpenAILLMProvider)
    provider._adapter = adapter
    provider._active_route = None
    return provider


def _collect(provider, **kwargs):
    async def scenario():
        events = []
        async for event in provider.stream_chat([{"role": "user", "content": "hi"}], **kwargs):
            events.append(event)
        return events

    return asyncio.run(scenario())


def test_stream_chat_yields_deltas_then_the_normalized_response():
    envelope = (
        '{"segments":[{"text":"在的。","emotion":"calm","behavior":"speak"}],'
        '"tool_calls":[],"final_reply":"在的。"}'
    )
    adapter = _SyncAdapter(
        [envelope[index:index + 9] for index in range(0, len(envelope), 9)],
        {
            "content": envelope,
            "reasoning": "",
            "finish_reason": "stop",
            "tool_calls": [],
            "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14,
                      "cached_tokens": 6},
            "_visual": {"hasVisionInput": False},
        },
    )

    events = _collect(_provider(adapter))

    assert [event for event in events if "delta" in event]
    assert events[-1]["done"] is True
    response = events[-1]["response"]
    assert response.reply == "在的。"
    assert response.segments[0]["text"] == "在的。"
    assert response.usage.cached_tokens == 6
    assert response.finish_reason == "stop"
    assert adapter.calls == 1


def test_stream_chat_passes_the_generate_shaped_request():
    adapter = _SyncAdapter(["{}"], {"content": "{}", "tool_calls": [], "usage": {}})
    provider = _provider(adapter)
    # Reasoning effort comes from the provider/env route exactly as it does for
    # generate(); the streamed request must not diverge from the canonical one.
    provider._reasoning_effort = "low"

    _collect(
        provider,
        tools=[{"type": "function", "function": {"name": "clock"}}],
        temperature=0.2,
        max_tokens=64,
    )

    assert adapter.kwargs["tools"][0]["function"]["name"] == "clock"
    assert adapter.kwargs["temperature"] == 0.2
    assert adapter.kwargs["max_tokens"] == 64
    assert adapter.kwargs["reasoning_effort"] == "low"


def test_stream_chat_ends_cleanly_even_when_the_stream_is_empty():
    adapter = _SyncAdapter([], {"content": "", "tool_calls": [], "usage": {}})

    events = _collect(_provider(adapter))

    assert len(events) == 1
    assert events[0]["done"] is True
    assert events[0]["response"].reply == ""
