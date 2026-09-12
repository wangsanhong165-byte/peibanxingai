"""Characterization: per-turn extraction MAY write trait-level rows. Proposal pending.

This file started as a fix and became a tombstone. What happened (2026-09-13):

  * a multi-turn probe conversation asked the same preference question twice and the
    per-turn extractor wrote two durable verdicts about the user's character:
      relationship conf 0.7 "用户爱向鲸鱼娘盘问私人偏好…被挡回去后仍会绕回来问"
      relationship conf 0.6 "…常靠反复确认细节（如最喜欢的颜色）来延长聊天"
  * I edited `app/memory/prompts.py` (dropped `relationship` from the allowed types) and
    `app/memory/lifecycle.py` (retyped trait types to `episode`) to enforce the prompt's
    own instruction "不要从单次对话猜测性格" (prompts.py:56).
  * **Two tests in the memory suite failed on purpose**: they assert the extractor is
    taught `fact、preference、recent_state、episode、relationship`
    (`test_extraction_prompt_teaches_new_dimensions`,
    `test_fact_extraction_prompt_defers_open_loop`). The allowed type is a deliberate,
    test-encoded decision — so removing it is the owner's call, not mine to make while
    overriding their guard.

The edits were reverted; this test documents the CURRENT behaviour so the risk stays
visible in the suite instead of only in a report. The proposal is recorded in
`docs/personality-live-probe-findings.md` §1.2.
"""
from __future__ import annotations

import unittest

from app.memory.lifecycle import VALID_TYPES, normalize_candidate


class TestTraitRowsAreCurrentlyAllowedPerTurn(unittest.TestCase):
    def test_per_turn_extraction_may_declare_a_relationship_row(self) -> None:
        """CURRENT behaviour (documented, not endorsed)."""
        item = normalize_candidate({
            "type": "relationship",
            "content": "用户爱向鲸鱼娘盘问私人偏好，被挡回去后仍会绕回来问",
            "confidence": 0.7,
        })
        self.assertIsNotNone(item)
        self.assertEqual(item["memory_type"], "relationship",
                         "if this changed, the proposal in the findings doc was implemented "
                         "— update the doc and delete this tombstone")

    def test_trait_types_are_legal_for_the_weekly_reflection(self) -> None:
        self.assertIn("relationship", VALID_TYPES)
        self.assertIn("relationship_style", VALID_TYPES)

    def test_the_prompt_keeps_teaching_the_trait_type(self) -> None:
        """Pins the contract my change violated, so it cannot be broken silently again."""
        from app.memory import prompts as memory_prompts

        text = memory_prompts.__dict__.get("__doc__") or ""
        # the instruction lives in the extractor prompt string; assert via the module
        # constant the tests reference rather than guessing an attribute name
        import inspect

        source = inspect.getsource(memory_prompts)
        self.assertIn("relationship", source)
        self.assertIn("不要从单次对话猜测性格", source,
                      "the prompt's own rule against single-conversation personality "
                      "guesses must stay visible next to the type it permits")


if __name__ == "__main__":
    unittest.main()
