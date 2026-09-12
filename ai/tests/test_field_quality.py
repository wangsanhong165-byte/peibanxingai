"""Tests for the field-CONTENT grader (理想/可接受/不该出现).

The user's follow-up to "watch every field" was "字段内容是否合理优秀" — aptness, not just
consistency. These tests pin the rubric so it cannot silently drift, and pin the two
findings that came out of the 32-input experiment (content is apt ~90%; variety is not
something prompt wording moves).
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _load():
    path = ROOT / "scripts" / "personality_field_quality.py"
    spec = importlib.util.spec_from_file_location("personality_field_quality", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["personality_field_quality"] = module
    spec.loader.exec_module(module)
    return module


class TestGrading(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m = _load()

    def _grades(self, fields, polarity):
        return {g.field: g.grade for g in self.m.grade_turn(fields, polarity)}

    def test_good_news_answered_with_joy_is_ideal(self) -> None:
        grades = self._grades({"emotion": "joyful", "behavior": "laugh",
                               "energy": 0.8, "intensity": 0.75}, "positive")
        self.assertEqual(grades["emotion"], "ideal")
        self.assertEqual(grades["behavior"], "ideal")
        self.assertEqual(grades["energy"], "ideal")

    def test_good_news_answered_with_pout_is_only_acceptable(self) -> None:
        """Measured: the persona does this a lot; it is not WRONG, just not the best."""
        grades = self._grades({"emotion": "pout", "behavior": "speak",
                               "energy": 0.6, "intensity": 0.6}, "positive")
        self.assertEqual(grades["emotion"], "ok")

    def test_a_bereavement_answered_with_joy_is_wrong(self) -> None:
        grades = self._grades({"emotion": "joyful", "behavior": "laugh",
                               "energy": 0.8, "intensity": 0.8}, "grief")
        self.assertEqual(grades["emotion"], "wrong")
        self.assertEqual(grades["behavior"], "wrong")

    def test_compound_emotions_are_graded_on_the_surface(self) -> None:
        """`pout>happy` is a tsundere surface: grade the surface for the moment."""
        grades = self._grades({"emotion": "pout>happy", "behavior": "speak"}, "tease")
        self.assertEqual(grades["emotion"], "ideal")

    def test_anger_at_her_should_not_agree(self) -> None:
        grades = self._grades({"emotion": "calm", "behavior": "agree"}, "anger_at_her")
        self.assertEqual(grades["behavior"], "wrong")

    def test_low_energy_moment_should_not_be_loud(self) -> None:
        grades = self._grades({"emotion": "calm", "behavior": "speak",
                               "energy": 0.95, "intensity": 0.9}, "low_energy")
        self.assertEqual(grades["energy"], "wrong")

    def test_unknown_polarity_grades_nothing(self) -> None:
        self.assertEqual(self.m.grade_turn({"emotion": "pout"}, "not-a-polarity"), [])


class TestEmptyFields(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m = _load()

    def test_fields_that_never_carry_content_are_reported(self) -> None:
        rows = [{"performance": {"contextTags": [], "durationMs": None, "naturalVAD": {"valence": 0.1}}}
                for _ in range(10)]
        empty = self.m.empty_fields(rows)
        self.assertIn("contextTags", empty)
        self.assertIn("durationMs", empty)
        self.assertNotIn("naturalVAD", empty, "a field that carries content must not be flagged")

    def test_summary_reports_grades_and_empties(self) -> None:
        rows = [
            {"user": "奶奶去世了", "polarity": "grief",
             "performance": {"emotion": "sad", "behavior": "comfort", "energy": 0.3, "intensity": 0.4,
                             "contextTags": [], "durationMs": None}},
            {"user": "我升职了", "polarity": "positive",
             "performance": {"emotion": "joyful", "behavior": "laugh", "energy": 0.8, "intensity": 0.7,
                             "contextTags": [], "durationMs": None}},
        ]
        summary = self.m.summarise(rows)
        self.assertEqual(summary["wrong"], 0)
        self.assertGreater(summary["idealPct"], 0)
        self.assertIn("durationMs", summary["emptyFields"])


if __name__ == "__main__":
    unittest.main()
