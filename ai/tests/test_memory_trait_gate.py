"""Traits need a week; one conversation may only contribute an episode.

The per-turn extractor used to be allowed to emit `relationship` / `relationship_style`
rows. Measured 2026-09-13 (multi-turn probe): one scripted conversation that asked the
same preference question twice produced two durable verdicts about the user's character:

    relationship conf 0.7 "用户爱向鲸鱼娘盘问私人偏好…被挡回去后仍会绕回来问"
    relationship conf 0.6 "…常靠反复确认细节（如最喜欢的颜色）来延长聊天"

The extractor prompt already forbade guessing personality from a single conversation
while listing `relationship` as an allowed type — an instruction nothing enforced.
Enforced now in `lifecycle.normalize_candidate`; the weekly reflection keeps writing
those types (it goes through `store.upsert_memory` directly, not through here).
"""
from __future__ import annotations

import unittest

from app.memory.lifecycle import VALID_TYPES, normalize_candidate


def _candidate(memory_type: str, content: str = "用户爱向鲸鱼娘盘问私人偏好，被挡回去后仍会绕回来问") -> dict:
    return {"type": memory_type, "content": content, "confidence": 0.7}


class TestTraitRowsAreRetyped(unittest.TestCase):
    def test_relationship_becomes_an_event_not_a_verdict(self) -> None:
        item = normalize_candidate(_candidate("relationship"))
        self.assertIsNotNone(item)
        self.assertEqual(item["memory_type"], "episode")
        self.assertIn("盘问私人偏好", item["content"], "the observation itself is kept")

    def test_relationship_style_is_retyped_too(self) -> None:
        item = normalize_candidate(_candidate("relationship_style", "对他要更主动地催他去睡觉"))
        self.assertIsNotNone(item)
        self.assertEqual(item["memory_type"], "episode")

    def test_ordinary_types_are_untouched(self) -> None:
        cases = {
            "fact": "用户在做一个 Aurora 陪伴项目",
            "recent_state": "用户最近在调 Live2D 参数",
            "episode": "用户今天下午演示了一次换装",
            "preference": "用户喜欢白米饭",
        }
        for declared, content in cases.items():
            with self.subTest(declared=declared):
                item = normalize_candidate({"type": declared, "content": content, "confidence": 0.8})
                self.assertIsNotNone(item)
                self.assertEqual(item["memory_type"], declared)

    def test_trait_types_stay_legal_for_the_weekly_reflection(self) -> None:
        """Reflection writes through the store, not through here; its types must remain
        valid or its rows would be rejected as unknown."""
        self.assertIn("relationship", VALID_TYPES)
        self.assertIn("relationship_style", VALID_TYPES)

    def test_stable_key_follows_the_retyped_type(self) -> None:
        item = normalize_candidate(_candidate("relationship"))
        self.assertTrue(item["stable_key"].startswith("episode:"),
                        f"stable_key must not claim the trait type: {item['stable_key']}")


if __name__ == "__main__":
    unittest.main()
