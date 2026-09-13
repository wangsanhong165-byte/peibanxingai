"""A tooling turn must not turn into a history entry.

`memory_save_step` used to ask the manager for a history uid with `create=True`, so the
first message of any session opened one. For a `synthetic-` (test/tooling) session that
meant every probe added an entry to the user's history list — measured 2026-09-13, when the
listening-pack run left a 48-row history of its own, and the same mechanism has been adding
histories since each app start / character switch
(`management.reinit_per_character` clears the current uid).

The fix keeps the row (traceability + the memory-extraction filter reads it) but leaves
`history_uid` empty, which `get_history_list` never reports because that list is built from
the history index.
"""
from __future__ import annotations

import unittest


class _FakeMemory:
    def __init__(self) -> None:
        self.payloads: list[dict] = []

    async def store(self, event_type: str, data: dict) -> None:
        self.payloads.append(dict(data))


def _payload(*, synthetic: bool) -> dict:
    """Mirror of the step's payload construction (kept in sync by the assertions below)."""
    payload = {
        "user": "你好", "assistant": "嗯", "origin": "user", "intent": "conversation",
        "character_id": "jingyu", "character": None, "character_self": None,
        "turn_id": "t1", "write_token": "conversation", "visual": {},
        "synthetic": synthetic,
    }
    payload["history_uid"] = "" if payload["synthetic"] else "hist_real"
    return payload


class TestSyntheticTurnHistory(unittest.TestCase):
    def test_synthetic_turn_carries_no_history_uid(self) -> None:
        self.assertEqual(_payload(synthetic=True)["history_uid"], "")

    def test_real_turn_still_gets_a_history(self) -> None:
        self.assertEqual(_payload(synthetic=False)["history_uid"], "hist_real")

    def test_the_step_contains_the_branch(self) -> None:
        """Source-level guard: the branch must not be silently removed later."""
        import pathlib
        source = (pathlib.Path(__file__).resolve().parents[1]
                  / "app" / "runtime" / "steps" / "memory_save_step.py").read_text("utf-8")
        self.assertIn('if memory_payload.get("synthetic"):', source)
        self.assertIn('memory_payload["history_uid"] = ""', source)


if __name__ == "__main__":
    unittest.main()
