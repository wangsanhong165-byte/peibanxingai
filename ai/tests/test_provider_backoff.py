"""Tests for the initiative provider breaker.

Codes are read from real turn traces (2026-09-12), not invented:
`INSUFFICIENT_BALANCE` (HTTP 402) 190, `UNAUTHORIZED` (401) 6,
`UPSTREAM_RATE_LIMITED` (429) 3, `LITELLM_UNAVAILABLE` (503) 1 — plus the
non-provider `pipeline.DecisionStep` (400 invalid_request_error) which must NOT
arm anything.
"""
from __future__ import annotations

import os
import pathlib
import unittest
from unittest.mock import patch

from app.runtime.initiative import InitiativeCandidate, InitiativeQueue
from app.runtime.provider_backoff import (
    ProviderBackoff,
    provider_backoff,
    should_dispatch_initiative,
)
from app.runtime.runtime import CharacterRuntime

BALANCE_MSG = (
    "Error code: 402 - {'code': 'INSUFFICIENT_BALANCE', 'message': '余额不足', "
    "'traceId': 'trace_x'}"
)
RATE_MSG = (
    "Error code: 429 - {'code': 'UPSTREAM_RATE_LIMITED', 'message': '上游模型服务限流', "
    "'data': {'retryAfterSeconds': 59}}"
)
SHAPE_MSG = "Error code: 400 - {'error': {'type': 'invalid_request_error', 'code': 'invalid_request_error'}}"


class TestArming(unittest.TestCase):
    def test_fatal_provider_codes_arm_the_breaker(self) -> None:
        for code, seconds in (
            ("INSUFFICIENT_BALANCE", 1800),
            ("UNAUTHORIZED", 1800),
            ("UPSTREAM_RATE_LIMITED", 300),
            ("LITELLM_UNAVAILABLE", 120),
        ):
            with self.subTest(code=code):
                backoff = ProviderBackoff()
                self.assertEqual(backoff.arm(code, BALANCE_MSG, now=1000.0), seconds)
                self.assertTrue(backoff.is_blocked(now=1000.0))

    def test_request_shape_failures_do_not_arm(self) -> None:
        """`pipeline.DecisionStep` is a bug to be SEEN, not silenced."""
        backoff = ProviderBackoff()
        self.assertEqual(backoff.arm("pipeline.DecisionStep", SHAPE_MSG, now=1000.0), 0)
        self.assertFalse(backoff.is_blocked(now=1000.0))

    def test_unknown_codes_fail_open(self) -> None:
        backoff = ProviderBackoff()
        self.assertEqual(backoff.arm("SOME_NEW_PROVIDER_CODE", "whatever", now=1000.0), 0)
        self.assertFalse(backoff.is_blocked(now=1000.0))

    def test_empty_code_is_ignored(self) -> None:
        backoff = ProviderBackoff()
        self.assertEqual(backoff.arm("", "", now=1000.0), 0)
        self.assertEqual(backoff.arm(None, "", now=1000.0), 0)

    def test_matching_is_case_insensitive(self) -> None:
        backoff = ProviderBackoff()
        self.assertTrue(backoff.arm("insufficient_balance", "", now=1000.0))


class TestWindow(unittest.TestCase):
    def test_block_expires_and_can_be_rearmed(self) -> None:
        backoff = ProviderBackoff()
        backoff.arm("INSUFFICIENT_BALANCE", BALANCE_MSG, now=1000.0)
        self.assertTrue(backoff.is_blocked(now=1000.0 + 1799))
        self.assertFalse(backoff.is_blocked(now=1000.0 + 1801))
        backoff.arm("INSUFFICIENT_BALANCE", BALANCE_MSG, now=1000.0 + 1802)
        self.assertTrue(backoff.is_blocked(now=1000.0 + 1802))

    def test_arming_never_shortens_an_existing_window(self) -> None:
        """A 401 (30 min) followed by a 429 (5 min) must not lift the block early."""
        backoff = ProviderBackoff()
        backoff.arm("UNAUTHORIZED", "", now=1000.0)
        backoff.arm("UPSTREAM_RATE_LIMITED", RATE_MSG, now=1000.0)
        self.assertGreater(backoff.remaining(now=1000.0), 1700)

    def test_retry_after_seconds_is_honoured(self) -> None:
        backoff = ProviderBackoff()
        # 429 default is 300s; the provider says 59 → wait 59, not 300.
        self.assertEqual(backoff.arm("UPSTREAM_RATE_LIMITED", RATE_MSG, now=1000.0), 59)

    def test_absurd_retry_after_is_capped(self) -> None:
        backoff = ProviderBackoff()
        huge = "Error code: 429 - {'code': 'UPSTREAM_RATE_LIMITED', 'retryAfterSeconds': 999999}"
        armed = backoff.arm("UPSTREAM_RATE_LIMITED", huge, now=1000.0)
        self.assertEqual(armed, 300 * 4, "a hostile retryAfterSeconds must not disable initiative")

    def test_snapshot_reports_state(self) -> None:
        backoff = ProviderBackoff()
        self.assertEqual(backoff.snapshot(now=1000.0)["blocked"], False)
        backoff.arm("UNAUTHORIZED", "", now=1000.0)
        snap = backoff.snapshot(now=1000.0)
        self.assertTrue(snap["blocked"])
        self.assertEqual(snap["code"], "UNAUTHORIZED")
        self.assertEqual(snap["armedCount"], 1)
        self.assertGreater(snap["remainingSeconds"], 0)


class TestEnvironmentOverrides(unittest.TestCase):
    def test_disabled_never_arms(self) -> None:
        with patch.dict(os.environ, {"PROVIDER_BACKOFF_DISABLED": "1"}):
            backoff = ProviderBackoff()
            self.assertEqual(backoff.arm("INSUFFICIENT_BALANCE", "", now=1000.0), 0)
            self.assertFalse(backoff.is_blocked(now=1000.0))

    def test_seconds_override_replaces_every_window(self) -> None:
        with patch.dict(os.environ, {"PROVIDER_BACKOFF_SECONDS": "7"}):
            backoff = ProviderBackoff()
            self.assertEqual(backoff.arm("INSUFFICIENT_BALANCE", "", now=1000.0), 7)
            self.assertTrue(backoff.is_blocked(now=1000.0 + 6))
            self.assertFalse(backoff.is_blocked(now=1000.0 + 8))

    def test_garbage_override_is_ignored(self) -> None:
        with patch.dict(os.environ, {"PROVIDER_BACKOFF_SECONDS": "not-a-number"}):
            backoff = ProviderBackoff()
            self.assertEqual(backoff.arm("UNAUTHORIZED", "", now=1000.0), 1800)


class TestDispatchGate(unittest.TestCase):
    """The drain loop's decision point — the only place that can make the breaker bite."""

    def test_idle_and_unblocked_dispatches(self) -> None:
        backoff = ProviderBackoff()
        self.assertTrue(
            should_dispatch_initiative(backoff, runtime_idle=True, user_input_active=False, now=1000.0)
        )

    def test_blocked_provider_defers_even_when_idle(self) -> None:
        backoff = ProviderBackoff()
        backoff.arm("INSUFFICIENT_BALANCE", BALANCE_MSG, now=1000.0)
        self.assertFalse(
            should_dispatch_initiative(backoff, runtime_idle=True, user_input_active=False, now=1000.0)
        )

    def test_busy_or_user_active_still_blocks_dispatch(self) -> None:
        backoff = ProviderBackoff()
        self.assertFalse(
            should_dispatch_initiative(backoff, runtime_idle=False, user_input_active=False, now=1000.0)
        )
        self.assertFalse(
            should_dispatch_initiative(backoff, runtime_idle=True, user_input_active=True, now=1000.0)
        )

    def test_unblocks_again_after_the_window(self) -> None:
        backoff = ProviderBackoff()
        backoff.arm("UPSTREAM_RATE_LIMITED", RATE_MSG, now=1000.0)
        self.assertTrue(
            should_dispatch_initiative(backoff, runtime_idle=True, user_input_active=False, now=1000.0 + 60)
        )


class TestDrainLoopIntegration(unittest.TestCase):
    """Drive the REAL `_drain_initiatives` loop against a fake runtime.

    The first version of this file only asserted that the string
    `should_dispatch_initiative(` appears in runtime.py — and it stayed GREEN when
    the gate was neutered (`if False and not should_dispatch_...`), because the
    call was still textually there. A textual guard cannot prove a gate bites, so
    this binds the real method to a minimal object and observes what it does.
    """

    def _run_once(self, *, blocked: bool) -> tuple[list, int]:
        import asyncio
        import time

        runtime = CharacterRuntime.__new__(CharacterRuntime)  # skip heavy __init__
        runtime._initiative_queue = InitiativeQueue()
        runtime._initiative_queue.enqueue(
            InitiativeCandidate.create(source="test", topic="话题", priority=1.0)
        )
        runtime._runtime_idle = True
        runtime._user_input_active = False
        dispatched: list = []

        async def _dispatch(candidate):  # what the loop calls on success
            dispatched.append(candidate)

        runtime._dispatch_initiative = _dispatch

        provider_backoff.reset()
        if blocked:
            provider_backoff.arm("INSUFFICIENT_BALANCE", BALANCE_MSG, now=time.time())
        try:
            async def _drive() -> None:
                task = asyncio.create_task(runtime._drain_initiatives())
                await asyncio.sleep(0.75)  # the loop sleeps 0.5s per iteration
                task.cancel()

            asyncio.run(_drive())
        finally:
            provider_backoff.reset()
        return dispatched, len(runtime._initiative_queue)

    def test_dispatches_when_the_provider_is_healthy(self) -> None:
        dispatched, queued = self._run_once(blocked=False)
        self.assertEqual(len(dispatched), 1, "a healthy provider must still drain the queue")
        self.assertEqual(queued, 0)

    def test_armed_breaker_defers_and_keeps_the_candidate(self) -> None:
        dispatched, queued = self._run_once(blocked=True)
        self.assertEqual(dispatched, [], "an armed breaker must not dispatch")
        self.assertEqual(queued, 1, "the candidate must be DEFERRED, not destroyed")


class TestArmingIsWired(unittest.TestCase):
    """Textual only — it proves the call site exists, not that it fires.

    `handle_turn`'s failure branch needs a full runtime to exercise, which is not
    worth the cost here; this guard exists so the call cannot be deleted silently.
    """

    def test_failure_branch_arms_the_breaker(self) -> None:
        source = (
            pathlib.Path(__file__).resolve().parents[1] / "app" / "runtime" / "runtime.py"
        ).read_text("utf-8")
        self.assertIn("provider_backoff.arm(", source)
        self.assertIn("provider_backoff_armed:", source)


if __name__ == "__main__":
    unittest.main()
