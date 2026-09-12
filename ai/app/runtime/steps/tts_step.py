"""TTSStep — synthesize speech from reply text.

Gracefully handles unavailable TTS service — logs and continues
without crashing the pipeline.
"""

import logging
from pathlib import Path

from app.runtime.pipeline import Step
from app.runtime.character_turn import CharacterTurn
from app.interfaces.tts import TTSInterface

logger = logging.getLogger("tts_step")
_PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Emotion → v2Pro delivery-shaping defaults. GPT-SoVITS api_v2 has no emotion
# field; speed_factor (pace) is the lever that makes the same voice read calm
# vs agitated. A voice pack may override these per character via
# voice.json["emotion_params"].
#
# temperature is deliberately NOT set here. The 2026-09-04 tuning gave
# sad/cry temperatures of 0.25-0.3, which collapses GPT-SoVITS sampling: the
# model replays the reference prompt's semantic tokens (the voice pack's
# sample sentence plays mid-reply) and then degrades into a single "啊"
# syllable. GSVI's own default (temperature=1, top_k=15) is the author-tuned
# value — emotional pacing belongs to speed_factor and the performance layer.
# A voice pack may still set temperature explicitly via emotion_params.
_DEFAULT_EMOTION_PARAMS: dict[str, dict[str, float]] = {
    "angry": {"speed_factor": 1.05},
    "pout": {"speed_factor": 1.03},
    "joyful": {"speed_factor": 1.03},
    "happy": {"speed_factor": 1.0},
    "playful": {"speed_factor": 1.04},
    "surprised": {"speed_factor": 1.05},
    "sad": {"speed_factor": 0.92},
    "cry": {"speed_factor": 0.9},
    "worried": {"speed_factor": 0.95},
    "shy": {"speed_factor": 0.97},
    "embarrassed": {"speed_factor": 0.98},
    "calm": {"speed_factor": 0.97},
    "neutral": {},
}


def _character_asset(character_id: str, value: object) -> str:
    """Resolve a character-card asset without allowing it to escape its pack."""
    relative = str(value or "").strip()
    if not relative:
        return ""
    character_dir = (_PROJECT_ROOT / "config" / "characters" / character_id).resolve()
    target = (character_dir / relative).resolve()
    try:
        target.relative_to(character_dir)
    except ValueError:
        return ""
    return str(target)


def _resolve_voice(voice_id: object) -> dict | None:
    """Resolve a system-level voice pack, returning {} when absent."""
    value = str(voice_id or "").strip()
    if not value:
        return None
    try:
        from app.character.voices import VoiceRegistry
        return VoiceRegistry(_PROJECT_ROOT).resolve(value)
    except (KeyError, ValueError, OSError):
        return None


def _extract_voice_kwargs(ctx: CharacterTurn) -> dict:
    """Extract TTS voice parameters from the character card."""
    character = ctx.character
    if character is None:
        # No card: still shape delivery by the turn's emotion (built-in
        # defaults) — voice identity simply stays at engine defaults.
        kwargs: dict = {}
        _apply_emotion_params(kwargs, None, str(ctx.emotion or "neutral"))
        return kwargs

    card = character.raw_card if hasattr(character, "raw_card") else {}
    if not isinstance(card, dict):
        kwargs = {}
        _apply_emotion_params(kwargs, None, str(ctx.emotion or "neutral"))
        return kwargs

    tts_cfg = card.get("tts", {})
    kwargs: dict = {}

    engine = tts_cfg.get("engine", "")
    if engine:
        kwargs["engine"] = engine

    voice = tts_cfg.get("voice", "")
    if voice:
        kwargs["voice"] = voice

    # reply_language is the LLM's *intended* reply language; it must not be
    # forced onto the TTS engine, which should detect from the actual output
    # text (an EN character replying in Chinese to a Chinese user would
    # otherwise be read as en and drop words). Only an explicit card-level
    # tts.text_lang overrides auto-detection.
    text_lang = tts_cfg.get("text_lang", "")
    if text_lang:
        kwargs["text_lang"] = text_lang

    prompt_language = tts_cfg.get("prompt_lang", "")
    if prompt_language:
        kwargs["prompt_lang"] = prompt_language

    prompt_text = tts_cfg.get("prompt_text", "")
    if prompt_text:
        kwargs["prompt_text"] = prompt_text

    # A system-level voice pack reference takes precedence over assets
    # embedded in the character directory.
    resolved_voice = _resolve_voice(tts_cfg.get("voice_id", ""))
    if resolved_voice:
        if resolved_voice.get("prompt_lang"):
            kwargs["prompt_lang"] = resolved_voice["prompt_lang"]
        if resolved_voice.get("prompt_text"):
            kwargs["prompt_text"] = resolved_voice["prompt_text"]
        if resolved_voice.get("ref_audio"):
            kwargs["ref_audio_path"] = resolved_voice["ref_audio"]
        if resolved_voice.get("gpt_weights"):
            kwargs["gpt_weights"] = resolved_voice["gpt_weights"]
        if resolved_voice.get("sovits_weights"):
            kwargs["sovits_weights"] = resolved_voice["sovits_weights"]
        if not kwargs.get("voice") and resolved_voice.get("name"):
            kwargs["voice"] = resolved_voice["name"]
        _apply_emotion_params(kwargs, resolved_voice.get("emotion_params"), str(ctx.emotion or "neutral"))
        return kwargs

    ref_audio = tts_cfg.get("ref_audio", {})
    if isinstance(ref_audio, dict):
        emotion = ctx.emotion or "neutral"
        ref_path = ref_audio.get(emotion) or ref_audio.get("neutral")
        if ref_path:
            resolved = _character_asset(str(getattr(character, "id", "")), ref_path)
            if resolved:
                kwargs["ref_audio_path"] = resolved

    custom_model = tts_cfg.get("custom_model", {})
    if isinstance(custom_model, dict):
        t2s = _character_asset(
            str(getattr(character, "id", "")), custom_model.get("t2s")
        )
        vits = _character_asset(
            str(getattr(character, "id", "")), custom_model.get("vits")
        )
        if t2s:
            kwargs["gpt_weights"] = t2s
        if vits:
            kwargs["sovits_weights"] = vits

    _apply_emotion_params(kwargs, tts_cfg.get("emotion_params"), str(ctx.emotion or "neutral"))
    return kwargs


def _apply_emotion_params(kwargs: dict, overrides: object, emotion: str) -> None:
    """Merge emotion-shaped delivery params into synth kwargs.

    v2Pro has no emotion field; temperature/speed_factor are set from the
    turn's emotion (card/voice-pack overrides first, built-in defaults second)
    so the same voice reads calm vs agitated. Explicit kwargs already present
    win — a caller-provided speed is never clobbered.
    """
    defaults = _DEFAULT_EMOTION_PARAMS.get(emotion, {})
    overrides_map = overrides if isinstance(overrides, dict) else {}
    per_emotion = overrides_map.get(emotion)
    merged = {**defaults, **(per_emotion if isinstance(per_emotion, dict) else {})}
    for key, value in merged.items():
        if kwargs.get(key) is None:
            kwargs[key] = value


_EMOTION_PARAM_KEYS = ("temperature", "speed_factor", "top_k")


def _emotion_param_overrides(ctx: CharacterTurn) -> object:
    """The character's emotion_params table (card or voice pack), or None."""
    character = ctx.character
    if character is None:
        return None
    card = character.raw_card if hasattr(character, "raw_card") else {}
    if not isinstance(card, dict):
        return None
    tts_cfg = card.get("tts", {})
    if isinstance(tts_cfg.get("emotion_params"), dict):
        return tts_cfg["emotion_params"]
    resolved_voice = _resolve_voice(tts_cfg.get("voice_id", ""))
    if resolved_voice and isinstance(resolved_voice.get("emotion_params"), dict):
        return resolved_voice["emotion_params"]
    return None


def _kwargs_for_emotion(base: dict, overrides: object, emotion: str) -> dict:
    """A copy of base voice kwargs with delivery params for `emotion`.

    The turn-level kwargs already carry the dominant emotion's values; strip
    them so the per-segment emotion can re-apply its own (the "explicit wins"
    rule in _apply_emotion_params would otherwise keep the dominant values).
    """
    kwargs = dict(base)
    for key in _EMOTION_PARAM_KEYS:
        kwargs.pop(key, None)
    _apply_emotion_params(kwargs, overrides, emotion)
    return kwargs


def _wav_duration_ms(data: bytes) -> int:
    """Real duration of synthesized WAV bytes, for segment-timeline anchoring."""
    try:
        import io
        import wave

        with wave.open(io.BytesIO(data), "rb") as handle:
            frames = handle.getnframes()
            rate = handle.getframerate()
            if rate <= 0:
                return 0
            return int(round(frames / rate * 1000))
    except Exception:
        return 0


def _measured_clip_duration(seg: dict, clip: bytes) -> int:
    """Record a clip's real length on its segment; return it (0 = unknown)."""
    duration = _wav_duration_ms(clip)
    if duration > 0:
        seg["durationMs"] = duration
    return duration


def _record_single_clip_duration(ctx: CharacterTurn, clip: bytes) -> None:
    """Give the one spoken segment its measured length when one exists."""
    spoken = [
        seg for seg in ctx.segments
        if isinstance(seg, dict) and str(seg.get("text", "")).strip()
    ]
    if len(spoken) == 1:
        _measured_clip_duration(spoken[0], clip)


def _estimate_pending_durations(spoken: list[dict], first_duration_ms: int) -> None:
    """Fill unmeasured spoken segments with a self-calibrated estimate.

    The frontend only keeps its real-clip cue timeline when *every* staged
    segment carries a numeric ``durationMs``; bare segments make it space cues
    proportionally and fire the next segment's expression inside the current
    clip. Scaling from the clip just measured keeps that timeline within a few
    percent, and each clip's real start re-anchors the rest anyway.
    """
    if not spoken or first_duration_ms <= 0:
        return
    first_chars = len(str(spoken[0].get("text", "")).strip())
    if first_chars <= 0:
        return
    per_char = first_duration_ms / first_chars
    for seg in spoken[1:]:
        current = seg.get("durationMs")
        if isinstance(current, (int, float)) and current > 0:
            continue
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        seg["durationMs"] = max(300, int(round(len(text) * per_char)))


async def _stream_intent(ctx: CharacterTurn) -> None:
    """Publish the performance intent before any audio can decode."""
    stream = getattr(ctx, "stream", None)
    if stream is not None:
        await stream.push_intent(ctx)


async def _stream_clip(ctx: CharacterTurn, index: int, clip: bytes) -> None:
    """Publish one synthesized clip so playback can start before the rest."""
    stream = getattr(ctx, "stream", None)
    if stream is not None:
        await stream.push_audio_clip(ctx, index, clip)


def _streamed_clip_count(ctx: CharacterTurn) -> int:
    stream = getattr(ctx, "stream", None)
    return len(getattr(stream, "audio_sequences", ()) or ())


class TTSStep(Step):
    """Synthesize speech from the reply text with character voice config.

    Multi-segment replies are synthesized per segment so each expression
    change lands on its own audio clip: the emitter plays the clips in order
    and the frontend aligns each segment cue to its clip's real start.
    """

    def __init__(self, tts_provider: TTSInterface):
        self.tts = tts_provider

    async def run(self, ctx: CharacterTurn) -> None:
        if not ctx.reply_text:
            return
        voice_kwargs = _extract_voice_kwargs(ctx)

        seg_texts = [
            str(segment.get("text", "")).strip()
            for segment in ctx.segments
            if isinstance(segment, dict) and str(segment.get("text", "")).strip()
        ]
        try:
            if len(seg_texts) >= 2:
                await self._run_segmented(ctx, voice_kwargs)
            else:
                audio = await self.tts.synthesize(ctx.reply_text, **voice_kwargs)
                if audio:
                    ctx.audio = audio
                    ctx.mark("tts_first_clip")
                    _record_single_clip_duration(ctx, audio)
                    # Intent first (the frontend keeps it dormant until real
                    # playback starts), then the clip: the user hears the answer
                    # instead of waiting for persistence and renderer handoff.
                    await _stream_intent(ctx)
                    await _stream_clip(ctx, 0, audio)
        except Exception as exc:
            logger.warning("TTS unavailable (%s), continuing without audio", exc)
            ctx.audio = b""
            ctx.warnings.append(f"tts.failed:{exc}")

    async def _run_segmented(self, ctx: CharacterTurn, voice_kwargs: dict) -> None:
        """Synthesize each semantic segment separately and deliver as it lands."""
        overrides = _emotion_param_overrides(ctx)
        spoken = [
            seg for seg in ctx.segments
            if isinstance(seg, dict) and str(seg.get("text", "")).strip()
        ]
        clips: list[bytes] = []
        for seg in spoken:
            # Each segment gets its own delivery: the dominant emotion shapes
            # the turn default, but a pout→happy reply must not voice the
            # happy line with pout's temperature/speed.
            clip_kwargs = _kwargs_for_emotion(voice_kwargs, overrides, str(seg.get("emotion") or ctx.emotion or "neutral"))
            clip = await self.tts.synthesize(str(seg.get("text", "")), **clip_kwargs)
            if not clip:
                continue
            clips.append(clip)
            index = len(clips) - 1
            first = index == 0
            if first:
                # First playable audio of the turn — the milestone that
                # per-segment streaming delivery is measured against.
                ctx.mark("tts_first_clip")
            duration = _measured_clip_duration(seg, clip)
            if first:
                _estimate_pending_durations(spoken, duration)
                await _stream_intent(ctx)
            await _stream_clip(ctx, index, clip)
        if not clips:
            # Every clip came back empty (no exception raised): retry once as a
            # single synthesis, then surface the failure instead of finishing
            # the turn silently without audio.
            logger.warning("Segmented TTS returned no audio, falling back to single clip")
            fallback = await self.tts.synthesize(ctx.reply_text, **voice_kwargs)
            if fallback:
                ctx.audio = fallback
                ctx.warnings.append("tts.segmented_empty_fallback")
                return
            ctx.audio = b""
            ctx.warnings.append("tts.failed:segmented synthesis returned empty audio")
            return
        # A partially-synthesized reply (some clips failed) is worse than one
        # clean clip: any failure falls back to whole-reply synthesis.
        if len(clips) != len(spoken):
            logger.warning(
                "Segmented TTS incomplete (%d/%d), falling back to single clip",
                len(clips), len(spoken),
            )
            if _streamed_clip_count(ctx):
                # Clips are already on the client: a whole-reply retry would
                # make the user hear the opening twice. Keep what was heard and
                # let the complete reply text stand on screen instead.
                ctx.audio = b""
                ctx.warnings.append("tts.segmented_incomplete_after_stream")
                return
            ctx.audio = await self.tts.synthesize(ctx.reply_text, **voice_kwargs) or b""
            if not ctx.audio:
                ctx.warnings.append("tts.failed:fallback synthesis returned empty audio")
            return

        ctx.audio_segments = clips
        ctx.audio = b"".join(clips)
        # Anchor each segment's cue to its clip's measured length. The frontend
        # prefers explicit durationMs over its character-count estimate.
        for seg, clip in zip(spoken, clips):
            duration = _wav_duration_ms(clip)
            if duration > 0:
                seg["durationMs"] = duration
