"""Tests for the initiative CONTEXT-LINKAGE fix (2026-09-12).

The user's complaint was linkage, not cadence, and the measurement backed them:
initiative replies shared content with the user's last message in only ~8% of cases
(normal replies ~36%), and the topic note itself was lexically detached from it
100% of the time — because the topic is always a memory note, selected with no
relevance check against the live conversation.

Fix under test: when he spoke recently, the prompt switches to "pick up the thread"
and demotes the note to a reason rather than a line to recite. When nobody has
spoken for a while, the old note-driven shape is preserved exactly — that mode
("you still owe me that dessert") was never the problem.
"""
from __future__ import annotations

import pathlib
import re
import unittest

from app.runtime.prompts import build_initiative_prompt
from app.runtime.runtime import CharacterRuntime

NOTE = "用户今天反复只说'你好'，没有展开具体话题。"


def _prompt(continue_thread: bool) -> str:
    return build_initiative_prompt(
        "follow_up", NOTE, activity="coding", app_name="code",
        language="zh", recent_conversation="User: 我说的是你，电子幽灵",
        current_time="2026年9月12日 星期六 23:20", continue_thread=continue_thread,
    )


class TestPromptModes(unittest.TestCase):
    def test_idle_mode_is_unchanged(self) -> None:
        """Breaking a silence with a memory thread is the correct behaviour."""
        text = _prompt(False)
        self.assertIn(f"要提及的话题: {NOTE}", text)
        self.assertNotIn("别复述它", text)

    def test_continue_thread_demotes_the_note(self) -> None:
        text = _prompt(True)
        self.assertNotIn("要提及的话题:", text, "the note must stop being a line to recite")
        self.assertIn("只是由来", text)
        self.assertIn(NOTE, text, "the note is still shown, as a reason")

    def test_continue_thread_requires_picking_up_the_thread(self) -> None:
        text = _prompt(True)
        self.assertIn("先接住最近对话里悬着的一点", text)
        self.assertIn("别重复你上一轮已经说过的话", text)

    def test_both_modes_keep_the_temporal_and_activity_anchors(self) -> None:
        for flag in (True, False):
            with self.subTest(continue_thread=flag):
                text = _prompt(flag)
                self.assertIn("2026年9月12日 星期六 23:20", text)
                self.assertIn("用户状态: 在写代码", text)
                self.assertIn("电子幽灵", text, "the live thread must be visible in both modes")


class TestModeSelection(unittest.TestCase):
    def _runtime(self, window: float = 600.0) -> CharacterRuntime:
        runtime = CharacterRuntime.__new__(CharacterRuntime)
        runtime._initiative_continue_thread_seconds = window
        runtime.initiative_checker = None
        return runtime

    class _Checker:
        def __init__(self, last: float) -> None:
            self._last_interaction = last

    def test_recent_user_activity_switches_to_thread_mode(self) -> None:
        import time

        runtime = self._runtime()
        runtime.initiative_checker = self._Checker(time.time() - 30)
        self.assertTrue(runtime._initiative_continue_thread("User: 电子幽灵"))

    def test_long_silence_keeps_note_mode(self) -> None:
        import time

        runtime = self._runtime()
        runtime.initiative_checker = self._Checker(time.time() - 3600)
        self.assertFalse(runtime._initiative_continue_thread("User: 电子幽灵"))

    def test_no_history_or_no_checker_is_note_mode(self) -> None:
        import time

        runtime = self._runtime()
        runtime.initiative_checker = self._Checker(time.time() - 30)
        self.assertFalse(runtime._initiative_continue_thread(""))
        runtime.initiative_checker = None
        self.assertFalse(runtime._initiative_continue_thread("User: x"))

    def test_window_is_configurable(self) -> None:
        import time

        runtime = self._runtime(window=10.0)
        runtime.initiative_checker = self._Checker(time.time() - 30)
        self.assertFalse(runtime._initiative_continue_thread("User: x"))

    def test_wiring_is_present(self) -> None:
        """A prompt branch nobody passes is dead code.

        The invariant is not the exact call shape (it moved from an inline call to a
        local variable when topic selection started sharing the same decision): the
        mode passed to the prompt must come from `_initiative_continue_thread`, and
        the same flag must gate whether topic selection is told the live thread.
        """
        source = (pathlib.Path(__file__).resolve().parents[1]
                  / "app" / "runtime" / "runtime.py").read_text("utf-8")
        self.assertIn("continue_thread=continue_thread,", source,
                      "the prompt must receive the computed mode")
        self.assertRegex(source, r"continue_thread = self\._initiative_continue_thread\(")
        self.assertIn("may_raise_note = self._initiative_may_raise_note(continue_thread, thread_texts)",
                      source, "the same decision must gate whether a memory note is raised")
        self.assertIn("if store is not None and may_raise_note:", source,
                      "the selector must not be consulted mid-conversation")


if __name__ == "__main__":
    unittest.main()
