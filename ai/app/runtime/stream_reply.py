"""Validator-faithful early delivery of a streamed reply.

While the model streams its JSON envelope, every segment that closes is passed
through the SAME sanitizer the post-stream validator uses. Once the segments
array is complete and none of its segments contained stage directions — the one
condition that invalidates the whole response and triggers a repair — the joined
text is published early. At that point it is identical to the reply the pipeline
will keep (``split_reasoning(" ".join(segment texts))``), so the user reads the
final answer seconds before the turn ends instead of watching it change.

A dirty or malformed stream publishes nothing: the non-streamed path stays the
authority, and the frontend still receives ``assistant.text.completed``.
"""

from __future__ import annotations

import logging
from typing import Any

from app.modules.tts_preprocessor import clean_for_display
from app.runtime.response_validator import ResponseValidator

logger = logging.getLogger("stream_reply")


class StreamedReplyTracker:
    """Accumulate streamed segments and publish the answer text early."""

    def __init__(self, turn: Any) -> None:
        self._turn = turn
        self._texts: list[str] = []
        self._clean = True
        self._published = False
        self.segments = 0

    @property
    def provisional_text(self) -> str:
        return clean_for_display(" ".join(self._texts))

    @property
    def usable(self) -> bool:
        return self._clean

    @property
    def published(self) -> bool:
        """True once the provisional text actually reached the client."""
        return self._published

    def accept(self, segments: list[dict[str, Any]]) -> None:
        """Normalize newly closed segments; a dirty one disables early text."""
        for raw in segments:
            self.segments += 1
            if not isinstance(raw, dict):
                continue
            text, had_stage_direction = ResponseValidator.spoken_text(
                str(raw.get("text", ""))
            )
            if had_stage_direction:
                # ResponseValidator marks the whole response invalid and the
                # pipeline repairs it, so anything published now would be
                # replaced mid-read.
                self._clean = False
                continue
            if text:
                self._texts.append(text)

    async def publish(self) -> None:
        """Push the provisional text once, if it is still trustworthy.

        Only used by the eager delivery policy: under the default sync policy
        TTSStep publishes the reply together with the first spoken clip, so the
        answer is heard instead of read ahead of the voice.
        """
        if self._published or not self._clean:
            return
        stream = getattr(self._turn, "stream", None)
        if stream is None or not getattr(stream, "eager_text", False):
            return
        text = self.provisional_text
        if not text.strip():
            return
        self._published = True
        await stream.push_text(self._turn, text)
