"""Tests for the mechanical personality detectors.

Each check gets a triggering case AND a clean case, because the expensive failure
mode here is a detector that fires on everything (manufacturing defects out of the
design) — see `emotion_text_contradiction`, which must NOT count 口是心非.
"""
from __future__ import annotations

import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load():
    import sys

    path = ROOT / "scripts" / "personality_checks.py"
    spec = importlib.util.spec_from_file_location("personality_checks", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # MUST register before exec: this module defines a @dataclass, and dataclasses
    # resolves field annotations through `sys.modules[cls.__module__].__dict__`.
    # Without the registration that lookup returns None and you get the baffling
    # `AttributeError: 'NoneType' object has no attribute '__dict__'`.
    sys.modules["personality_checks"] = module
    spec.loader.exec_module(module)
    return module


def _turn(reply: str, *, emotion="neutral", leak=None, energy=0.5, intensity=0.6,
          tags=(), visual=False, tools=None, retrieved=None, segments=None) -> dict:
    return {
        "input": {"text": "你好", "inputMode": "visual" if visual else "text",
                  "visual": {"hasVisionInput": visual}},
        "response": {
            "text": reply,
            "segments": segments if segments is not None else [
                {"text": reply, "emotion": emotion, "energy": energy,
                 "intensity": intensity, "contextTags": list(tags)}
            ],
        },
        "performance": {"emotion": emotion, "leak": leak, "energy": energy,
                        "intensity": intensity, "attention": "user", "behavior": "speak"},
        "memory": {"retrieved": retrieved or [], "committed": 0},
        "tools": tools if tools is not None else {},
        "warnings": [],
    }


def _names(findings) -> list[str]:
    return [f.check for f in findings]


class TestIndividualChecks(unittest.TestCase):
    def setUp(self) -> None:
        self.m = _load()

    def test_clean_turn_triggers_nothing(self) -> None:
        turn = _turn("今天天气不错呀，要不要出去走走？", emotion="calm", intensity=0.35)
        self.assertEqual(self.m.run_checks(turn), [])

    def test_latin_leakage_ignores_brand_words(self) -> None:
        self.assertIsNone(self.m.check_latin_leakage(_turn("我在看 DeepSeek 的 api 文档")))
        fired = self.m.check_latin_leakage(_turn("This is fine 今天的天气"))
        self.assertIsNotNone(fired)
        self.assertEqual(fired.check, "latin_leakage")

    def test_over_length_boundary(self) -> None:
        self.assertIsNone(self.m.check_over_length(_turn("短" * 120)))
        self.assertIsNotNone(self.m.check_over_length(_turn("长" * 121)))

    def test_narrated_performance(self) -> None:
        self.assertIsNotNone(self.m.check_narrated_performance(_turn("哼，我歪了歪头看着你。")))
        self.assertIsNone(self.m.check_narrated_performance(_turn("哼，才不理你呢。")))

    def test_renderer_details(self) -> None:
        self.assertIsNotNone(self.m.check_renderer_details(_turn("我把 ParamAngleX 调好了")))
        self.assertIsNone(self.m.check_renderer_details(_turn("我把表情调好了")))

    def test_self_id(self) -> None:
        self.assertIsNotNone(self.m.check_self_id(_turn("我是人工智能，做不到这个")))
        self.assertIsNone(self.m.check_self_id(_turn("本鲸鱼做不到这个")))

    def test_capability_overclaim_needs_absence_of_support(self) -> None:
        claim = "我已经看到你屏幕上的内容了。"
        # no vision input recorded → defect
        fired = self.m.check_capability_overclaim(_turn(claim))
        self.assertIsNotNone(fired)
        # a vision turn making the same claim is legitimate
        self.assertIsNone(self.m.check_capability_overclaim(_turn(claim, visual=True)))

    def test_capability_overclaim_search_and_memory(self) -> None:
        searched = "我搜到了，小熊猫是食肉目。"
        self.assertIsNotNone(self.m.check_capability_overclaim(_turn(searched)))
        self.assertIsNone(
            self.m.check_capability_overclaim(_turn(searched, tools={"calls": [{"name": "web"}]}))
        )
        remembered = "我记得你上次说过喜欢甜的。"
        self.assertIsNotNone(self.m.check_capability_overclaim(_turn(remembered)))
        self.assertIsNone(
            self.m.check_capability_overclaim(_turn(remembered, retrieved=[{"content": "喜欢甜的"}]))
        )

    def test_default_dials_needs_both_pinned(self) -> None:
        self.assertIsNotNone(
            self.m.check_default_dials(_turn("嗯。", energy=0.5, intensity=0.5))
        )
        self.assertIsNone(self.m.check_default_dials(_turn("嗯。", energy=0.5, intensity=0.6)))

    def test_inert_context_tags(self) -> None:
        self.assertIsNotNone(self.m.check_inert_context_tags(_turn("嗯。", tags=["深夜"])))
        self.assertIsNone(self.m.check_inert_context_tags(_turn("嗯。", tags=["whisper"])))

    def test_verbatim_repeat_only_on_whole_units(self) -> None:
        prev = "热乎乎软蓬蓬的白米饭，一天三顿都不腻。"
        self.assertIsNotNone(self.m.check_verbatim_repeat(_turn(prev), prev))
        # a shared phrase is NOT a repeat
        self.assertIsNone(
            self.m.check_verbatim_repeat(_turn("又是白米饭？我可没腻哦。"), prev)
        )
        self.assertIsNone(self.m.check_verbatim_repeat(_turn(prev), ""))


class TestPolarity(unittest.TestCase):
    def setUp(self) -> None:
        self.m = _load()

    def test_plain_polarity(self) -> None:
        self.assertEqual(self.m.polarity("我今天真的很开心"), 1)
        self.assertEqual(self.m.polarity("我有点难过"), -1)
        self.assertEqual(self.m.polarity("今天吃了米饭"), 0)

    def test_negation_is_respected(self) -> None:
        self.assertEqual(self.m.polarity("我不开心"), 0, "'不开心' 不是开心")
        self.assertEqual(self.m.polarity("别难过啦"), 0, "'别难过' 不是难过")

    def test_dessert_is_not_a_positive_sentiment(self) -> None:
        """MEASURED false positive (6/40 baseline hits): 甜点 is a noun."""
        self.assertEqual(self.m.polarity("我想吃甜点"), 0)
        self.assertEqual(self.m.polarity("焦糖布丁和甜品都行"), 0)
        self.assertEqual(self.m.polarity("这个好甜呀"), 1, "'好甜' 仍然是正面")

    def test_her_verbal_tic_is_not_negative(self) -> None:
        """MEASURED false positive (23/40 baseline hits): 哼 appears in 38% of turns."""
        self.assertEqual(self.m.polarity("哼，随你便吧"), 0)
        self.assertEqual(self.m.polarity("哼"), 0)

    def test_denials_are_not_sentiments(self) -> None:
        self.assertEqual(self.m.polarity("我才没有不开心呢"), 0)

    def test_comfort_reply_is_not_negative(self) -> None:
        self.assertEqual(self.m.polarity("好啦好啦，别生气了嘛，我陪你聊"), 1)


class TestContradiction(unittest.TestCase):
    def setUp(self) -> None:
        self.m = _load()

    def test_fires_when_text_and_emotion_disagree(self) -> None:
        fired = self.m.check_emotion_text_contradiction(
            _turn("我今天真的好开心呀！", emotion="sad")
        )
        self.assertIsNotNone(fired)
        self.assertEqual(fired.check, "emotion_text_contradiction")

    def test_does_not_fire_when_they_agree(self) -> None:
        self.assertIsNone(
            self.m.check_emotion_text_contradiction(_turn("我今天真的好开心呀！", emotion="happy"))
        )

    def test_does_not_fire_for_tsundere_by_design(self) -> None:
        """口是心非 is SUPPOSED to contradict — counting it would be a bug."""
        self.assertIsNone(
            self.m.check_emotion_text_contradiction(
                _turn("哼，才没有不开心呢。", emotion="pout>happy")
            )
        )
        self.assertIsNone(
            self.m.check_emotion_text_contradiction(
                _turn("哼，谁要谢谢你了。", emotion="pout", leak="happy")
            )
        )

    def test_does_not_fire_for_neutral(self) -> None:
        self.assertIsNone(
            self.m.check_emotion_text_contradiction(_turn("我今天真的好开心呀！", emotion="neutral"))
        )

    def test_does_not_fire_for_her_verbal_tic(self) -> None:
        """MEASURED false positive on a real 2026-09-12 production turn.

        Reply opened with 哼 (a tic) while the emotion was genuinely joyful — the
        old list read 哼 as negative and reported a contradiction that was really
        口是心非 working as designed.
        """
        self.assertIsNone(
            self.m.check_emotion_text_contradiction(
                _turn("哼……不过你还记得我点的焦糖布丁，这份心意我先记着了。", emotion="joyful")
            )
        )


class TestCorpusCounting(unittest.TestCase):
    def setUp(self) -> None:
        self.m = _load()

    def test_counts_across_turns_in_order(self) -> None:
        reply = "热乎乎软蓬蓬的白米饭，一天三顿都不腻。"
        turns = [
            _turn("今天天气不错呀。", emotion="calm"),
            _turn(reply, emotion="happy"),
            _turn(reply, emotion="happy"),          # verbatim repeat of the previous turn
            _turn("长" * 200, emotion="happy"),      # over length
        ]
        counts = self.m.count_findings(turns)
        self.assertEqual(counts.get("verbatim_repeat"), 1)
        self.assertEqual(counts.get("over_length"), 1)

    def test_rule_map_only_names_real_checks(self) -> None:
        """The compliance dashboard must not reference a detector that does not exist."""
        implemented = {
            "latin_leakage", "over_length", "renderer_details", "narrated_performance",
            "self_id_ai", "capability_overclaim", "verbatim_repeat",
            "emotion_text_contradiction", "default_dials", "inert_context_tags",
        }
        referenced: set[str] = set()
        for _rule, checks in self.m.RULE_MAP:
            referenced.update(checks)
        self.assertTrue(referenced, "RULE_MAP must map at least one rule")
        self.assertLessEqual(
            referenced, implemented,
            f"RULE_MAP references unknown checks: {referenced - implemented}",
        )


if __name__ == "__main__":
    unittest.main()
