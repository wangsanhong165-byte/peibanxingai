"""The personality layer's contract with the memory layer — pinned, not assumed.

Measured 2026-09-12: the initiative path reads a memory note as its topic
(`app/runtime/runtime.py` -> `InitiativeMemorySelector.select()` -> `store.list_memories`)
and marks it used through their API (`runtime.py:632`). That is the ONLY coupling, and
it is one-directional and implicit: the four `memory_type` names and three store
methods are hard-coded on our side, so a rename on theirs makes a whole priority tier
silently stop participating (no error, just fewer candidates).

The memory workstream is active and has large uncommitted changes to `store.py` and
`compiler.py`, so "it works today" is not a guarantee. These tests turn a silent
failure into a loud one.
"""
from __future__ import annotations

import pathlib
import sqlite3
import unittest

from app.memory.store import MemoryStore
from app.runtime.initiative_memory import InitiativeMemorySelector

ROOT = pathlib.Path(__file__).resolve().parents[1]
MEMORY_DB = ROOT / "data" / "memory" / "memory.db"

# The exact pairs our selector walks, in priority order (initiative_memory.py:81-86).
EXPECTED_TIERS = (
    ("open_loop", "unfinished_topic"),
    ("recent_state", "recent_user_state"),
    ("episode", "shared_experience"),
    ("preference", "known_preference"),
)
# The store surface we call; all three existed when checked on 2026-09-12.
REQUIRED_STORE_API = ("list_memories", "initiative_last_used", "mark_initiative_used")


class TestContractInCode(unittest.TestCase):
    """Environment-independent: pins what our side depends on."""

    def test_selector_still_walks_the_agreed_tiers(self) -> None:
        import inspect

        source = inspect.getsource(InitiativeMemorySelector.select)
        for memory_type, reason in EXPECTED_TIERS:
            with self.subTest(memory_type=memory_type):
                self.assertIn(f'"{memory_type}"', source)
                self.assertIn(f'"{reason}"', source)

    def test_store_still_exposes_the_api_we_call(self) -> None:
        for name in REQUIRED_STORE_API:
            with self.subTest(api=name):
                self.assertTrue(
                    hasattr(MemoryStore, name),
                    f"MemoryStore.{name} is gone — the initiative path calls it "
                    "(runtime.py:632 / initiative_memory.py:113)",
                )


@unittest.skipUnless(MEMORY_DB.exists(), "no memory.db in this checkout")
class TestContractInData(unittest.TestCase):
    """The alarm for a rename: if a tier's type disappears, say so loudly."""

    def test_every_tier_type_exists_in_the_live_db(self) -> None:
        con = sqlite3.connect(str(MEMORY_DB))
        try:
            present = {row[0] for row in con.execute("SELECT DISTINCT memory_type FROM memories")}
        finally:
            con.close()
        missing = [name for name, _ in EXPECTED_TIERS if name not in present]
        self.assertEqual(
            missing, [],
            f"memory_type(s) {missing} no longer exist in memory.db — that initiative "
            "tier now silently contributes nothing",
        )

    def test_active_notes_exist_for_at_least_one_tier(self) -> None:
        """If every tier is empty, the initiative path has nothing to raise."""
        con = sqlite3.connect(str(MEMORY_DB))
        try:
            names = {name for name, _ in EXPECTED_TIERS}
            rows = con.execute(
                "SELECT memory_type, COUNT(*) FROM memories WHERE active = 1 GROUP BY memory_type"
            ).fetchall()
        finally:
            con.close()
        active = {name: count for name, count in rows if name in names}
        self.assertTrue(active, f"no active notes in any initiative tier (found: {rows})")


if __name__ == "__main__":
    unittest.main()
