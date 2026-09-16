"""Display language vs spoken language.

A character can read in one language and speak in another. The voice is whatever
its weights and reference audio were trained on, while the user reads a subtitle
in their own language. Where those differ, every segment carries a second text —
``speech_text`` — and only that one is handed to the TTS engine.

This module is the single source of truth for the rule. The prompt compiler asks
it whether to request a second text from the model; TTSStep asks it which string
to synthesize and which ``text_lang`` to declare. Resolving it in two places
would let the two drift, and a drift here means asking the model for Japanese and
then reading it aloud as Chinese.

Nothing changes for the common case. When the voice matches the character's reply
language — every shipped character today — there is no split, no extra field, and
no extra tokens.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "reply_language",
    "spoken_language",
    "audio_split",
    "segment_speech_text",
    "joined_speech_text",
]


def _tts_config(card: Any) -> dict[str, Any]:
    tts = card.get("tts") if isinstance(card, dict) else None
    return tts if isinstance(tts, dict) else {}


def reply_language(card: Any) -> str:
    """The language the character writes in — subtitle, memory, history.

    Defaults to "en" when the card declares nothing, matching the language lock
    the prompt compiler has always applied to such a card.
    """
    if not isinstance(card, dict):
        return "en"
    tts = _tts_config(card)
    return str(card.get("reply_language") or tts.get("prompt_lang") or "en").strip().lower()


def _voice_prompt_language(card: Any) -> str:
    """The reference language of the character's voice pack, or "".

    Resolved here rather than passed in so the prompt compiler (which only ever
    has the card) and TTSStep (which already resolved the pack) agree by
    construction.
    """
    voice_id = str(_tts_config(card).get("voice_id") or "").strip()
    if not voice_id:
        return ""
    try:
        from app.character.voices import VoiceRegistry

        resolved = VoiceRegistry().resolve(voice_id)
    except (KeyError, ValueError, OSError):
        return ""
    return str(resolved.get("prompt_lang") or "").strip().lower()


def spoken_language(card: Any, resolved_voice: dict[str, Any] | None = None) -> str:
    """The language the voice should speak, or "" when it cannot be determined."""
    if not isinstance(card, dict):
        return ""
    explicit = str(card.get("speech_language") or "").strip().lower()
    if explicit:
        return explicit
    if resolved_voice:
        from_pack = str(resolved_voice.get("prompt_lang") or "").strip().lower()
        if from_pack:
            return from_pack
    return _voice_prompt_language(card) or str(
        _tts_config(card).get("prompt_lang") or ""
    ).strip().lower()


def audio_split(
    card: Any, resolved_voice: dict[str, Any] | None = None
) -> tuple[str, str] | None:
    """``(display_language, spoken_language)`` when they differ, else ``None``.

    ``None`` is the ordinary case: one text serves both purposes.
    """
    display = reply_language(card)
    spoken = spoken_language(card, resolved_voice)
    if not display or not spoken or display == spoken:
        return None
    return display, spoken


def segment_speech_text(segment: Any) -> str:
    """The string to synthesize for one segment.

    Falls back to the display text, so a model that forgot the field still gets
    voiced (in the display language) instead of going silent.
    """
    if not isinstance(segment, dict):
        return ""
    speech = str(segment.get("speech_text") or "").strip()
    return speech or str(segment.get("text") or "").strip()


def joined_speech_text(segments: Any) -> str:
    """Whole-reply spoken text, mirroring how the display reply is joined.

    The single-clip and fallback paths synthesize the whole reply rather than one
    segment; this keeps them speaking the same language as the segmented path.
    """
    if not segments:
        return ""
    return " ".join(
        text for text in (segment_speech_text(seg) for seg in segments) if text
    )
