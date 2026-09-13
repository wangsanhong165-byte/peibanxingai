"""Guard for the memory-side persona leak and for the screenshot-derived "user facts".

Two failure modes this pins, both measured on the live store:
  * a memory row describing HER as an AI/助手 (`用户曾误以为AI生气了`, id=174) — rewritten by
    scripts/memory_persona_cleanup.py, and the prompt side fixed in app/memory/prompts.py;
  * a memory row recording something only visible in a screenshot she saw
    (`他还在跟 protocol.error、ping/pong 死磕`, id=344) — mechanism fixed in extractor/prompts.

`plan()` is pure (rows in, actions out), so the classification can be tested without
touching the real database: a leak must be rewritten, the user's own "AI 项目" vocabulary
must be left alone, and already-inactive rows must not fail the guard.
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load():
    path = ROOT / "scripts" / "memory_persona_cleanup.py"
    spec = importlib.util.spec_from_file_location("memory_persona_cleanup", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["memory_persona_cleanup"] = module
    spec.loader.exec_module(module)
    return module


def _row(mid: int, content: str, active: bool = True) -> dict:
    return {"id": mid, "memory_type": "fact", "content": content, "active": int(active),
            "confidence": 0.8}


class TestCleanupPlanning(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m = _load()

    def test_persona_leak_is_rewritten_to_the_character_name(self) -> None:
        actions = self.m.plan([_row(174, "用户曾误以为AI生气了，主动道歉求原谅")])
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["kind"], "leak")
        self.assertIn("鲸鱼娘", actions[0]["after"])
        self.assertNotIn("AI", actions[0]["after"])

    def test_every_leak_pattern_is_applied_not_just_the_first(self) -> None:
        actions = self.m.plan([_row(361, "用户和助手聊天时故意开玩笑逗它")])
        after = actions[0]["after"]
        self.assertNotIn("助手", after)
        self.assertNotIn("逗它", after)

    def test_the_users_own_ai_vocabulary_is_left_alone(self) -> None:
        actions = self.m.plan([_row(187, "用户在做…渲染管线、AI妹妹语音、冷笑话等项目")])
        self.assertEqual(actions, [], "'AI' as the user's own subject is not a persona leak")

    def test_screenshot_derived_rows_are_flagged_for_deactivation(self) -> None:
        actions = self.m.plan([_row(344, "他还在跟 protocol.error、ping/pong 死磕")])
        self.assertEqual(actions[0]["kind"], "screen")

    def test_inactive_rows_do_not_count_as_a_live_problem(self) -> None:
        """A guard that stays red because of harmless history is not a guard."""
        actions = self.m.plan([_row(361, "用户和助手聊天时逗它", active=False)])
        self.assertTrue(actions, "still reported for tidiness")
        self.assertFalse(actions[0]["active"], "but not counted as live")

    def test_clean_rows_produce_no_actions(self) -> None:
        self.assertEqual(self.m.plan([_row(1, "用户偏好海蓝色")]), [])


if __name__ == "__main__":
    unittest.main()
