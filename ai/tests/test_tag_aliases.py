"""The tags the model invents must reach the frontend policy — but only where the meaning
genuinely corresponds.

Measured 2026-09-13 over 270 production turns: the model emits 70 tags of its own while
only 12% of turns carry one of the 7 the frontend policy acts on. The alias table in
`character_intent._TAG_ALIASES` translates the model's vocabulary (深夜/late_night/关心/…)
into the policy's, and only for clear semantic matches.
"""
from __future__ import annotations

import unittest

from app.runtime.character_intent import CONTEXT_TAGS, CharacterIntent, _TAG_ALIASES


def _intent(tags: list[str]) -> CharacterIntent:
    return CharacterIntent.from_llm_segment(
        {"text": "嗯。", "emotion": "calm", "behavior": "speak", "contextTags": tags},
        allowed_emotions=("calm", "happy", "pout"),
    )


class TestTagAliases(unittest.TestCase):
    def test_late_night_becomes_an_actionable_tag(self) -> None:
        intent = _intent(["late_night"])
        self.assertIn("whisper", intent.context_tags, "the policy must be able to act on it")
        self.assertIn("late_night", intent.context_tags, "the original stays: it is informative")

    def test_chinese_late_night_variants_map(self) -> None:
        for tag in ("深夜", "深夜闲聊", "熬夜", "late-night", "night"):
            with self.subTest(tag=tag):
                self.assertIn("whisper", _intent([tag]).context_tags)

    def test_comfort_and_heavy_moods_map(self) -> None:
        self.assertIn("reassuring", _intent(["关心"]).context_tags)
        self.assertIn("somber", _intent(["难过"]).context_tags)
        self.assertIn("formal", _intent(["严肃"]).context_tags)

    def test_unknown_tags_are_left_alone(self) -> None:
        intent = _intent(["teasing", "screenshot", "praise"])
        self.assertEqual(set(intent.context_tags), {"teasing", "screenshot", "praise"})

    def test_aliases_survive_the_eight_tag_cap(self) -> None:
        """The actionable tag must not be crowded out by the model's own vocabulary."""
        noise = [f"tag{i}" for i in range(10)]
        intent = _intent(noise + ["深夜"])
        self.assertIn("whisper", intent.context_tags)
        self.assertLessEqual(len(intent.context_tags), 8)

    def test_every_alias_target_is_a_policy_tag(self) -> None:
        """A mapping to a tag the policy ignores would be pointless noise."""
        for source, targets in _TAG_ALIASES.items():
            for target in targets:
                with self.subTest(source=source, target=target):
                    self.assertIn(target, CONTEXT_TAGS)

    def test_no_self_mapping(self) -> None:
        for source, targets in _TAG_ALIASES.items():
            self.assertNotIn(source, targets, f"{source} maps to itself")

    def test_the_raw_segment_is_not_mutated(self) -> None:
        """The trace's two tag views must stay distinct.

        `response.segments[].contextTags` is what the MODEL emitted;
        `performance.contextTags` is the intent the backend built (aliases included). If
        the raw dict were mutated, a backend alias would be indistinguishable from the
        model learning the whitelist, and every report metric that counts the model's own
        vocabulary would silently inflate.
        """
        segment = {"text": "嗯。", "emotion": "calm", "behavior": "speak", "contextTags": ["深夜"]}
        intent = CharacterIntent.from_llm_segment(
            segment, allowed_emotions=("calm", "happy", "pout")
        )
        self.assertEqual(segment["contextTags"], ["深夜"], "the raw view must stay raw")
        self.assertIn("whisper", intent.context_tags)

    def test_existing_behaviour_without_tags_is_unchanged(self) -> None:
        intent = _intent([])
        self.assertEqual(intent.context_tags, ())


if __name__ == "__main__":
    unittest.main()
