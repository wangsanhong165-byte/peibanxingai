"""Incremental reader for the reply envelope's ``segments`` array.

The runtime asks the model for one JSON object
(``{"segments":[...],"tool_calls":[],"final_reply":"..."}``).  Waiting for the
whole object is what made the answer text appear seconds after the model had
already written it, so this parser recognizes each segment as soon as its
object closes and reports when the array itself is complete.

It is deliberately tolerant: any structural surprise disables early delivery
(``broken``) instead of raising, because the caller always has the authoritative
non-streamed path to fall back on.
"""

from __future__ import annotations

import json
from typing import Any

_SEGMENTS_KEY = '"segments"'
_ESCAPES = {"\\", '"', "/"}


class SegmentStreamParser:
    """Feed streamed text, get complete segments out."""

    def __init__(self) -> None:
        self._buffer = ""
        self._scan = 0
        self._array_start = -1
        self._array_closed = False
        self._done = False
        self._broken = False
        self._in_string = False
        self._escaped = False
        self._depth = 0
        self._object_start = -1
        self._segments: list[dict[str, Any]] = []

    @property
    def segments(self) -> list[dict[str, Any]]:
        return list(self._segments)

    @property
    def array_closed(self) -> bool:
        """True once the ``segments`` array is complete (no more segments)."""
        return self._array_closed

    @property
    def complete(self) -> bool:
        """True when early delivery may treat the segment list as final."""
        return self._array_closed and not self._broken

    @property
    def broken(self) -> bool:
        return self._broken

    @property
    def text_length(self) -> int:
        return len(self._buffer)

    def feed(self, text: str) -> list[dict[str, Any]]:
        """Append *text* and return the segments that just completed."""
        if not text or self._done:
            return []
        self._buffer += text
        if self._array_start < 0:
            self._locate_array()
        if self._array_start < 0 or self._done:
            return []

        start = max(self._scan, self._array_start + 1)
        completed: list[dict[str, Any]] = []
        for index in range(start, len(self._buffer)):
            char = self._buffer[index]
            if self._in_string:
                if self._escaped:
                    self._escaped = False
                elif char == "\\":
                    self._escaped = True
                elif char == '"':
                    self._in_string = False
                continue
            if char == '"':
                self._in_string = True
            elif char == "{":
                if self._depth == 0:
                    self._object_start = index
                self._depth += 1
            elif char == "}":
                self._depth -= 1
                if self._depth < 0:
                    self._broken = True
                    self._done = True
                    break
                if self._depth == 0 and self._object_start >= 0:
                    parsed = self._parse(self._buffer[self._object_start:index + 1])
                    self._object_start = -1
                    if parsed is None:
                        self._broken = True
                        self._done = True
                        break
                    self._segments.append(parsed)
                    completed.append(parsed)
            elif char == "]" and self._depth == 0:
                self._array_closed = True
                self._done = True
                self._scan = index + 1
                break
        else:
            self._scan = len(self._buffer)
        if self._done:
            self._scan = len(self._buffer)
        return completed

    def _locate_array(self) -> None:
        key = self._buffer.find(_SEGMENTS_KEY)
        if key < 0:
            # The key can still be split across deltas; keep only a tail that is
            # long enough to contain it next time.
            if len(self._buffer) > len(_SEGMENTS_KEY):
                self._buffer = self._buffer[-len(_SEGMENTS_KEY):]
            self._scan = 0
            return
        bracket = self._buffer.find("[", key + len(_SEGMENTS_KEY))
        if bracket < 0:
            return
        self._array_start = bracket
        self._scan = bracket + 1

    @staticmethod
    def _parse(raw: str) -> dict[str, Any] | None:
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, dict) else None


__all__ = ["SegmentStreamParser"]
