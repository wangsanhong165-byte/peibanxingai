"""Provider-failure circuit breaker for the **initiative** loop.

Why this exists (measured 2026-09-12, `data/runtime/turns.db`):
    during a balance/auth outage the initiative scheduler kept firing into a dead
    LLM — a full-trace count gives **190 `INSUFFICIENT_BALANCE` + 6 `UNAUTHORIZED`
    failed turns** (`UPSTREAM_RATE_LIMITED` 3, `LITELLM_UNAVAILABLE` 1), with no
    backoff of any kind. `CharacterRuntime._initiative_cooldown` (runtime.py:55) is
    a TIME cooldown, not a FAILURE backoff, so the cadence never changed while the
    provider could not answer.

Scope: **initiative only.** A user-initiated turn is never blocked — the user
asked, so the honest thing is to try and report the failure.

Codes: the **upstream** decides them. litellm surfaces the provider's own `code`
field, so the strings are not literals anywhere in this repo; they were read out
of the turn traces, e.g.::

    Error code: 402 - {'code': 'INSUFFICIENT_BALANCE', 'message': '余额不足', ...}
    Error code: 401 - {'code': 'UNAUTHORIZED', 'message': '未认证或登录已过期', ...}
    Error code: 429 - {'code': 'UPSTREAM_RATE_LIMITED', ..., 'retryAfterSeconds': 59}
    Error code: 503 - {'code': 'LITELLM_UNAVAILABLE', ...}

Consequences for the design:
  * matching is by **substring** against a table that can be replaced wholesale,
    because the provider may invent new codes at any time;
  * an **unknown** code does NOT arm the breaker (fail open). The other observed
    failure, `pipeline.DecisionStep` (`invalid_request_error`, HTTP 400), is a
    request-shape bug that silencing initiative for half an hour would not fix —
    it needs to stay visible in the logs, not be suppressed.
"""
from __future__ import annotations

import os
import re
import threading
import time
from typing import Any

# substring (case-insensitive) → seconds to stay blocked
DEFAULT_POLICY: tuple[tuple[str, int], ...] = (
    ("INSUFFICIENT_BALANCE", 1800),   # 402 needs a human: top up
    ("UNAUTHORIZED", 1800),           # 401 needs a human: re-auth
    ("RATE_LIMITED", 300),            # 429 transient (also carries retryAfterSeconds)
    ("LITELLM_UNAVAILABLE", 120),     # 503 transient
)

_RETRY_AFTER = re.compile(r"retryAfterSeconds['\"]?\s*:\s*(\d+)")


def _disabled() -> bool:
    return (os.environ.get("PROVIDER_BACKOFF_DISABLED") or "").strip().lower() in {"1", "true", "yes"}


def _override_seconds() -> int | None:
    raw = (os.environ.get("PROVIDER_BACKOFF_SECONDS") or "").strip()
    if not raw:
        return None
    try:
        return max(0, int(float(raw)))
    except ValueError:
        return None


class ProviderBackoff:
    """Thread-safe breaker: arm on a fatal provider code, block initiative."""

    def __init__(self, policy: tuple[tuple[str, int], ...] = DEFAULT_POLICY) -> None:
        self._policy = tuple((needle.upper(), int(seconds)) for needle, seconds in policy)
        self._lock = threading.Lock()
        self._until = 0.0
        self._code = ""
        self._armed_count = 0

    # ── observation ────────────────────────────────────────────────────────
    def arm(self, code: str | None, message: str = "", *, now: float | None = None) -> int:
        """Arm the breaker if `code` matches the policy. Returns seconds armed (0 = not armed)."""
        if _disabled():
            return 0
        needle = str(code or "").upper()
        if not needle:
            return 0
        seconds = 0
        for pattern, default in self._policy:
            if pattern in needle:
                seconds = default
                break
        if not seconds:
            return 0
        override = _override_seconds()
        if override is not None:
            seconds = override
        else:
            found = _RETRY_AFTER.search(str(message or ""))
            if found:
                # The provider told us how long to wait; honour it when it is
                # longer than nothing and shorter than the ceiling we are willing
                # to trust (a hostile/huge value must not disable initiative).
                seconds = max(1, min(int(found.group(1)), seconds * 4))
        current = time.time() if now is None else now
        with self._lock:
            self._until = max(self._until, current + seconds)
            self._code = str(code or "")
            self._armed_count += 1
        return seconds

    # ── consultation ───────────────────────────────────────────────────────
    def is_blocked(self, *, now: float | None = None) -> bool:
        return self.remaining(now=now) > 0

    def remaining(self, *, now: float | None = None) -> float:
        current = time.time() if now is None else now
        with self._lock:
            return max(0.0, self._until - current)

    def reset(self) -> None:
        with self._lock:
            self._until = 0.0
            self._code = ""
            self._armed_count = 0

    def snapshot(self, *, now: float | None = None) -> dict[str, Any]:
        current = time.time() if now is None else now
        with self._lock:
            return {
                "blocked": self._until > current,
                "code": self._code,
                "remainingSeconds": round(max(0.0, self._until - current), 1),
                "armedCount": self._armed_count,
                "disabled": _disabled(),
            }


def should_dispatch_initiative(
    backoff: ProviderBackoff,
    *,
    runtime_idle: bool,
    user_input_active: bool,
    now: float | None = None,
) -> bool:
    """Single decision point for the drain loop (kept pure so it is testable).

    A candidate is NOT popped while the breaker is armed: `InitiativeQueue.pop_next`
    removes the item, so popping during an outage would silently destroy the
    pending initiative instead of deferring it.
    """
    if backoff.is_blocked(now=now):
        return False
    return bool(runtime_idle and not user_input_active)


provider_backoff = ProviderBackoff()
