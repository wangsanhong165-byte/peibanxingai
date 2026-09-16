"""TTSStep — synthesize speech from reply text.

Gracefully handles unavailable TTS service — logs and continues
without crashing the pipeline.
"""

import logging
from pathlib import Path

from app.runtime.pipeline import Step
from app.runtime.character_turn import CharacterTurn
from app.runtime import speech_language
from app.interfaces.tts import TTSInterface

logger = logging.getLogger("tts_step")
_PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Emotion → v2Pro delivery-shaping defaults. REMOVED 2026-09-16.
#
# This table mapped 13 emotions to a `speed_factor` between 0.90 and 1.05. Measured
# end to end on the live engine (4 speed levels x 3 repeats against a floor of five
# identical requests — docs/llm-tts-control-audit.md): **0 of 9 metrics cleared the
# noise floor.** It was computed and sent for every segment of every turn, so it was
# pure no-op work, and worse, it made the code say "emotion shapes delivery" when
# the only lever that actually does is the reference audio (4 of 8 metrics, 3.5-4.5x
# the within-emotion noise).
#
# A voice pack may still shape delivery through `emotion_params` in its manifest;
# with no pack-declared values the engine's own default applies, which is what the
# inert 0.90-1.05 range was producing anyway.
_EMOTION_PARAM_KEYS = ("temperature", "speed_factor", "top_k")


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


# Sentinel: "not supplied". None is a meaningful value here ("no voice pack"), so
# it cannot double as "the caller did not resolve one".
_UNRESOLVED = object()


def _voice_id(ctx: CharacterTurn) -> str:
    """The card's voice pack id, or ""."""
    character = ctx.character
    card = character.raw_card if character is not None and hasattr(character, "raw_card") else {}
    if not isinstance(card, dict):
        return ""
    tts_cfg = card.get("tts", {})
    if not isinstance(tts_cfg, dict):
        return ""
    return str(tts_cfg.get("voice_id", ""))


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


def _emotion_key(emotion: object) -> str:
    """The lookup key for a per-emotion reference.

    A compound `surface>truth` is keyed by its surface — that is the label the voice
    performs — and an unknown or empty emotion resolves to "neutral", matching how
    every other emotion-shaped lookup here behaves.
    """
    return str(emotion or "").strip().lower().split(">")[0].strip()


def _emotion_ref_entry(resolved_voice: dict, emotion: object) -> dict | None:
    """The pack's reference for this emotion, else its neutral one, else None."""
    table = resolved_voice.get("ref_audio_by_emotion")
    if not isinstance(table, dict) or not table:
        return None
    return table.get(_emotion_key(emotion)) or table.get("neutral")


def _extract_voice_kwargs(
    ctx: CharacterTurn, resolved_voice: object = _UNRESOLVED
) -> dict:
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
    #
    # The *spoken* language resolved below is a different thing and IS declared:
    # it describes the string actually handed to the engine, which may be a
    # second language written for the voice (see app.runtime.speech_language).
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
    if resolved_voice is _UNRESOLVED:
        resolved_voice = _resolve_voice(tts_cfg.get("voice_id", ""))
    # Which language the engine should read the text as.
    #
    # Declaring it is not free: the engine's frontend for a given language drops
    # words that language cannot read, so labelling Chinese output "en" produces
    # silence — not a wrong accent, no audio at all. The rule is therefore based
    # on the text actually being sent, never on configuration alone:
    #   * a segment carries `speech_text` -> the text really is the spoken
    #     language, declare it;
    #   * otherwise -> declare "auto" and let the engine detect from the text.
    # "auto" is required rather than leaving the key out, because the transport
    # substitutes its own hardcoded "zh" when the key is absent (http_adapters),
    # which is the same bug in the other direction. An explicit card-level
    # tts.text_lang still wins: it is the most specific statement an operator can
    # make.
    if not kwargs.get("text_lang"):
        # Follow the TEXT, never the configuration. The engine's own detector reads
        # kana as ja, han as zh, everything else as en — right for whatever string is
        # actually sent. Declaring the configured spoken language instead turns any
        # text/language mismatch into SILENCE: the engine's frontend for the declared
        # language drops words it cannot read, and English prose sent under a "ja"
        # label produced no usable audio at all (measured 2026-09-16, on a Japanese
        # voice whose prompt examples had taught the model to write English).
        # "auto" must be sent explicitly rather than omitted — the transport
        # substitutes a hardcoded "zh" when the key is absent, which is the same bug
        # pointing the other way. An explicit card-level tts.text_lang still wins.
        kwargs["text_lang"] = "auto"
    if resolved_voice:
        if resolved_voice.get("prompt_lang"):
            kwargs["prompt_lang"] = resolved_voice["prompt_lang"]
        if resolved_voice.get("prompt_text"):
            kwargs["prompt_text"] = resolved_voice["prompt_text"]
        if resolved_voice.get("ref_audio"):
            kwargs["ref_audio_path"] = resolved_voice["ref_audio"]
        # The pack's per-emotion references win over its single fallback. This is the
        # only route by which the model's `emotion` reaches a lever that measurably
        # changes the voice: speed_factor and temperature both sit inside the noise
        # floor, the reference audio does not (docs/llm-tts-control-audit.md).
        chosen = _emotion_ref_entry(resolved_voice, ctx.emotion)
        if chosen:
            kwargs["ref_audio_path"] = chosen["ref_audio"]
            if chosen.get("prompt_text"):
                kwargs["prompt_text"] = chosen["prompt_text"]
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
    """Merge a voice pack's emotion-shaped delivery params into synth kwargs.

    There are no built-in per-emotion values any more: the table that used to sit
    here (speed_factor 0.90-1.05) measured 0 of 9 metrics above the noise floor, so
    it only produced work that changed nothing. What remains is the pack's own
    `emotion_params`, which a pack may declare; explicit kwargs already present win,
    so a caller-provided value is never clobbered.
    """
    overrides_map = overrides if isinstance(overrides, dict) else {}
    per_emotion = overrides_map.get(emotion)
    if not isinstance(per_emotion, dict):
        return
    for key, value in per_emotion.items():
        if kwargs.get(key) is None:
            kwargs[key] = value


_EMOTION_PARAM_KEYS = ("temperature", "speed_factor", "top_k")


def _emotion_param_overrides(
    ctx: CharacterTurn, resolved_voice: object = _UNRESOLVED
) -> object:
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
    if resolved_voice is _UNRESOLVED:
        resolved_voice = _resolve_voice(tts_cfg.get("voice_id", ""))
    if resolved_voice and isinstance(resolved_voice.get("emotion_params"), dict):
        return resolved_voice["emotion_params"]
    return None


def _emotion_ref_overrides(
    ctx: CharacterTurn, resolved_voice: object = _UNRESOLVED
) -> dict | None:
    """The voice pack's per-emotion references, or None.

    Sibling of `_emotion_param_overrides`: the pack supplies the clips and the turn
    supplies the emotion. Returns None for every single-reference pack, which is all
    three that predate the field — those keep the turn-level reference untouched.
    """
    character = ctx.character
    if character is None:
        return None
    card = character.raw_card if hasattr(character, "raw_card") else {}
    if not isinstance(card, dict):
        return None
    tts_cfg = card.get("tts", {})
    if not isinstance(tts_cfg, dict):
        return None
    if resolved_voice is _UNRESOLVED:
        resolved_voice = _resolve_voice(tts_cfg.get("voice_id", ""))
    if not resolved_voice:
        return None
    table = resolved_voice.get("ref_audio_by_emotion")
    return table if isinstance(table, dict) and table else None


def _kwargs_for_emotion(
    base: dict, overrides: object, emotion: str, ref_overrides: dict | None = None
) -> dict:
    """A copy of base voice kwargs with delivery params for `emotion`.

    The turn-level kwargs already carry the dominant emotion's values; strip
    them so the per-segment emotion can re-apply its own (the "explicit wins"
    rule in _apply_emotion_params would otherwise keep the dominant values).
    """
    kwargs = dict(base)
    for key in _EMOTION_PARAM_KEYS:
        kwargs.pop(key, None)
    if ref_overrides:
        chosen = _emotion_ref_entry({"ref_audio_by_emotion": ref_overrides}, emotion)
        if chosen:
            # Replace reference fields only when there is something to replace them
            # with, so a pack with a single clip is untouched by this branch.
            kwargs.pop("ref_audio_path", None)
            kwargs.pop("prompt_text", None)
            kwargs["ref_audio_path"] = chosen["ref_audio"]
            if chosen.get("prompt_text"):
                kwargs["prompt_text"] = chosen["prompt_text"]
    _apply_emotion_params(kwargs, overrides, emotion)
    return kwargs


def _spoken_reply(ctx: CharacterTurn) -> str:
    """The whole reply as the voice should say it.

    Mirrors how the display reply is joined, so the single-clip and fallback
    paths speak the same language as the segmented path — without it, a turn that
    fell back to one clip would voice the Chinese subtitle out loud.
    """
    return speech_language.joined_speech_text(ctx.segments) or ctx.reply_text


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
    first_chars = len(speech_language.segment_speech_text(spoken[0]))
    if first_chars <= 0:
        return
    per_char = first_duration_ms / first_chars
    for seg in spoken[1:]:
        current = seg.get("durationMs")
        if isinstance(current, (int, float)) and current > 0:
            continue
        text = speech_language.segment_speech_text(seg)
        if not text:
            continue
        seg["durationMs"] = max(300, int(round(len(text) * per_char)))


async def _stream_text(ctx: CharacterTurn) -> None:
    """Publish the reply text.

    Under the default sync policy this runs with the first spoken clip, so the
    subtitle appears exactly when the voice starts. It also runs on every path
    where no audio will follow, so a TTS outage never hides the answer.
    """
    stream = getattr(ctx, "stream", None)
    if stream is not None:
        await stream.push_text(ctx)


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
        # One resolution per turn. These three helpers each used to parse the same
        # voice.json independently, so every reply read it from disk three times
        # (measured 2026-09-16) for a file that cannot change mid-turn.
        resolved_voice = _resolve_voice(_voice_id(ctx))
        voice_kwargs = _extract_voice_kwargs(ctx, resolved_voice)

        seg_texts = [
            str(segment.get("text", "")).strip()
            for segment in ctx.segments
            if isinstance(segment, dict) and str(segment.get("text", "")).strip()
        ]
        try:
            if len(seg_texts) >= 2:
                await self._run_segmented(ctx, voice_kwargs, resolved_voice)
            else:
                audio = await self.tts.synthesize(_spoken_reply(ctx), **voice_kwargs)
                if audio:
                    ctx.audio = audio
                    ctx.mark("tts_first_clip")
                    _record_single_clip_duration(ctx, audio)
                    # Text, then intent, then the clip: the subtitle lands with
                    # the voice and the frontend keeps the intent dormant until
                    # real playback starts.
                    await _stream_text(ctx)
                    await _stream_intent(ctx)
                    await _stream_clip(ctx, 0, audio)
                else:
                    await _stream_text(ctx)
        except Exception as exc:
            logger.warning("TTS unavailable (%s), continuing without audio", exc)
            ctx.audio = b""
            ctx.warnings.append(f"tts.failed:{exc}")
            # No audio will follow, so the answer must not stay hidden.
            await _stream_text(ctx)

    async def _run_segmented(
        self, ctx: CharacterTurn, voice_kwargs: dict, resolved_voice: object = _UNRESOLVED
    ) -> None:
        """Synthesize each semantic segment separately and deliver as it lands."""
        overrides = _emotion_param_overrides(ctx, resolved_voice)
        ref_overrides = _emotion_ref_overrides(ctx, resolved_voice)
        # Keyed on the DISPLAY text, deliberately. The frontend indexes this list
        # by clip sequence (emitter._intent_segments must filter identically), and
        # `speech_text` is optional — filtering on it would shift every cue by one
        # on any turn where the model left it out.
        spoken = [
            seg for seg in ctx.segments
            if isinstance(seg, dict) and str(seg.get("text", "")).strip()
        ]
        clips: list[bytes] = []
        for seg in spoken:
            # Each segment gets its own delivery: the dominant emotion shapes
            # the turn default, but a pout→happy reply must not voice the
            # happy line with pout's temperature/speed.
            clip_kwargs = _kwargs_for_emotion(
                voice_kwargs, overrides,
                str(seg.get("emotion") or ctx.emotion or "neutral"),
                ref_overrides,
            )
            clip = await self.tts.synthesize(speech_language.segment_speech_text(seg), **clip_kwargs)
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
                # Text with the voice, then the intent the clip needs.
                await _stream_text(ctx)
                await _stream_intent(ctx)
            await _stream_clip(ctx, index, clip)
        if not clips:
            # Every clip came back empty (no exception raised): retry once as a
            # single synthesis, then surface the failure instead of finishing
            # the turn silently without audio.
            logger.warning("Segmented TTS returned no audio, falling back to single clip")
            fallback = await self.tts.synthesize(_spoken_reply(ctx), **voice_kwargs)
            await _stream_text(ctx)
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
            ctx.audio = await self.tts.synthesize(_spoken_reply(ctx), **voice_kwargs) or b""
            await _stream_text(ctx)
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
