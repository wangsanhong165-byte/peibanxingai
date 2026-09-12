"""When may a memory note be raised? (the design the evidence settled on)

Two candidate designs were built and measured on 4 real exchanges whose preceding
user message had content (semantic linkage of her reply to that message; ordinary
replies land at 0.487):

    continue the thread                 0.480
    raise a relevance-filtered note     0.419
    raise the old unfiltered note       0.430

The sophisticated one lost. The reason it cannot be tuned into winning: the note
that helped most (reply 0.692) and the one that hurt most (reply 0.334) scored the
SAME relevance (0.562), so no cosine floor separates them.

Hence: while he is mid-conversation she continues it; a note is only raised when
there is nothing to continue (a silence, or a contentless message like "行").
"""
from __future__ import annotations

import unittest

from app.runtime.initiative_memory import MIN_THREAD_CHARS
from app.runtime.runtime import CharacterRuntime


class TestMayRaiseNote(unittest.TestCase):
    def _runtime(self) -> CharacterRuntime:
        return CharacterRuntime.__new__(CharacterRuntime)

    def test_silence_still_raises_a_note(self) -> None:
        """Breaking a silence with a memory thread is correct behaviour."""
        self.assertTrue(self._runtime()._initiative_may_raise_note(False, []))

    def test_mid_conversation_does_not_raise_a_note(self) -> None:
        runtime = self._runtime()
        self.assertFalse(runtime._initiative_may_raise_note(True, ["可是鲸鱼不是生活在寒带吗"]))
        self.assertFalse(runtime._initiative_may_raise_note(True, ["行", "我们来玩底线测试吧"]))

    def test_contentless_message_still_may_raise_a_note(self) -> None:
        """'行' carries nothing to continue — and similarity is noise at that length."""
        runtime = self._runtime()
        for text in ("行", "hi", "对", "真的吗"):
            with self.subTest(text=text):
                self.assertTrue(runtime._initiative_may_raise_note(True, [text]))

    def test_threshold_is_exactly_min_thread_chars(self) -> None:
        runtime = self._runtime()
        short = "短" * (MIN_THREAD_CHARS - 1)
        long = "长" * MIN_THREAD_CHARS
        self.assertTrue(runtime._initiative_may_raise_note(True, [short]))
        self.assertFalse(runtime._initiative_may_raise_note(True, [long]))

    def test_whitespace_does_not_count_as_content(self) -> None:
        runtime = self._runtime()
        self.assertTrue(runtime._initiative_may_raise_note(True, ["  " * 6]))


class TestSelectorNoLongerScoresRelevance(unittest.TestCase):
    def test_thread_texts_parameter_is_gone(self) -> None:
        """Dead mechanisms rot; the parameter was removed with the design."""
        import inspect

        from app.runtime.initiative_memory import InitiativeMemorySelector

        params = inspect.signature(InitiativeMemorySelector.select).parameters
        self.assertNotIn("thread_texts", params, "the relevance-scored path was removed")
        self.assertIn("recent_texts", params, "freshness suppression stays")


if __name__ == "__main__":
    unittest.main()
