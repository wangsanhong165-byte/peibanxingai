"""Guards for the initiative A/B arms.

The arms must differ from the pre-fix payload in exactly one place each, and their
wording must come FROM the shipped prompt — an arm that drifts silently would make
the A/B lie.
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

PAYLOAD = (
    "[主动对话 - 发起对话的缘由]\n"
    "[当前时间] 2026年9月12日 星期六 23:20（本地时区）\n"
    "要提及的话题: 主人在凌晨1点40分仍未睡觉，处于熬夜状态\n"
    "用户状态: 在写代码\n\n最近对话:\nUser: 真的吗\nYou: 嗯。\n\n规则:\n"
    "- 自然说话，像你自己想说的那样\n"
    "- 不要提到系统提示或'被激活'\n"
    "- 1-2句话，温暖自然\n"
    "- 用标准双语 JSON 格式输出"
)


def _load():
    path = ROOT / "scripts" / "personality_ab.py"
    spec = importlib.util.spec_from_file_location("personality_ab", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["personality_ab"] = module
    spec.loader.exec_module(module)
    return module


class TestInitiativeArms(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = _load()
        cls.variants = cls.module.initiative_variants()

    def test_three_arms(self) -> None:
        self.assertEqual(set(self.variants), {"legacy", "bridge", "thread-only"})

    def test_legacy_is_a_verbatim_replay(self) -> None:
        """The control must be exactly what production sent, byte for byte."""
        self.assertEqual(self.variants["legacy"](PAYLOAD), PAYLOAD)

    def test_bridge_relabels_the_note_and_adds_two_rules(self) -> None:
        out = self.variants["bridge"](PAYLOAD)
        added = [line for line in out.splitlines() if line not in PAYLOAD.splitlines()]
        removed = [line for line in PAYLOAD.splitlines() if line not in out.splitlines()]
        self.assertEqual(len(removed), 1)
        self.assertTrue(removed[0].startswith("要提及的话题:"))
        self.assertEqual(len(added), 3, added)
        self.assertTrue(any(line.startswith("为什么会想说") for line in added))
        self.assertEqual(
            len([line for line in added if line.strip().startswith("- ")]), 2,
            "exactly the two bridging rules",
        )

    def test_thread_only_drops_the_note_but_keeps_the_rules(self) -> None:
        out = self.variants["thread-only"](PAYLOAD)
        self.assertNotIn("要提及的话题:", out)
        self.assertNotIn("为什么会想说", out, "no note at all in this arm")
        self.assertIn("先接住最近对话里悬着的一点", out)
        self.assertNotIn("熬夜状态", out, "the note content must be gone, not just relabelled")

    def test_arm_wording_comes_from_the_shipped_prompt(self) -> None:
        """If the shipped wording changes, the arm must follow, not fossilise."""
        from app.runtime.prompts import build_initiative_prompt

        rendered = build_initiative_prompt(
            "follow_up", "N", recent_conversation="H", language="zh", continue_thread=True
        )
        bridged = self.variants["bridge"](PAYLOAD)
        for line in rendered.splitlines():
            if line.strip().startswith("- 先接住") or line.strip().startswith("- 上面那句"):
                self.assertIn(line, bridged, f"arm drifted from shipped wording: {line}")

    def test_idle_mode_prompt_is_untouched_by_the_arms(self) -> None:
        from app.runtime.prompts import build_initiative_prompt

        idle = build_initiative_prompt(
            "follow_up", "N", recent_conversation="H", language="zh", continue_thread=False
        )
        self.assertIn("要提及的话题: N", idle)
        self.assertNotIn("先接住", idle)


if __name__ == "__main__":
    unittest.main()
