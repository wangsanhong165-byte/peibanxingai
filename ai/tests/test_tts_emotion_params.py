"""TTSStep emotion→delivery param mapping (GSVI v2Pro has no emotion field)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.runtime.character_turn import CharacterTurn, TurnInput
from app.runtime.steps.tts_step import (
    TTSStep,
    _apply_emotion_params,
)


class _CaptureTTS:
    def __init__(self, audio: bytes = b"wav"):
        self.audio = audio
        self.calls: list[tuple[str, dict]] = []

    async def synthesize(self, text: str, **options):
        self.calls.append((text, options))
        return self.audio


def _ctx(reply: str, emotion: str) -> CharacterTurn:
    ctx = CharacterTurn(input=TurnInput(text="你好"))
    ctx.reply_text = reply
    ctx.emotion = emotion
    return ctx


class TestApplyEmotionParams(unittest.TestCase):
    """Only pack-declared delivery params exist now.

    A built-in emotion→speed_factor table lived here until 2026-09-16, when it
    measured 0 of 9 metrics above the noise floor on the live engine
    (docs/llm-tts-control-audit.md) — so it was removed rather than kept as work
    that changed nothing. What these tests pin is what remains.
    """

    def test_nothing_is_set_without_a_pack_declaration(self):
        for emotion in ("angry", "pout", "sad", "neutral", "dizzy"):
            with self.subTest(emotion=emotion):
                kwargs: dict = {}
                _apply_emotion_params(kwargs, None, emotion)
                self.assertEqual(kwargs, {})

    def test_pack_declared_params_are_applied(self):
        kwargs: dict = {}
        _apply_emotion_params(kwargs, {"angry": {"speed_factor": 1.2}}, "angry")
        self.assertEqual(kwargs["speed_factor"], 1.2)

    def test_pack_declaration_is_per_emotion(self):
        overrides = {"angry": {"speed_factor": 1.2}}
        louder: dict = {}
        _apply_emotion_params(louder, overrides, "angry")
        other: dict = {}
        _apply_emotion_params(other, overrides, "happy")
        self.assertEqual(louder["speed_factor"], 1.2)
        self.assertEqual(other, {})

    def test_explicit_kwargs_never_clobbered(self):
        kwargs: dict = {"speed_factor": 1.2}
        _apply_emotion_params(kwargs, {"sad": {"speed_factor": 0.9}}, "sad")
        self.assertEqual(kwargs["speed_factor"], 1.2)


class TestTTSStepPassesEmotionParams(unittest.IsolatedAsyncioTestCase):
    async def test_no_delivery_params_without_a_pack_declaration(self):
        tts = _CaptureTTS()
        ctx = _ctx("哼，生气了！", "angry")
        ctx.character = None  # no card, no pack → nothing to apply
        await TTSStep(tts).run(ctx)
        self.assertEqual(len(tts.calls), 1)
        options = tts.calls[0][1]
        self.assertNotIn("temperature", options)
        self.assertNotIn("speed_factor", options)

    async def test_segmented_clips_each_stay_clean_without_declarations(self):
        tts = _CaptureTTS()
        ctx = _ctx("第一段。第二段。", "sad")
        ctx.character = None
        ctx.segments = [
            {"text": "第一段。", "emotion": "sad"},
            {"text": "第二段。", "emotion": "sad"},
        ]
        await TTSStep(tts).run(ctx)
        self.assertEqual(len(tts.calls), 2)
        for _, options in tts.calls:
            self.assertNotIn("temperature", options)
            self.assertNotIn("speed_factor", options)

    async def test_segmented_clips_get_per_segment_emotion(self):
        tts = _CaptureTTS()
        ctx = _ctx("哼，谁要谢谢你了。不过这次就原谅你啦。", "pout")
        ctx.character = None
        ctx.segments = [
            {"text": "哼，谁要谢谢你了。", "emotion": "pout"},
            {"text": "不过这次就原谅你啦。", "emotion": "happy"},
        ]
        await TTSStep(tts).run(ctx)
        self.assertEqual(len(tts.calls), 2)
        # Nothing to apply without a pack declaration, but the per-segment path must
        # still run per segment (the emotion is what selects each one's reference).
        self.assertNotIn("temperature", tts.calls[0][1])
        self.assertNotIn("temperature", tts.calls[1][1])

    async def test_all_empty_clips_fall_back_then_surface_failure(self):
        tts = _CaptureTTS(audio=b"")
        ctx = _ctx("第一段。第二段。", "sad")
        ctx.character = None
        ctx.segments = [
            {"text": "第一段。", "emotion": "sad"},
            {"text": "第二段。", "emotion": "sad"},
        ]
        await TTSStep(tts).run(ctx)
        # 2 segment calls + 1 whole-reply fallback attempt = 3, and the silent
        # no-audio outcome must be visible as a tts.failed warning.
        self.assertEqual(len(tts.calls), 3)
        self.assertTrue(any(w.startswith("tts.failed:") for w in ctx.warnings))

    async def test_emotion_neutral_stays_clean(self):
        tts = _CaptureTTS()
        ctx = _ctx("普通陈述。", "neutral")
        ctx.character = None
        await TTSStep(tts).run(ctx)
        options = tts.calls[0][1]
        self.assertNotIn("temperature", options)
        self.assertNotIn("speed_factor", options)


if __name__ == "__main__":
    unittest.main()
