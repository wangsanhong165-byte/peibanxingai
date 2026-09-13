"""A screenshot must not become a fact about the user.

Measured 2026-09-13: a real turn stored `他还在跟 protocol.error、ping/pong 死磕` as a user
fact. That terminal error was only ever visible in HER view of his screen — he never typed
it. The flag that distinguishes such turns already existed (`visual.hasVisionInput`, kept by
store._safe_history_metadata); nothing read it.

These tests pin the two halves of the fix:
  * the turn label fed to the rolling summary carries `[带截图]`;
  * the summarizer and the fact splitter both state that screenshot content is not the
    user's own words.
"""
from __future__ import annotations

import unittest

from app.memory.extractor import _carried_screen_frame, _turn_label
from app.memory.prompts import system_fact_extraction, system_rolling_summary

VISION_TURN = {
    "id": 1, "role": "user", "content": "你看这个报错", "created_at": "2026-09-13T14:24:00",
    "metadata": {"visual": {"hasVisionInput": True, "imageCount": 1}},
}
PLAIN_TURN = {
    "id": 2, "role": "user", "content": "我今天有点累", "created_at": "2026-09-13T14:25:00",
    "metadata": {},
}


class TestScreenFrameTagging(unittest.TestCase):
    def test_vision_turn_is_detected(self) -> None:
        self.assertTrue(_carried_screen_frame(VISION_TURN))

    def test_plain_turns_are_not_flagged(self) -> None:
        for turn in (PLAIN_TURN, {"role": "user", "content": "x"}, {"metadata": {"visual": {}}}):
            with self.subTest(turn=turn):
                self.assertFalse(_carried_screen_frame(turn))

    def test_label_carries_the_marker(self) -> None:
        self.assertIn("[带截图]", _turn_label(VISION_TURN, "鲸鱼娘"))
        self.assertNotIn("[带截图]", _turn_label(PLAIN_TURN, "鲸鱼娘"))

    def test_label_does_not_call_the_character_an_ai(self) -> None:
        """The old fallback label was literally "AI" when the card name was missing."""
        label = _turn_label({"role": "assistant", "content": "嗯", "created_at": ""}, "")
        self.assertNotIn("AI", label)
        self.assertIn("她", label)


class TestPromptsCarryTheRule(unittest.TestCase):
    def test_summary_prompt_documents_the_screenshot_rule(self) -> None:
        prompt = system_rolling_summary("鲸鱼娘")
        self.assertIn("[带截图]", prompt)
        self.assertIn("不是用户的事实", prompt)

    def test_fact_extraction_prompt_documents_the_screenshot_rule(self) -> None:
        prompt = system_fact_extraction()
        self.assertIn("[带截图]", prompt)
        self.assertIn("不是用户的事实", prompt)


if __name__ == "__main__":
    unittest.main()
