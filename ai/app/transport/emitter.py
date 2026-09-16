"""CharacterTurn to typed V3 domain-event emission."""

from __future__ import annotations

import base64

from app.runtime.character_turn import CharacterTurn, TurnInput
from app.runtime.character_intent import CharacterIntent
from app.runtime.semantic_performance import normalize_motion_plan
from app.transport.domain_event import DomainEvent


def _stream_state(turn: CharacterTurn):
    """Live-delivery state of this turn, or a disabled empty one.

    Imported lazily so the transport keeps no import-time dependency on the
    runtime delivery module and turns built directly (tests, replay) still emit
    exactly as before.
    """
    from app.runtime.turn_stream import stream_state

    return stream_state(turn)


class TransportEmitter:
    """Emit one ordered V3 lifecycle without WebSocket or session concerns."""

    @staticmethod
    def _input_mode(turn_input: TurnInput) -> str:
        if turn_input.audio:
            return "audio"
        if turn_input.visual_attachments:
            return "visual"
        if turn_input.origin.value == "initiative":
            return "initiative"
        return "text"

    @staticmethod
    def _event(
        turn: CharacterTurn,
        event_type: str,
        payload: dict,
    ) -> DomainEvent:
        return DomainEvent.create(
            event_type,
            payload,
            turn_id=turn.turn_id,
        )

    def start_input(self, turn_input: TurnInput) -> list[DomainEvent]:
        events = [
            DomainEvent.create("turn.started", {
                "origin": turn_input.origin.value,
                "inputMode": TransportEmitter._input_mode(turn_input),
            }, turn_id=turn_input.turn_id),
        ]
        if turn_input.audio:
            events.append(DomainEvent.create(
                "asr.started",
                {"language": None},
                turn_id=turn_input.turn_id,
            ))
        return events

    def start(self, turn: CharacterTurn) -> list[DomainEvent]:
        events = [
            self._event(turn, "turn.started", {
                "origin": turn.input_origin,
                "inputMode": TransportEmitter._input_mode(turn.input),
            }),
        ]
        if turn.input.audio:
            events.append(self._event(turn, "asr.started", {"language": None}))
        return events

    @staticmethod
    def _intent_segments(turn: CharacterTurn) -> list[dict]:
        """Project LLM segments to safe semantic fields for the avatar timeline.

        Only segments with display text are emitted: the audio timeline
        (audioSequence) is built from exactly those segments by TTSStep, and
        the frontend indexes this list by clip sequence. Keeping textless
        segments here would shift every subsequent index one slot off — which is
        also why the filter keys on `text` rather than the optional `speech_text`.
        """
        allowed = {
            "text", "speech_text", "emotion", "behavior", "attention", "energy",
            "intensity", "durationMs", "naturalVAD", "contextTags", "leak",
        }
        result: list[dict] = []
        for raw in turn.segments:
            if not isinstance(raw, dict):
                continue
            if not str(raw.get("text", "")).strip():
                continue
            intent = CharacterIntent.from_llm_segment(
                raw,
                allowed_emotions=turn.allowed_emotions,
            )
            segment = {key: raw[key] for key in allowed if key in raw}
            segment["text"] = str(raw.get("text", ""))
            segment["emotion"] = intent.emotion
            segment["behavior"] = intent.behavior
            segment["attention"] = intent.attention
            segment["energy"] = intent.energy
            segment["intensity"] = intent.intensity
            segment["contextTags"] = list(intent.context_tags)
            # TTSStep measures each clip's real length into raw["durationMs"];
            # measured values take precedence over an LLM-provided estimate.
            if "durationMs" in raw and isinstance(raw.get("durationMs"), (int, float)):
                segment["durationMs"] = raw["durationMs"]
            elif intent.duration_ms is not None:
                segment["durationMs"] = intent.duration_ms
            else:
                segment.pop("durationMs", None)
            if intent.natural_vad is not None:
                segment["naturalVAD"] = intent.natural_vad
            else:
                segment.pop("naturalVAD", None)
            # No `motionPlan`: the LLM's plan is not parsed into the intent
            # (character_intent) and the local director owns choreography, so this
            # branch could only ever emit None. See turn_recorder for the same note.
            if segment:
                result.append(segment)
        return result

    @staticmethod
    def _completed_segment(segment: dict) -> dict:
        """One segment of the finished-reply event.

        `speech_text` appears only when the character is bilingual, so a client
        that never meets one keeps receiving byte-identical payloads.
        """
        payload = {
            "text": str(segment.get("text", "")),
            "emotion": str(segment.get("emotion", "neutral")),
            "behavior": str(segment.get("behavior", "")),
        }
        speech = segment.get("speech_text")
        if isinstance(speech, str) and speech:
            payload["speech_text"] = speech
        return payload

    def text_chunk_events(self, turn: CharacterTurn, text: str | None = None) -> list[DomainEvent]:
        """The reply text, publishable before the turn ends.

        V3 already defines ``assistant.text.chunk`` for progressive text and the
        frontend already renders it; until now no backend ever sent one, so the
        whole answer only appeared after TTS finished. ``text`` overrides the
        turn's final reply for a provisional push, and a later chunk with the
        corrected text is what keeps the bubble honest.
        """
        value = str(turn.reply_text if text is None else text or "")
        if not value.strip():
            return []
        return [self._event(turn, "assistant.text.chunk", {"text": value, "delta": value})]

    def intent_event(self, turn: CharacterTurn) -> DomainEvent:
        """The performance intent for this turn (emotion/behavior/segments)."""
        plan = turn.output.performance
        safe_plan = CharacterIntent.from_llm_segment(
            {
                "emotion": plan.emotion,
                "behavior": plan.behavior,
                "intensity": plan.intensity,
                "attention": plan.attention,
                "energy": plan.energy,
                "durationMs": plan.duration_ms,
                "naturalVAD": plan.natural_vad,
                "contextTags": plan.context_tags,
                "motionPlan": plan.motion_plan,
                "leak": plan.leak,
            },
            allowed_emotions=turn.allowed_emotions,
        )
        return self._event(turn, "character.intent", {
            "emotion": safe_plan.emotion,
            "leak": safe_plan.leak,
            "behavior": safe_plan.behavior,
            "intensity": safe_plan.intensity,
            "attention": safe_plan.attention,
            "energy": safe_plan.energy,
            "durationMs": safe_plan.duration_ms,
            "naturalVAD": safe_plan.natural_vad,
            "contextTags": list(safe_plan.context_tags),
            "motionPlan": normalize_motion_plan(safe_plan.motion_plan).plan,
            "segments": self._intent_segments(turn),
        })

    def audio_clip_events(
        self, turn: CharacterTurn, index: int, clip: bytes
    ) -> list[DomainEvent]:
        """One clip's started/audio pair, keyed by its playback sequence."""
        return [
            self._event(turn, "tts.started", {
                "format": "wav",
                "audioSequence": index,
            }),
            self._event(turn, "tts.audio", {
                "data": base64.b64encode(clip).decode("ascii"),
                "format": "wav",
                "audioSequence": index,
                "volumes": [],
            }),
        ]

    def asr_result_event(self, turn: CharacterTurn) -> DomainEvent:
        """The transcript of a spoken turn, publishable as soon as ASR ends."""
        return self._event(turn, "asr.result", {
            "text": turn.user_text,
            "confidence": None,
            "language": None,
        })

    def emit_completion(self, turn: CharacterTurn) -> list[DomainEvent]:
        if turn.error:
            events: list[DomainEvent] = []
            if turn.error.code.startswith("asr."):
                events.append(self._event(turn, "asr.failed", {
                    "code": turn.error.code,
                    "message": turn.error.message,
                }))
            events.extend([
                self._event(turn, "turn.failed", {
                    "code": turn.error.code,
                    "message": turn.error.message,
                }),
                DomainEvent.create(
                    "runtime.status",
                    {"state": "idle", "message": ""},
                ),
            ])
            return events

        events: list[DomainEvent] = []
        stream = _stream_state(turn)
        if turn.input.audio and not stream.asr_sent:
            # Live delivery sends the transcript the moment ASR ends, because
            # the frontend opens the user's bubble from it.
            events.append(self.asr_result_event(turn))

        for index, audit in enumerate(turn.tool_audit):
            tool = str(audit.get("tool", "unknown"))
            request_id = f"{turn.turn_id}:tool:{index}"
            events.append(self._event(turn, "tool.started", {
                "requestId": request_id,
                "tool": tool,
            }))
            if audit.get("status") == "ok":
                events.append(self._event(turn, "tool.result", {
                    "requestId": request_id,
                    "tool": tool,
                    "result": dict(audit),
                }))
            else:
                status = str(audit.get("status", "failed"))
                events.append(self._event(turn, "tool.failed", {
                    "requestId": request_id,
                    "tool": tool,
                    "code": f"tool.{status}",
                    "message": str(audit.get("message", status)),
                }))

        events.extend([
            self._event(turn, "assistant.text.started", {}),
            self._event(turn, "assistant.text.completed", {
                "text": turn.reply_text,
                "reasoning": turn.reasoning or "",
                "segments": [
                    self._completed_segment(segment)
                    for segment in turn.segments
                ],
            }),
        ])

        # Stage semantic performance after the complete subtitle is visible but
        # before audio can decode.  The frontend keeps this intent dormant until
        # the real AudioBufferSource starts, so expression, body language,
        # lip-sync and speech share the same playback clock.  Live delivery
        # sends it ahead of the first streamed clip — never twice.
        if not stream.intent_sent:
            events.append(self.intent_event(turn))

        if turn.audio_segments:
            # Per-segment clips: each expression segment owns its own audio, so
            # the frontend can anchor every cue to its clip's real start time.
            # audioSequence orders the client playback queue.  Clips delivered
            # live are not re-sent, and tts.completed still closes the sequence
            # exactly once.
            for index, clip in enumerate(turn.audio_segments):
                if index in stream.audio_sequences:
                    continue
                events.extend(self.audio_clip_events(turn, index, clip))
            events.append(self._event(turn, "tts.completed", {"reason": "complete"}))
        elif turn.audio:
            # A single clip after clips were already streamed (segmented
            # synthesis fell back mid-turn) continues the same sequence rather
            # than restarting it, so client playback order stays monotonic.
            index = max(stream.audio_sequences) + 1 if stream.audio_sequences else 0
            if index not in stream.audio_sequences:
                events.extend(self.audio_clip_events(turn, index, turn.audio))
            events.append(self._event(turn, "tts.completed", {"reason": "complete"}))
        else:
            tts_failure = next(
                (
                    warning.partition(":")[2]
                    for warning in turn.warnings
                    if warning.startswith("tts.failed:")
                ),
                "",
            )
            if tts_failure:
                events.append(self._event(turn, "tts.failed", {
                    "code": "tts.unavailable",
                    "message": tts_failure,
                }))

        events.extend([
            self._event(turn, "turn.completed", {"reason": "complete"}),
            DomainEvent.create(
                "runtime.status",
                {"state": "idle", "message": ""},
            ),
        ])
        return events

    def emit(self, turn: CharacterTurn) -> list[DomainEvent]:
        return [*self.start(turn), *self.emit_completion(turn)]
