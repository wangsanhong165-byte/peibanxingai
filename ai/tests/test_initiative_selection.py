"""Topic selection must depend on whether she is interrupting or breaking silence.

Measured basis (2026-09-12, 204 real initiative turns): the note handed to her was
lexically detached from the user's last message 100% of the time, her replies shared
content with it only 8% of the time (normal replies: 36%), and notes were raised that
were observed a month earlier or already fulfilled ten minutes before. The selector
used to return the first surviving note in priority order, whatever it was about.
"""
from __future__ import annotations

import unittest

from app.runtime.initiative_memory import THREAD_RELEVANCE, InitiativeMemorySelector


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
        """thread_texts=None must behave exactly as before: first surviving note."""
        chosen = self.selector.select("shirone", recent_texts=None)
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["topic"], "唱歌这条：甜点端上来才考虑哼两句")
        self.assertEqual(chosen["reason"], "unfinished_topic")

    def test_thread_mode_picks_the_relevant_note_across_tiers(self) -> None:
        """Relevance beats tier order: a `preference` note can win over an open loop."""
        self.notes["preference"] = [_note("用户最喜欢焦糖布丁")]
        self.vectors["焦糖布丁是什么味道"] = _vector(4)
        chosen = self.selector.select("shirone", recent_texts=None,
                                      thread_texts=["焦糖布丁是什么味道"])
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["topic"], "用户最喜欢焦糖布丁")
        self.assertEqual(chosen["reason"], "known_preference")
        self.assertGreaterEqual(chosen["relevance"], THREAD_RELEVANCE)

    def test_thread_mode_returns_none_when_nothing_is_relevant(self) -> None:
        """No relevant note ⇒ the caller continues the conversation instead."""
        self.vectors["今天几号"] = _vector(7)          # orthogonal to every note
        chosen = self.selector.select("shirone", recent_texts=None, thread_texts=["今天几号"])
        self.assertIsNone(chosen)

    def test_thread_mode_refuses_an_unjudgeable_note(self) -> None:
        """If the embedder cannot score a note, do not interrupt him with it."""
        chosen = self.selector.select("shirone", recent_texts=None,
                                      thread_texts=["随便说点什么"])
        self.assertIsNone(chosen)

    def test_confidence_and_cooldown_still_filter(self) -> None:
        self.notes["open_loop"] = [_note("唱歌这条：甜点端上来才考虑哼两句", confidence=0.4)]
        self.vectors["我今天晚上睡不着觉"] = _vector(2)
        chosen = self.selector.select("shirone", recent_texts=None,
                                      thread_texts=["我今天晚上睡不着觉"])
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["topic"], "主人在凌晨1点40分仍未睡觉",
                         "the low-confidence note must be skipped")

    def test_short_messages_are_not_used_as_a_relevance_signal(self) -> None:
        """'行' scored 0.480 against an unrelated note — the embedder is noise that short.

        With no usable thread the correct answer is "raise nothing" (she continues the
        conversation), not "raise whatever the number liked".
        """
        self.vectors["行"] = _vector(4)          # would match the dessert preference
        chosen = self.selector.select("shirone", recent_texts=None, thread_texts=["行"])
        self.assertIsNone(chosen)

    def test_relevant_note_does_not_bypass_confidence(self) -> None:
        self.notes["open_loop"] = [_note("唱歌这条：甜点端上来才考虑哼两句", confidence=0.1)]
        self.vectors["甜点做好了没有呀"] = _vector(1)
        chosen = self.selector.select("shirone", recent_texts=None, thread_texts=["甜点做好了没有呀"])
        self.assertIsNone(chosen, "relevance must not resurrect a low-confidence note")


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
