"""Incremental delivery of the parts of a turn the user actually waits for.

Before this module nothing reached the client until the whole pipeline had
finished: the reply text was already final at DecisionStep (recorded as
``text_ready_ms``) and the first audio clip right after it
(``tts_first_clip_ms``), yet both were published only after TTSStep and every
later step had also run. A turn that produced its answer in 5 s therefore
appeared on screen in 12 s.

TurnStream forwards those parts as they exist and records what was forwarded so
``TransportEmitter.emit_completion`` never publishes the same audio twice.

A turn without a sink (CLI mode, proactive turns, tests) gets a disabled stream
whose methods are no-ops, so pipeline code never has to branch. Delivery is an
optimization: a failing sink must never fail the turn, and any part that could
not be forwarded stays flagged as unsent so the final emit still carries it.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

logger = logging.getLogger("turn_stream")

TEXT_DELIVERY_ENV = "SOULLINK_TEXT_DELIVERY"


def _configured_text_delivery() -> str:
    """Delivery policy for the reply text: ``sync`` (default) or ``eager``."""
    configured = os.environ.get(TEXT_DELIVERY_ENV, "").strip().lower()
    return "eager" if configured == "eager" else "sync"


EventSink = Callable[[list[Any]], Awaitable[None]]


@dataclass
class TurnStream:
    """Per-turn delivery state shared by pipeline steps and the transport."""

    sink: EventSink | None = None
    text_sent: bool = False
    published_text: str = ""
    intent_sent: bool = False
    asr_sent: bool = False
    audio_sequences: set[int] = field(default_factory=set)
    failures: int = 0
    # "sync" (default): the subtitle appears together with the first spoken
    # clip, so the answer is heard rather than read ahead of the voice.
    # "eager": the text is published the moment the model finishes writing it,
    # which is faster to read but spoils the reveal.
    text_delivery: str = field(default_factory=lambda: _configured_text_delivery())

    @property
    def eager_text(self) -> bool:
        return self.text_delivery == "eager"

    @property
    def enabled(self) -> bool:
        return self.sink is not None

    async def _push(self, events: list[Any]) -> bool:
        """Deliver *events*; return True only when the sink accepted them."""
        if self.sink is None or not events:
            return False
        try:
            await self.sink(events)
            return True
        except Exception:
            # The final emit still owns the canonical lifecycle, so a lost
            # early copy degrades to the old behaviour instead of dropping data.
            self.failures += 1
            logger.exception("Turn stream delivery failed")
            return False

    async def push_text(self, turn: Any, text: str | None = None) -> None:
        """Publish reply text; defaults to the turn's final reply.

        Called twice in the streamed path on purpose: once with the provisional
        text the model finished writing first, and once with the validated text.
        An identical second call is dropped, a different one is a correction —
        the frontend replaces the bubble contents, so the user never keeps text
        the validator rejected.
        """
        if self.sink is None:
            return
        value = str(
            getattr(turn, "reply_text", "") if text is None else text or ""
        )
        if not value.strip():
            return
        if self.text_sent and value == self.published_text:
            return
        from app.transport.emitter import TransportEmitter

        events = TransportEmitter().text_chunk_events(turn, value)
        if await self._push(events):
            self.text_sent = True
            self.published_text = value

    async def push_asr_result(self, turn: Any) -> None:
        """Publish the transcript as soon as ASR finishes.

        The frontend opens the user's bubble from ``asr.result``; leaving it in
        the turn-end batch would place the character's streamed reply above the
        user's own line for every spoken turn.
        """
        if self.sink is None or self.asr_sent:
            return
        if not str(getattr(turn, "user_text", "") or "").strip():
            return
        from app.transport.emitter import TransportEmitter

        if await self._push([TransportEmitter().asr_result_event(turn)]):
            self.asr_sent = True

    async def push_intent(self, turn: Any) -> None:
        """Publish the performance intent before any audio can decode.

        The frontend keeps the intent dormant until real playback starts, so
        sending it early only guarantees that expression, body language and
        lip-sync share the audio clock (see TransportEmitter.emit_completion).
        """
        if self.sink is None or self.intent_sent:
            return
        from app.transport.emitter import TransportEmitter

        if await self._push([TransportEmitter().intent_event(turn)]):
            self.intent_sent = True

    async def push_audio_clip(self, turn: Any, index: int, clip: bytes) -> None:
        """Publish one synthesized clip so playback can start before the rest."""
        if self.sink is None or index in self.audio_sequences or not clip:
            return
        from app.transport.emitter import TransportEmitter

        events = TransportEmitter().audio_clip_events(turn, index, clip)
        if await self._push(events):
            self.audio_sequences.add(index)


def stream_state(turn: Any) -> TurnStream:
    """Return the turn's stream, or an empty disabled one when unset."""
    stream = getattr(turn, "stream", None)
    if isinstance(stream, TurnStream):
        return stream
    return _DISABLED


_DISABLED = TurnStream()
