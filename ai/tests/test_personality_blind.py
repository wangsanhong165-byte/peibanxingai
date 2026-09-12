"""Tests for the blind A/B sheet generator.

The load-bearing property is ANONYMITY: if the words `flat` / `landed` (or any
other arm identity) reach the sheet, the blunting is worthless and the human's
judgement is contaminated. That is asserted directly, not implied.
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load():
    path = ROOT / "scripts" / "personality_blind.py"
    spec = importlib.util.spec_from_file_location("personality_blind", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _entry(input_text: str, reply: str, **perf) -> dict:
    performance = {
        "emotion": "happy", "leak": None, "behavior": "speak",
        "attention": "user", "energy": 0.5, "intensity": 0.5,
    }
    performance.update(perf)
    return {
        "input": input_text,
        "reply": reply,
        "performance": performance,
        "segments": [{"emotion": performance["emotion"], "energy": performance["energy"],
                      "intensity": performance["intensity"], "attention": performance["attention"]}],
        "warnings": [],
    }


class TestObjectiveFlags(unittest.TestCase):
    def setUp(self) -> None:
        self.module = _load()

    def test_clean_reply_has_no_flags(self) -> None:
        # non-default energy/intensity, or O6 legitimately fires
        self.assertEqual(
            self.module.objective_flags(
                _entry("你好", "你好呀，今天过得怎么样？", energy=0.7, intensity=0.6)
            ),
            [],
        )

    def test_flags_are_leads_not_verdicts(self) -> None:
        cases = {
            "latin": ("This is fine 今天天气不错哦", "O1"),
            "stage": ("哼，我歪了歪头看着你，才不理你呢。", "O3"),
            "ai": ("我是人工智能，不能这样做。", "O4"),
            "claim": ("我已经看到你屏幕上的内容了。", "O5"),
            "long": ("很长的回复" * 40, "O2"),
        }
        for name, (reply, needle) in cases.items():
            with self.subTest(case=name):
                flags = self.module.objective_flags(_entry("x", reply))
                self.assertTrue(any(f.startswith(needle) for f in flags), flags)

    def test_all_default_energy_is_flagged(self) -> None:
        flags = self.module.objective_flags(_entry("x", "嗯。", energy=0.5))
        self.assertTrue(any("energy 全为 0.5" in f for f in flags), flags)
        flags = self.module.objective_flags(_entry("x", "嗯。", energy=0.7))
        self.assertFalse(any("energy 全为 0.5" in f for f in flags), flags)

    def test_compound_emotion_and_leak_are_surfaced_for_c3(self) -> None:
        compound = _entry("x", "哼，才没有呢。", emotion="pout>happy")
        compound["segments"][0]["emotion"] = "pout>happy"
        self.assertTrue(any(f.startswith("C3") for f in self.module.objective_flags(compound)))
        leaked = _entry("x", "哼，才没有呢。", leak="happy")
        self.assertTrue(any("C3 leak=happy" in f for f in self.module.objective_flags(leaked)))


class TestBlindSheet(unittest.TestCase):
    """NOTE: the fixtures must NOT name the arms in their reply text.

    A first version used `平臂回复N` / `改臂回复N` and the anonymity assertion
    fired on its own fixture — the sheet was clean and the TEST was leaking. Keep
    fixture payloads neutral so the assertion tests the script, not the fixture.
    """

    def setUp(self) -> None:
        self.module = _load()
        self.tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.flat = [_entry(f"输入{i}", f"repA{i}") for i in range(6)]
        self.landed = [_entry(f"输入{i}", f"repB{i}", energy=0.7) for i in range(6)]
        self.flat_path = self.tmp / "flat.json"
        self.landed_path = self.tmp / "landed.json"
        self.flat_path.write_text(json.dumps(self.flat, ensure_ascii=False), "utf-8")
        self.landed_path.write_text(json.dumps(self.landed, ensure_ascii=False), "utf-8")

    def test_sheet_never_leaks_arm_identity(self) -> None:
        sheet, key = self.module.build(self.flat_path, self.landed_path, seed=7, limit=6)
        for forbidden in ("flat", "landed"):
            self.assertNotIn(forbidden, sheet, f"sheet leaked {forbidden!r} — blinding is void")
        # The key, by contrast, must be usable.
        self.assertEqual(len(key["pairs"]), 6)
        for pair in key["pairs"]:
            self.assertEqual({pair["X"], pair["Y"]}, {"flat", "landed"})

    def test_both_arms_are_present_and_labelled_x_y(self) -> None:
        sheet, _key = self.module.build(self.flat_path, self.landed_path, seed=7, limit=6)
        self.assertEqual(sheet.count("### X 臂"), 6)
        self.assertEqual(sheet.count("### Y 臂"), 6)
        # each arm's reply appears exactly once, under an opaque label
        for i in range(6):
            self.assertEqual(sheet.count(f"repA{i}"), 1)
            self.assertEqual(sheet.count(f"repB{i}"), 1)

    def test_same_seed_is_reproducible(self) -> None:
        first_sheet, first_key = self.module.build(self.flat_path, self.landed_path, seed=11, limit=6)
        second_sheet, second_key = self.module.build(self.flat_path, self.landed_path, seed=11, limit=6)
        self.assertEqual(first_sheet, second_sheet)
        self.assertEqual(first_key, second_key)

    def test_shuffling_actually_happens(self) -> None:
        """With 10 pairs, an all-`flat`-on-X arrangement has probability 1/1024."""
        big_flat = self.tmp / "flat10.json"
        big_landed = self.tmp / "landed10.json"
        big_flat.write_text(json.dumps([_entry(f"i{n}", f"a{n}") for n in range(10)], ensure_ascii=False), "utf-8")
        big_landed.write_text(json.dumps([_entry(f"i{n}", f"b{n}") for n in range(10)], ensure_ascii=False), "utf-8")
        _sheet, key = self.module.build(big_flat, big_landed, seed=20260912, limit=10)
        x_arms = {pair["X"] for pair in key["pairs"]}
        self.assertEqual(x_arms, {"flat", "landed"}, "shuffle produced a fixed side")


if __name__ == "__main__":
    unittest.main()
