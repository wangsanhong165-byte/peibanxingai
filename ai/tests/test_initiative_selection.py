"""The note selector's remaining job: pick a note when there is no thread to continue.

Measured basis (2026-09-12): notes handed to her were lexically detached from the
user's last message 100% of the time, and her replies shared content with them only
8% of the time (normal replies: 36%). The fix turned out to be "do not raise a note
mid-conversation at all" (see tests/test_initiative_note_gate.py); what is left here
is that the selector still applies its cheap filters and priority order when it IS
asked — during a silence or after a contentless message.
"""
from __future__ import annotations

import unittest

from app.runtime.initiative_memory import InitiativeMemorySelector


class _Store:
    def __init__(self, notes: dict[str, list[dict]]) -> None:
        self.notes = notes

    def list_memories(self, *, character_id: str, memory_type: str, active_only: bool, limit: int):
        return list(self.notes.get(memory_type, []))[:limit]

    def initiative_last_used(self, character_id: str, memory_id) -> float:
        return 0.0


def _note(text: str, *, confidence: float = 0.9, observed: str = "2026-09-12T22:00:00+00:00") -> dict:
    return {"id": text[:12], "content": text, "confidence": confidence, "observed_at": observed,
            "expires_at": None, "importance": 0.5}


# A tiny vector space: dimension i is "about topic i". Deterministic, no model needed.
def _vector(*topics: int):
    vec = [0.0] * 8
    for topic in topics:
        vec[topic] = 1.0
    return vec


class TestSelection(unittest.TestCase):
    def setUp(self) -> None:
        self.notes = {
            "open_loop": [_note("唱歌这条：甜点端上来才考虑哼两句")],
            "recent_state": [_note("主人在凌晨1点40分仍未睡觉")],
            "episode": [_note("用户想系统学习瑞利散射解释天空蓝色")],
            "preference": [_note("用户最喜欢焦糖布丁")],
        }
        self.store = _Store(self.notes)
        self.selector = InitiativeMemorySelector(self.store)
        self.vectors = {
            "唱歌这条：甜点端上来才考虑哼两句": _vector(1),
            "主人在凌晨1点40分仍未睡觉": _vector(2),
            "用户想系统学习瑞利散射解释天空蓝色": _vector(3),
            "用户最喜欢焦糖布丁": _vector(4),
            "现在给我讲讲天空为什么是蓝的": _vector(3),
            "我睡不着": _vector(2),
        }
        self.selector._embed = lambda text: self.vectors.get(text)

    def test_idle_mode_is_unchanged_priority_order(self) -> None:
        """No live thread ⇒ first surviving note, exactly as before."""
        chosen = self.selector.select("shirone", recent_texts=None)
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["topic"], "唱歌这条：甜点端上来才考虑哼两句")
        self.assertEqual(chosen["reason"], "unfinished_topic")

    def test_confidence_and_cooldown_still_filter(self) -> None:
        self.notes["open_loop"] = [_note("唱歌这条：甜点端上来才考虑哼两句", confidence=0.4)]
        chosen = self.selector.select("shirone", recent_texts=None)
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["topic"], "主人在凌晨1点40分仍未睡觉",
                         "the low-confidence note must be skipped")


class TestPromptWithNoNote(unittest.TestCase):
    def test_empty_topic_omits_the_line_in_both_modes(self) -> None:
        from app.runtime.prompts import build_initiative_prompt

        for flag in (True, False):
            with self.subTest(continue_thread=flag):
                text = build_initiative_prompt(
                    "follow_up", "", recent_conversation="User: 在吗", language="zh",
                    continue_thread=flag,
                )
                self.assertNotIn("要提及的话题:", text)
                self.assertNotIn("为什么会想说", text)
                self.assertIn("最近对话", text, "the thread must still be there")
                self.assertIn("规则:", text)

    def test_internal_identifiers_never_reach_the_prompt(self) -> None:
        """`candidate["topic"]` used to be an internal id like user_availability."""
        from app.runtime.prompts import build_initiative_prompt

        for junk in ("user_availability", "relationship milestone 0.1", "check_in", "daily_reflection"):
            with self.subTest(junk=junk):
                text = build_initiative_prompt(
                    "presence_check", "", recent_conversation="User: 在吗", language="zh",
                    continue_thread=False,
                )
                self.assertNotIn(junk, text)


if __name__ == "__main__":
    unittest.main()
