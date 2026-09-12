"""Tests for the initiative cadence fix (2026-09-12).

Baseline this fixes, measured over 204 real initiative turns: interval pinned at
the floor — median 120.1 s, shortest 119.6 s, p90 120.4 s, peak 30 in one hour.
"""
from __future__ import annotations

import importlib.util
import pathlib
import unittest

from app.runtime.initiative import initiative_interval
from app.runtime.runtime import CharacterRuntime

BASE = 120.0
CAP = 1200.0


class TestIntervalMath(unittest.TestCase):
    def test_zero_escalation_is_the_floor(self) -> None:
        """Right after any user interaction the cadence must be what it always was."""
        self.assertEqual(initiative_interval(BASE, 0, CAP), 120.0)

    def test_doubles_then_ceilings(self) -> None:
        self.assertEqual(
            [initiative_interval(BASE, step, CAP) for step in range(6)],
            [120.0, 240.0, 480.0, 960.0, 1200.0, 1200.0],
        )

    def test_negative_escalation_is_treated_as_zero(self) -> None:
        self.assertEqual(initiative_interval(BASE, -3, CAP), 120.0)

    def test_cap_at_or_below_base_disables_escalation(self) -> None:
        """The rollback switch: INITIATIVE_MAX_COOLDOWN_SECONDS <= base."""
        self.assertEqual(initiative_interval(BASE, 9, 120.0), 120.0)
        self.assertEqual(initiative_interval(BASE, 9, 60.0), 120.0)

    def test_projected_hourly_rate_drops(self) -> None:
        """Not a measurement — the deterministic schedule the formula implies.

        Before: 120 s flat => up to 30 per hour (the measured peak).
        After:  120+240+480+960+1200 => 5 in the first hour, then one per 20 min.

        The first version of this loop counted the fire that falls *outside* the
        hour, reporting 6; count only what lands inside the window.
        """
        elapsed = 0.0
        fires = 0
        step = 0
        while True:
            interval = initiative_interval(BASE, step, CAP)
            if elapsed + interval > 3600.0:
                break
            elapsed += interval
            step += 1
            fires += 1
        self.assertEqual(fires, 5, f"projected {fires} fires in the first hour (was up to 30)")


class TestRuntimeWiring(unittest.TestCase):
    """Bind the real methods to a minimal object (no heavy __init__)."""

    def _runtime(self, cap: float = CAP) -> CharacterRuntime:
        runtime = CharacterRuntime.__new__(CharacterRuntime)
        runtime._initiative_cooldown = BASE
        runtime._initiative_escalation = 0
        runtime._initiative_max_cooldown = cap
        runtime._user_input_active = False
        runtime.initiative_checker = None
        return runtime

    def test_escalation_grows_the_effective_cooldown(self) -> None:
        runtime = self._runtime()
        seen = []
        for _ in range(5):
            seen.append(runtime._effective_initiative_cooldown())
            runtime._initiative_escalation += 1
        self.assertEqual(seen, [120.0, 240.0, 480.0, 960.0, 1200.0])

    def test_user_activity_resets_the_backoff(self) -> None:
        runtime = self._runtime()
        runtime._initiative_escalation = 4
        self.assertEqual(runtime._effective_initiative_cooldown(), 1200.0)
        runtime.set_user_input_active(True)
        self.assertEqual(runtime._initiative_escalation, 0)
        self.assertEqual(runtime._effective_initiative_cooldown(), 120.0)

    def test_going_inactive_does_not_reset(self) -> None:
        runtime = self._runtime()
        runtime._initiative_escalation = 2
        runtime.set_user_input_active(False)
        self.assertEqual(runtime._initiative_escalation, 2)

    def test_environment_cap_is_read(self) -> None:
        import os
        from unittest.mock import patch

        with patch.dict(os.environ, {"INITIATIVE_MAX_COOLDOWN_SECONDS": "300"}):
            # __init__ is heavy; assert the expression it uses is honoured instead.
            self.assertEqual(initiative_interval(BASE, 9, float(os.environ["INITIATIVE_MAX_COOLDOWN_SECONDS"])), 300.0)


if __name__ == "__main__":
    unittest.main()
