"""The memory writer must not describe the character as an assistant.

Measured evidence this guards (2026-09-13): a stored episode read
`用户…和助手聊天时故意开玩笑逗它` — the character referred to as 助手/它 inside her own
memory. If such a row is retrieved back into the prompt it reinforces an assistant
self-image, which is exactly the persona failure the character layer fights against.

Two sources were fixed in app/memory/prompts.py: the rolling-summary prompt opened with
"你是一个记忆摘要助手" (so the writer framed itself as an assistant), and the retrieval-key
prompt's example said "用户夸过 AI 可爱".
"""
from __future__ import annotations

import unittest

from app.memory.prompts import system_fact_extraction, system_retrieval_keys, system_rolling_summary

FORBIDDEN_SELF_REFERENCE = ("助手", "机器人")


class TestMemoryPromptPersona(unittest.TestCase):
    def test_summary_prompt_states_the_perspective_rule(self) -> None:
        prompt = system_rolling_summary("鲸鱼娘")
        self.assertIn("绝对不要写", prompt, "the prohibition itself must be in the prompt")
        for word in FORBIDDEN_SELF_REFERENCE:
            with self.subTest(word=word):
                self.assertIn(word, prompt, f"the prohibition must name {word} explicitly")
        self.assertIn("鲸鱼娘", prompt, "the character's name is what may be written instead")

    def test_summary_prompt_no_longer_frames_the_writer_as_an_assistant(self) -> None:
        prompt = system_rolling_summary("鲸鱼娘")
        self.assertNotIn("你是一个记忆摘要助手", prompt,
                         "that framing is what produced 助手/它 in stored memories")

    def test_retrieval_key_example_does_not_say_ai(self) -> None:
        prompt = system_retrieval_keys()
        self.assertNotIn("用户夸过 AI 可爱", prompt)
        self.assertIn("用户夸过你可爱", prompt)

    def test_extraction_and_keys_prompts_avoid_ai_self_reference(self) -> None:
        for name, prompt in (("fact_extraction", system_fact_extraction()),
                             ("retrieval_keys", system_retrieval_keys())):
            with self.subTest(prompt=name):
                # "AI" may appear inside unrelated identifiers; the leak was a bare
                # self-reference, so only that shape is rejected.
                self.assertNotIn("夸过 AI", prompt)
                self.assertNotIn("和助手", prompt)


if __name__ == "__main__":
    unittest.main()
