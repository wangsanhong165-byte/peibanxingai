"""Streamed decision call: early text, and every fall-back that protects it."""

from __future__ import annotations

import asyncio
import json

from app.interfaces.llm import LLMResponse, ToolCall
from app.runtime.character_turn import CharacterTurn, TurnInput
from app.runtime.steps.decision_step import DecisionStep
from app.runtime.turn_stream import TurnStream


def _envelope(segments: list[dict], final_reply: str, tool_calls: list | None = None) -> str:
    return json.dumps(
        {"segments": segments, "tool_calls": tool_calls or [], "final_reply": final_reply},
        ensure_ascii=False,
    )


class StreamingLLM:
    """Streams a canned envelope in small deltas, then hands back the response."""

    def __init__(self, envelope: str, *, tool_calls: list | None = None, delta_size: int = 7):
        self.envelope = envelope
        self.tool_calls = tool_calls or []
        self.delta_size = delta_size
        self.stream_calls = 0
        self.generate_calls = 0

    async def generate(self, messages, **kwargs):
        self.generate_calls += 1
        return LLMResponse(reply="non-streamed", segments=[])

    async def stream_chat(self, messages, **kwargs):
        self.stream_calls += 1
        for start in range(0, len(self.envelope), self.delta_size):
            yield {"delta": self.envelope[start:start + self.delta_size]}
        payload = json.loads(self.envelope)
        yield {
            "done": True,
            "response": LLMResponse(
                reply=payload.get("final_reply", ""),
                segments=[item for item in payload.get("segments", []) if isinstance(item, dict)],
                tool_calls=self.tool_calls,
            ),
        }


def _record(turn: CharacterTurn, *, policy: str = "eager") -> list[tuple[str, str]]:
    pushed: list[tuple[str, str]] = []

    async def sink(events):
        for event in events:
            pushed.append((event.event_type, str(getattr(event.payload, "text", ""))))

    turn.stream = TurnStream(sink=sink, text_delivery=policy)
    return pushed


def test_streamed_first_call_publishes_the_text_without_calling_generate():
    llm = StreamingLLM(
        _envelope(
            [{"text": "第一段。", "emotion": "happy", "behavior": "speak"}],
            "第一段。",
        )
    )
    turn = CharacterTurn(input=TurnInput(text="你好"))
    pushed = _record(turn)  # eager: published the moment the model finishes

    asyncio.run(DecisionStep(llm).run(turn))

    assert llm.stream_calls == 1
    assert llm.generate_calls == 0
    assert pushed[0] == ("assistant.text.chunk", "第一段。")
    assert turn.reply_text == "第一段。"
    assert len(turn.segments) == 1


def test_sync_policy_holds_the_text_until_the_voice_exists():
    """Default delivery: DecisionStep must not publish the reply on its own."""
    llm = StreamingLLM(
        _envelope(
            [{"text": "在的。", "emotion": "calm", "behavior": "speak"}],
            "在的。",
        )
    )
    turn = CharacterTurn(input=TurnInput(text="你好"))
    pushed = _record(turn, policy="sync")

    asyncio.run(DecisionStep(llm).run(turn))

    assert pushed == [], "sync delivery is TTSStep's job"
    assert turn.reply_text == "在的。"  # the answer itself is unchanged
    assert turn.stream.text_sent is False


def test_streamed_text_matches_the_validated_reply_for_multiple_segments():
    llm = StreamingLLM(
        _envelope(
            [
                {"text": "先这样。", "emotion": "happy", "behavior": "speak"},
                {"text": "再那样。", "emotion": "calm", "behavior": "speak"},
            ],
            "先这样。再那样。",
        )
    )
    turn = CharacterTurn(input=TurnInput(text="你好"))
    pushed = _record(turn)

    asyncio.run(DecisionStep(llm).run(turn))

    assert pushed[0] == ("assistant.text.chunk", "先这样。 再那样。")
    # The early text is exactly the reply the pipeline keeps.
    assert turn.reply_text == "先这样。 再那样。"


def test_tool_call_in_the_stream_hands_the_turn_back_to_generate():
    llm = StreamingLLM(
        _envelope([], "", tool_calls=[]),
        tool_calls=[ToolCall(name="get_current_time", args={})],
    )
    turn = CharacterTurn(input=TurnInput(text="几点了"))
    _record(turn)

    asyncio.run(DecisionStep(llm).run(turn))

    assert llm.stream_calls == 1
    # The canonical path owns the tool loop (and the one bounded repair, hence
    # more than a single call for this canned reply).
    assert llm.generate_calls >= 1
    assert turn.reply_text == "non-streamed"


def test_stage_directions_are_never_published_early():
    llm = StreamingLLM(
        _envelope(
            [{"text": "（眨眨眼）你好呀。", "emotion": "playful", "behavior": "speak"}],
            "（眨眨眼）你好呀。",
        )
    )
    turn = CharacterTurn(input=TurnInput(text="你好"))
    pushed = _record(turn)

    asyncio.run(DecisionStep(llm).run(turn))

    texts = [text for _, text in pushed if text]
    assert texts, "the sanitized reply is still delivered"
    assert all("眨眨眼" not in text for text in texts)
    assert texts[-1] == turn.reply_text


def test_without_a_sink_the_canonical_call_is_used():
    llm = StreamingLLM(_envelope([{"text": "在的。", "emotion": "calm"}], "在的。"))
    turn = CharacterTurn(input=TurnInput(text="你好"))

    asyncio.run(DecisionStep(llm).run(turn))

    assert llm.stream_calls == 0
    assert llm.generate_calls >= 1
    assert turn.reply_text == "non-streamed"


def test_a_broken_stream_falls_back_to_the_canonical_call():
    llm = StreamingLLM('{"segments":[{"text":"坏",,}]}', delta_size=3)
    turn = CharacterTurn(input=TurnInput(text="你好"))
    pushed = _record(turn)

    asyncio.run(DecisionStep(llm).run(turn))

    # A stream that cannot be trusted is abandoned rather than half-used.
    assert llm.stream_calls == 1
    assert llm.generate_calls >= 1
    assert turn.reply_text == "non-streamed"
    assert all(text in ("", "non-streamed") for _, text in pushed)
