"""Live delivery: the parts of a turn reach the client before the turn ends."""

from __future__ import annotations

import asyncio

from app.runtime.character_turn import CharacterTurn, TurnInput, TurnPhase
from app.runtime.steps.tts_step import (
    _estimate_pending_durations,
    _stream_clip,
    _stream_intent,
)
from app.runtime.turn_stream import TurnStream
from app.transport.emitter import TransportEmitter
from app.transport.websocket.handler import RuntimeEventHandler
from contracts.v3.registry import EventRegistry


def _turn_with_two_clips() -> CharacterTurn:
    turn = CharacterTurn(input=TurnInput(text="你好"))
    turn.reply_text = "第一段。第二段。"
    turn.segments = [
        {"text": "第一段。", "emotion": "playful", "behavior": "speak"},
        {"text": "第二段。", "emotion": "happy", "behavior": "speak"},
    ]
    turn.output.performance.emotion = "playful"
    turn.output.performance.behavior = "speak"
    turn.audio_segments = [b"RIFF-one", b"RIFF-two"]
    turn.audio = b"RIFF-oneRIFF-two"
    return turn


def test_completion_without_a_sink_is_unchanged():
    turn = _turn_with_two_clips()
    turn.transition_to(TurnPhase.PROCESSING)
    turn.transition_to(TurnPhase.COMPLETED)

    types = [event.event_type for event in TransportEmitter().emit_completion(turn)]

    assert types == [
        "assistant.text.started",
        "assistant.text.completed",
        "character.intent",
        "tts.started",
        "tts.audio",
        "tts.started",
        "tts.audio",
        "tts.completed",
        "turn.completed",
        "runtime.status",
    ]


def test_streamed_parts_are_delivered_once_and_in_order():
    turn = _turn_with_two_clips()
    pushed: list[str] = []

    async def sink(events):
        pushed.extend(event.event_type for event in events)

    async def scenario():
        turn.stream = TurnStream(sink=sink)
        await turn.stream.push_text(turn)
        await turn.stream.push_intent(turn)
        await turn.stream.push_audio_clip(turn, 0, b"RIFF-one")
        await turn.stream.push_audio_clip(turn, 1, b"RIFF-two")

    asyncio.run(scenario())

    # Text first, then the intent, then clips — the order the frontend needs to
    # render the answer and keep expression/lip-sync on the audio clock.
    assert pushed == [
        "assistant.text.chunk",
        "character.intent",
        "tts.started",
        "tts.audio",
        "tts.started",
        "tts.audio",
    ]

    completion = TransportEmitter().emit_completion(turn)
    assert [event.event_type for event in completion] == [
        "assistant.text.started",
        "assistant.text.completed",
        "tts.completed",
        "turn.completed",
        "runtime.status",
    ]
    assert not [event for event in completion if event.event_type == "tts.audio"]


def test_clips_that_were_not_streamed_still_arrive_with_the_final_emit():
    turn = _turn_with_two_clips()

    async def sink(events):  # pragma: no cover - only the clip is streamed
        return None

    async def scenario():
        turn.stream = TurnStream(sink=sink)
        await turn.stream.push_audio_clip(turn, 0, b"RIFF-one")

    asyncio.run(scenario())

    audio = [
        event for event in TransportEmitter().emit_completion(turn)
        if event.event_type == "tts.audio"
    ]
    assert [event.payload.audio_sequence for event in audio] == [1]


def test_single_fallback_clip_continues_the_streamed_sequence():
    turn = _turn_with_two_clips()
    # Segmented synthesis failed after clip 0 was already delivered, so the
    # turn carries one whole-reply clip instead of the segment list.
    turn.audio_segments = []
    turn.audio = b"RIFF-whole"

    async def sink(events):
        return None

    async def scenario():
        turn.stream = TurnStream(sink=sink)
        await turn.stream.push_audio_clip(turn, 0, b"RIFF-one")

    asyncio.run(scenario())

    audio = [
        event for event in TransportEmitter().emit_completion(turn)
        if event.event_type == "tts.audio"
    ]
    assert [event.payload.audio_sequence for event in audio] == [1]


def test_a_failing_sink_leaves_every_part_for_the_final_emit():
    turn = _turn_with_two_clips()
    attempts: list[int] = []

    async def sink(events):
        attempts.append(len(events))
        raise RuntimeError("transport down")

    async def scenario():
        turn.stream = TurnStream(sink=sink)
        await turn.stream.push_text(turn)
        await turn.stream.push_audio_clip(turn, 0, b"RIFF-one")

    asyncio.run(scenario())

    assert attempts  # the sink was tried
    assert turn.stream.audio_sequences == set()
    assert turn.stream.failures == 2
    audio = [
        event for event in TransportEmitter().emit_completion(turn)
        if event.event_type == "tts.audio"
    ]
    assert len(audio) == 2  # nothing was dropped


def test_stream_helpers_are_noops_without_a_stream():
    turn = CharacterTurn(input=TurnInput(text="你好"))
    turn.reply_text = "在的"

    async def scenario():
        await _stream_intent(turn)
        await _stream_clip(turn, 0, b"RIFF")

    asyncio.run(scenario())

    assert [event.event_type for event in TransportEmitter().emit_completion(turn)][0] == (
        "assistant.text.started"
    )


def test_pending_segments_get_a_self_calibrated_estimate():
    spoken = [
        {"text": "一二三四", "durationMs": 1000},
        {"text": "一二三四五六七八"},
        {"text": "一二", "durationMs": 400},
    ]

    _estimate_pending_durations(spoken, 1000)

    assert spoken[1]["durationMs"] == 2000  # scaled from the measured clip
    assert spoken[2]["durationMs"] == 400  # measured values are never overwritten


class _SpeechTTS:
    """Minimal TTSInterface: one clip per call, or a failure."""

    def __init__(self, *, fail: bool = False):
        self.fail = fail

    async def synthesize(self, text, **kwargs) -> bytes:
        if self.fail:
            raise RuntimeError("tts down")
        return b"RIFF-clip"

    async def speak(self, text, voice="", **kwargs) -> str:
        return "spoken"


def _silent_turn(reply: str, spoken: list[str]) -> CharacterTurn:
    turn = CharacterTurn(input=TurnInput(text="你好"))
    turn.reply_text = reply
    turn.segments = [
        {"text": text, "emotion": "calm", "behavior": "speak"} for text in spoken
    ]
    return turn


def _run_tts(turn: CharacterTurn, *, fail: bool = False, policy: str = "sync") -> list[str]:
    from app.runtime.steps.tts_step import TTSStep

    pushed: list[str] = []

    async def sink(events):
        pushed.extend(event.event_type for event in events)

    async def scenario():
        turn.stream = TurnStream(sink=sink, text_delivery=policy)
        await TTSStep(_SpeechTTS(fail=fail)).run(turn)

    asyncio.run(scenario())
    return pushed


def test_sync_delivery_publishes_the_text_with_the_first_clip():
    turn = _silent_turn("在的。", ["在的。"])

    pushed = _run_tts(turn)

    # Subtitle with the voice: text, intent, then the clip itself.
    assert pushed == ["assistant.text.chunk", "character.intent", "tts.started", "tts.audio"]


def test_sync_delivery_still_shows_the_answer_when_tts_fails():
    turn = _silent_turn("在的。", ["在的。"])

    pushed = _run_tts(turn, fail=True)

    assert pushed == ["assistant.text.chunk"]
    assert any(warning.startswith("tts.failed:") for warning in turn.warnings)


def test_sync_delivery_publishes_the_text_once_for_a_multi_clip_reply():
    turn = _silent_turn("先这样。再那样。", ["先这样。", "再那样。"])

    pushed = _run_tts(turn)

    assert pushed.count("assistant.text.chunk") == 1
    assert pushed[0] == "assistant.text.chunk"
    assert pushed.count("tts.audio") == 2


def test_spoken_turn_publishes_the_transcript_before_the_reply():
    """The user's bubble is built from asr.result, so it must arrive first."""
    from app.interfaces.asr import ASRInterface
    from app.runtime.steps.asr_step import ASRStep

    class _ASR(ASRInterface):
        async def transcribe(self, audio: bytes, **kwargs) -> str:
            return "你好呀"

    turn = CharacterTurn(input=TurnInput(audio=b"RIFF-speech"))
    turn.reply_text = "在的。"
    turn.output.performance.behavior = "speak"
    pushed: list[str] = []

    async def sink(events):
        pushed.extend(event.event_type for event in events)

    async def scenario():
        turn.stream = TurnStream(sink=sink)
        await ASRStep(_ASR()).run(turn)
        await turn.stream.push_text(turn)

    asyncio.run(scenario())

    assert pushed == ["asr.result", "assistant.text.chunk"]
    assert turn.user_text == "你好呀"
    completion = [event.event_type for event in TransportEmitter().emit_completion(turn)]
    assert "asr.result" not in completion  # never sent twice


def test_handler_forwards_streamed_events_before_the_turn_completes():
    pushed = []

    async def push(message):
        pushed.append(message)

    class StreamingRuntime:
        async def handle_turn(self, turn_input, **kwargs):
            sink = kwargs["event_sink"]
            turn = CharacterTurn(input=turn_input)
            turn.turn_id = turn_input.turn_id
            turn.session_id = turn_input.session_id
            turn.transition_to(TurnPhase.PROCESSING)
            turn.reply_text = "先让你看到字"
            turn.output.performance.behavior = "speak"
            turn.stream = TurnStream(sink=sink)
            await turn.stream.push_text(turn)
            assert [message.event_type for message in pushed] == [
                "turn.started",
                "assistant.text.chunk",
            ]
            turn.transition_to(TurnPhase.COMPLETED)
            return turn

    handler = RuntimeEventHandler(runtime=StreamingRuntime())
    handler.send_event = push
    incoming = EventRegistry.parse({
        "protocolVersion": "3.0",
        "eventId": "event-1",
        "eventType": "user.text",
        "sessionId": "session-1",
        "turnId": "turn-1",
        "sequence": 1,
        "source": "frontend",
        "timestamp": 1.0,
        "payload": {"text": "hello"},
    })

    async def scenario():
        assert await handler.handle_event(incoming) == []
        await handler._active_task

    asyncio.run(scenario())

    assert [message.event_type for message in pushed] == [
        "turn.started",
        "assistant.text.chunk",
        "assistant.text.started",
        "assistant.text.completed",
        "character.intent",
        "turn.completed",
        "runtime.status",
    ]
