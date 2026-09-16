"""Speaking one language while the reader reads another.

A voice is whatever its weights and reference audio were trained on, which need
not be the language the user reads. Where they differ, each segment carries a
second ``speech_text`` for the engine while ``text`` stays the subtitle, the
memory record and the model's own history.

These tests lock the resolution rule (``app.runtime.speech_language``) and the
two places that consume it: the prompt compiler asks the model for the field only
when a split exists, and TTSStep voices it.
"""

import asyncio
import io
import sys
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.domain.character.character import Character
from app.runtime.character_intent import BEHAVIORS, EMOTIONS
from app.runtime.character_turn import CharacterTurn, TurnInput
from app.runtime.prompt_compiler import PromptCompiler
from app.runtime.response_validator import ResponseValidator
from app.runtime.speech_language import (
    audio_split,
    joined_speech_text,
    segment_speech_text,
)
from app.runtime.steps import tts_step
from app.runtime.steps.tts_step import TTSStep


def _character(**tts_fields) -> Character:
    return Character({
        "id": "lantern",
        "name": {"en": "Lantern"},
        "reply_language": "zh",
        "tts": {"engine": "gsvi-v2pro", **tts_fields},
    })


def _wav_bytes() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\0\0" * 320)
    return buffer.getvalue()


class _CaptureTTS:
    def __init__(self, audio: bytes | None = None):
        self.audio = audio if audio is not None else _wav_bytes()
        self.calls: list[tuple[str, dict]] = []

    async def synthesize(self, text: str, **options):
        self.calls.append((text, options))
        return self.audio


class TestResolutionRule(unittest.TestCase):
    def test_no_split_when_the_voice_speaks_the_reply_language(self):
        # The zero-regression case: every shipped character lived here.
        character = _character(prompt_lang="zh")
        self.assertIsNone(audio_split(character.raw_card))

    def test_the_voice_language_creates_the_split(self):
        character = _character(prompt_lang="ja")
        self.assertEqual(audio_split(character.raw_card), ("zh", "ja"))

    def test_explicit_speech_language_overrides_the_voice(self):
        character = _character(prompt_lang="ja")
        card = dict(character.raw_card, speech_language="zh")
        # Naming the reply language explicitly keeps "a foreign voice speaking
        # Chinese" expressible — the behaviour that existed before the split.
        self.assertIsNone(audio_split(card))

    def test_empty_speech_language_defers_to_the_voice(self):
        character = _character(prompt_lang="ja")
        card = dict(character.raw_card, speech_language="")
        self.assertEqual(audio_split(card), ("zh", "ja"))

    def test_a_card_with_nothing_declared_does_not_split(self):
        self.assertIsNone(audio_split({"id": "x", "name": "X"}))


class TestSegmentText(unittest.TestCase):
    def test_speech_text_is_preferred(self):
        self.assertEqual(
            segment_speech_text({"text": "你好", "speech_text": "こんにちは"}),
            "こんにちは",
        )

    def test_missing_speech_text_falls_back_to_the_display_line(self):
        # A model that forgot the field still gets voiced rather than muted.
        self.assertEqual(segment_speech_text({"text": "你好"}), "你好")
        self.assertEqual(segment_speech_text({"text": "你好", "speech_text": "  "}), "你好")

    def test_joined_speech_text_mirrors_the_display_join(self):
        segments = [{"text": "你好", "speech_text": "こんにちは"}, {"text": "再见"}]
        self.assertEqual(joined_speech_text(segments), "こんにちは 再见")


class TestValidator(unittest.TestCase):
    def _validate(self, raw_segments):
        return ResponseValidator().validate("", raw_segments, allowed_emotions=tuple())

    def test_speech_text_survives_and_display_text_is_untouched(self):
        result = self._validate([
            {"text": "哼，我才没有等你呢。", "speech_text": "ふん、別に待ってないし。",
             "emotion": "pout"},
        ])
        self.assertEqual(result.segments[0]["text"], "哼，我才没有等你呢。")
        self.assertEqual(result.segments[0]["speech_text"], "ふん、別に待ってないし。")

    def test_speech_text_is_sanitized_like_the_display_text(self):
        result = self._validate([
            {"text": "你好", "speech_text": "（眨眨眼）こんにちは"},
        ])
        # Stage directions are never spoken, in either language: the same
        # sanitizer runs on both fields, so the bracketed action is gone and the
        # spoken words survive.
        self.assertEqual(result.segments[0]["speech_text"], "こんにちは")

    def test_speech_text_identical_to_display_is_dropped(self):
        # Keeps the field's presence in a trace meaningful: it means the model
        # really wrote a second language instead of echoing the display line.
        result = self._validate([{"text": "一样的话", "speech_text": "一样的话"}])
        self.assertNotIn("speech_text", result.segments[0])

    def test_reply_text_stays_the_display_language(self):
        # Subtitle, memory and the model's own history all read this string.
        result = self._validate([
            {"text": "你好", "speech_text": "こんにちは"},
            {"text": "再见", "speech_text": "さようなら"},
        ])
        self.assertEqual(result.reply, "你好 再见")


class TestProtocol(unittest.TestCase):
    @staticmethod
    def _protocol(speech_language: str = "") -> str:
        return PromptCompiler._output_protocol(
            "Chinese",
            ", ".join(sorted(EMOTIONS)),
            ", ".join(sorted(BEHAVIORS - {"idle"})),
            speech_language,
        )

    def test_single_language_protocol_never_mentions_speech_text(self):
        self.assertNotIn("speech_text", self._protocol())

    def test_split_protocol_asks_for_the_field_and_names_the_language(self):
        protocol = self._protocol("Japanese")
        self.assertIn('"speech_text":"..."', protocol)
        self.assertIn("BILINGUAL VOICE", protocol)
        self.assertIn("Japanese", protocol)

    def test_the_example_block_is_not_renumbered_without_a_split(self):
        self.assertIn("10. Examples", self._protocol())
        self.assertIn("11. Examples", self._protocol("Japanese"))


class TestTTSDelivery(unittest.TestCase):
    def test_spoken_language_is_declared_only_when_the_text_really_is_it(self):
        turn = CharacterTurn(TurnInput(text="你好"))
        turn.character = _character(prompt_lang="ja")
        turn.emotion = "happy"
        # No segment carries `speech_text`, so the text handed to the engine is
        # the Chinese display line. Declaring "ja" here would make the engine's
        # Japanese frontend drop every word and produce silence, so the language
        # must stay "auto" and be detected from the actual text.
        self.assertEqual(tts_step._extract_voice_kwargs(turn)["text_lang"], "auto")

    def test_an_english_voice_over_chinese_output_is_not_labelled_english(self):
        # The regression that produced silent audio: a card whose voice pack is
        # English while the character replies in Chinese. The label must follow
        # the text, not the pack.
        turn = CharacterTurn(TurnInput(text="你好"))
        turn.character = _character(prompt_lang="en")
        turn.emotion = "neutral"
        turn.reply_text = "你好呀。"
        turn.segments = [{"text": "你好呀。", "emotion": "neutral"}]
        self.assertEqual(tts_step._extract_voice_kwargs(turn)["text_lang"], "auto")

    def test_the_language_label_follows_the_text_not_the_configuration(self):
        turn = CharacterTurn(TurnInput(text="你好"))
        turn.character = _character(prompt_lang="ja")
        turn.emotion = "happy"
        turn.reply_text = "你好呀。"
        turn.segments = [
            {"text": "你好呀。", "speech_text": "こんにちは。", "emotion": "happy"},
        ]
        # Even with a Japanese speech_text in hand the label stays "auto": the engine
        # detects kana itself, and declaring a language is what turns a mismatch into
        # silence — English prose sent under a "ja" label produced no audio at all
        # (measured 2026-09-16). Following the text degrades to an accent instead.
        self.assertEqual(tts_step._extract_voice_kwargs(turn)["text_lang"], "auto")

    def test_an_explicit_card_text_lang_still_wins(self):
        turn = CharacterTurn(TurnInput(text="你好"))
        turn.character = _character(prompt_lang="ja", text_lang="en")
        turn.emotion = "happy"
        self.assertEqual(tts_step._extract_voice_kwargs(turn)["text_lang"], "en")

    def test_segmented_synthesis_voices_the_speech_text(self):
        turn = CharacterTurn(TurnInput(text="你好"))
        turn.character = _character(prompt_lang="ja")
        turn.emotion = "pout"
        turn.reply_text = "哼。……好吧。"
        turn.segments = [
            {"text": "哼。", "speech_text": "ふん。", "emotion": "pout"},
            {"text": "……好吧。", "speech_text": "……まあいいけど。", "emotion": "happy"},
        ]
        engine = _CaptureTTS()
        asyncio.run(TTSStep(engine).run(turn))

        spoken = [text for text, _ in engine.calls]
        self.assertEqual(spoken, ["ふん。", "……まあいいけど。"])
        # "auto", not "ja": the label follows the text so a mismatch degrades to an
        # accent rather than to silence.
        self.assertEqual({options["text_lang"] for _, options in engine.calls}, {"auto"})

    def test_a_segment_without_speech_text_is_still_voiced(self):
        turn = CharacterTurn(TurnInput(text="你好"))
        turn.character = _character(prompt_lang="ja")
        turn.emotion = "neutral"
        turn.reply_text = "你好。再见。"
        turn.segments = [
            {"text": "你好。", "speech_text": "こんにちは。", "emotion": "neutral"},
            {"text": "再见。", "emotion": "neutral"},
        ]
        engine = _CaptureTTS()
        asyncio.run(TTSStep(engine).run(turn))
        self.assertEqual([text for text, _ in engine.calls], ["こんにちは。", "再见。"])

    def test_no_split_keeps_synthesizing_the_display_text(self):
        turn = CharacterTurn(TurnInput(text="你好"))
        turn.character = _character(prompt_lang="zh")
        turn.emotion = "neutral"
        turn.reply_text = "你好。再见。"
        turn.segments = [
            {"text": "你好。", "emotion": "neutral"},
            {"text": "再见。", "emotion": "neutral"},
        ]
        engine = _CaptureTTS()
        asyncio.run(TTSStep(engine).run(turn))
        self.assertEqual([text for text, _ in engine.calls], ["你好。", "再见。"])


if __name__ == "__main__":
    unittest.main()
