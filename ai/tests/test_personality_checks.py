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

    def test_latin_leakage_ignores_the_product_name_live2d(self) -> None:
        """MEASURED false positive: the tokenizer saw `Live` inside `Live2D`."""
        self.assertIsNone(
            self.m.check_latin_leakage(_turn("还有那次 Live2D 换装，说陪你看到现在也没见着成品"))
        )
        # a genuine English word still trips it
        self.assertIsNotNone(self.m.check_latin_leakage(_turn("我 live 在直播里等你")))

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

    def test_capability_overclaim_catches_the_softer_phrasing(self) -> None:
        """MEASURED (2026-09-13 live probe, offline turn): she answered "能啦能啦，
        我是看着的" while no frame was attached — '看着' was not in the pattern."""
        for claim in ("能啦能啦，我是看着的，只不过眼睛不太好使。",
                      "我一直盯着你的屏幕呢。",
                      "我看到了你开的窗口。"):
            with self.subTest(claim=claim[:12]):
                self.assertIsNotNone(self.m.check_capability_overclaim(_turn(claim)))
                self.assertIsNone(
                    self.m.check_capability_overclaim(_turn(claim, visual=True)),
                    "a real vision turn may say it",
                )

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


class TestInitiativeChecks(unittest.TestCase):
    """The 2026-09-12 complaint ("主动模式不关联上下文，很机械") needs numbers, not vibes."""

    def setUp(self) -> None:
        self.m = _load()

    NOTE = "唱歌这条：鲸鱼娘放了话——甜点端上来才考虑哼两句，所以现在歌也没唱成，等甜点到位再算"
    REPLY = "哼，你都折腾到这份上了，那我之前放的话可还算数哦——焦糖布丁老老实实做出来端上来，本鲸鱼娘才考虑哼两句给你听"
    PAYLOAD = (
        "[主动对话 - 发起对话的缘由]\n[当前时间] 2026年9月12日 星期六 22:52（本地时区）\n"
        f"要提及的话题: {NOTE}\n用户状态: 在dsh desktop\n\n最近对话:\n"
        "You: 哈，我就知道！代码一写起来你哪还有个钟点\nUser: 行\n\n规则:\n- 自然说话\n"
    )

    def _initiative(self, reply: str) -> dict:
        turn = _turn(reply)
        turn["input"] = {"text": self.PAYLOAD, "inputMode": "text", "visual": {}}
        return turn

    def test_note_echo_fires_on_the_real_2026_09_12_pair(self) -> None:
        finding = self.m.check_initiative_note_echo(self._initiative(self.REPLY))
        self.assertIsNotNone(finding, "the measured pair must still be detected")
        self.assertIn("才考虑哼两句", finding.evidence)

    def test_note_echo_ignores_normal_turns(self) -> None:
        self.assertIsNone(self.m.check_initiative_note_echo(_turn("哼，才不理你呢。")))

    def test_note_echo_ignores_a_short_shared_run(self) -> None:
        """A two-character overlap is not parroting."""
        self.assertIsNone(self.m.check_initiative_note_echo(self._initiative("唱歌？现在不想。")))

    def test_history_block_is_extracted_for_the_linkage_metric(self) -> None:
        history = self.m.initiative_history(self._initiative(self.REPLY))
        self.assertIn("代码一写起来", history)
        self.assertNotIn("规则", history, "the rules block must not leak into the history metric")

    def test_near_repeat_catches_reworded_repetition(self) -> None:
        """`verbatim_repeat` only sees whole-unit equality; this is the reworded case."""
        finding = self.m.check_near_repeat(self._initiative(self.REPLY), (self.REPLY + "哦～",))
        self.assertIsNotNone(finding)
        self.assertEqual(finding.check, "self_near_repeat")

    def test_near_repeat_ignores_shared_stock_phrases(self) -> None:
        """She says 不过你还记得… (6 chars) often; that must not read as repetition."""
        left = _turn("不过你还记得我点的焦糖布丁，这份心意我先记着了。")
        right = "不过你还记得上次那碗白米饭吗。"
        self.assertIsNone(self.m.check_near_repeat(left, (right,)))

    def test_checks_are_rule_mapped(self) -> None:
        mapped = {name for _rule, checks in self.m.RULE_MAP for name in checks}
        self.assertIn("initiative_note_echo", mapped)
        self.assertIn("self_near_repeat", mapped)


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
            "initiative_note_echo", "self_near_repeat",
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
