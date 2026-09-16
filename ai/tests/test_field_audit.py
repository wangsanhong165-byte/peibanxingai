"""Tests for the field auditors (they are new and otherwise unguarded).

The user's instruction was "不仅是文字，llm输出的所有字段都留意一下看看合不合理" — these
tests pin what "reasonable" means so the auditors cannot quietly stop auditing.
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def _load():
    sys.path.insert(0, str(ROOT))
    path = ROOT / "scripts" / "personality_field_audit.py"
    spec = importlib.util.spec_from_file_location("personality_field_audit", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["personality_field_audit"] = module
    spec.loader.exec_module(module)
    return module


CAPS = {"model": "shirone", "emotions": {"pout", "happy", "sad", "calm", "surprised"},
        "behaviors": {"speak", "comfort", "disagree", "nod"}, "emotion_map": {}}


def _fields(**over):
    base = {"emotion": "pout", "behavior": "speak", "leak": None, "energy": 0.6,
            "intensity": 0.6, "attention": "user", "durationMs": 1000,
            "naturalVAD": {"valence": -0.3, "arousal": 0.05, "dominance": -0.35},
            "contextTags": []}
    base.update(over)
    return base


class TestCrossFieldAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.m = _load()

    def _kinds(self, fields, **kw):
        return {(f.field, f.kind): f.ok for f in self.m.audit_turn(fields, capabilities=CAPS, **kw)}

    def test_consistent_fields_pass(self) -> None:
        results = self._kinds(_fields(), polarity="negative", text="哼，不理你了")
        self.assertTrue(all(results.values()), [k for k, ok in results.items() if not ok])

    def test_emotion_outside_the_model_palette_is_flagged(self) -> None:
        results = self._kinds(_fields(emotion="laughing"))
        self.assertFalse(results[("emotion", "in_model_palette")])

    def test_behavior_outside_the_model_palette_is_flagged(self) -> None:
        results = self._kinds(_fields(behavior="cartwheel"))
        self.assertFalse(results[("behavior", "in_model_palette")])

    def test_vad_sign_disagreeing_with_emotion_is_flagged(self) -> None:
        results = self._kinds(_fields(naturalVAD={"valence": 0.4, "arousal": 0.3, "dominance": 0.1}))
        self.assertFalse(results[("naturalVAD", "valence_sign_matches_emotion")])

    def test_a_compound_emotion_is_the_required_leak_encoding(self) -> None:
        """A compound with no separate leak is correct; only double-encoding is not.

        Until 2026-09-16 the auditor flagged a compound BOTH with and without a
        separate leak, so no output could ever satisfy it. The protocol requires
        口是心非 as "surface>truth" and the interpreter splits it
        (response_interpreter.py:179-180), so the compound form is the correct one.
        """
        required = self._kinds(_fields(emotion="pout>happy", leak=None))
        self.assertNotIn(("leak", "compound_should_split_into_leak"), required)
        self.assertNotIn(("leak", "leak_with_compound_surface"), required)

        doubled = self._kinds(_fields(emotion="pout>happy", leak="happy"))
        self.assertFalse(doubled[("leak", "leak_with_compound_surface")])

    def test_empty_string_leak_is_flagged(self) -> None:
        """Found by eye in the 2026-09-13 tease transcript: `leak=""` vs `leak=None`."""
        results = self._kinds(_fields(leak=""))
        self.assertFalse(results[("leak", "consistent_representation")])

    def test_emotion_that_contradicts_the_moment_is_flagged(self) -> None:
        results = self._kinds(_fields(emotion="joyful"), polarity="grief")
        self.assertFalse(results[("emotion", "fits_input:grief")])

    def test_a_good_news_turn_may_be_joyful(self) -> None:
        results = self._kinds(_fields(emotion="joyful", naturalVAD={"valence": 0.8, "arousal": 0.7, "dominance": 0.35}),
                              polarity="positive")
        self.assertTrue(results[("emotion", "fits_input:positive")])

    def test_duration_out_of_range_for_the_text_is_flagged(self) -> None:
        results = self._kinds(_fields(durationMs=20000), text="短")
        self.assertFalse(results[("durationMs", "plausible_for_length")])

    def test_series_reports_emotion_range(self) -> None:
        rows = [{"performance": {"emotion": "pout", "energy": 0.6, "behavior": "speak"}},
                {"performance": {"emotion": "pout", "energy": 0.6, "behavior": "speak"}}]
        result = self.m.audit_series(rows)
        flag = {f["kind"]: f["ok"] for f in result["findings"]}
        self.assertFalse(flag["range_used"], "two identical emotions is not a range")
        self.assertFalse(flag["not_only_speak"], "always-speak is worth flagging")


if __name__ == "__main__":
    unittest.main()
