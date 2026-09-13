"""High-level character intent contract. Never contains renderer or Cubism data."""
from dataclasses import asdict, dataclass
from collections.abc import Iterable
from typing import Any

from app.runtime.semantic_performance import normalize_motion_plan

EMOTIONS = {
    "neutral", "calm", "happy", "joyful", "playful", "love", "shy",
    "embarrassed", "surprised", "confused", "worried", "sad", "cry",
    "angry", "pout", "blank", "cheerful", "smile", "laughing",
    "dizzy", "sleepy", "crying", "blushing",
}
BEHAVIORS = {"greet", "listen", "think", "speak", "agree", "disagree", "laugh", "idle", "comfort", "wave", "nod", "tilt", "shrug"}
ATTENTIONS = {"user", "screen", "away", "neutral"}

# The ONLY contextTags the LLM is told it may use, and the only ones the
# frontend policy (CharacterPerformancePolicy) can react to. This is the single
# source of truth: prompt_compiler._output_protocol renders its whitelist from
# here, and response_interpreter flags anything else (see
# `context_tags_unrecognized`). Measured 2026-09-11 on 500 real turns: 97
# distinct tags arrived, only these 7 were usable, 89 were inert — the model
# ignores the "omit the field" instruction unless the prompt is regenerated
# from this list.
CONTEXT_TAGS: tuple[str, ...] = (
    "whisper", "excited", "reassuring", "close-up", "interaction", "formal", "somber",
)

# Tags the BACKEND synthesises itself when the provider drops the JSON envelope
# (or returns an unusable reply). They reach the trace and the performance layer
# like any other tag, but they are not part of the LLM vocabulary, so they must
# never be reported as "the model invented a tag".
SYSTEM_CONTEXT_TAGS: tuple[str, ...] = ("semantic_recovery", "empty_reply_fallback")

# The frontend policy acts on exactly the tags in CONTEXT_TAGS — CharacterPerformancePolicy.ts
# uses whisper (energy x0.58, transition 520ms), somber (x0.5), formal (x0.62), excited
# (x1.18, transition 140ms, motion x1.2), reassuring (x0.78), close-up and interaction.
# Measured 2026-09-13 over 270 production turns: the model invents 70 tags of its own
# (late_night, greeting, screenshot, teasing, 深夜, praise, tsundere…) while only **12% of
# turns** carry a tag the policy can act on — the variety knobs are starved. This table
# translates the model's vocabulary into the policy's, and ONLY where the meaning genuinely
# corresponds. The original tags are kept: they are informative in the trace and the UI,
# and the policy simply ignores what it does not know.
_TAG_ALIASES: dict[str, tuple[str, ...]] = {
    # late-night quiet talk → "whisper" (softer, slower delivery)
    "late_night": ("whisper",),
    "late-night": ("whisper",),
    "night": ("whisper",),
    "深夜": ("whisper",),
    "深夜闲聊": ("whisper",),
    "熬夜": ("whisper",),
    # comforting → "reassuring"
    "关心": ("reassuring",),
    "安慰": ("reassuring",),
    # heavy moods → "somber"
    "沉重": ("somber",),
    "难过": ("somber",),
    "情绪低落": ("somber",),
    # serious register → "formal"
    "严肃": ("formal",),
    "正式": ("formal",),
}

# 2026-09-05 protocol slimming: naturalVAD is no longer an LLM output field.
# The commander states WHAT she feels (emotion); the affect dimensions are
# derived locally from this static table so downstream consumers (VAD posture,
# FACS face, energy gain) keep their inputs unchanged.
EMOTION_VAD: dict[str, dict[str, float]] = {
    "neutral": {"valence": 0.0, "arousal": 0.0, "dominance": 0.0},
    "calm": {"valence": 0.35, "arousal": -0.45, "dominance": 0.25},
    "blank": {"valence": 0.0, "arousal": -0.3, "dominance": 0.0},
    "happy": {"valence": 0.6, "arousal": 0.35, "dominance": 0.25},
    "joyful": {"valence": 0.8, "arousal": 0.75, "dominance": 0.35},
    "cheerful": {"valence": 0.75, "arousal": 0.6, "dominance": 0.3},
    "smile": {"valence": 0.5, "arousal": 0.2, "dominance": 0.2},
    "laughing": {"valence": 0.8, "arousal": 0.8, "dominance": 0.3},
    "playful": {"valence": 0.65, "arousal": 0.5, "dominance": 0.35},
    "love": {"valence": 0.7, "arousal": 0.25, "dominance": 0.1},
    "shy": {"valence": 0.25, "arousal": -0.25, "dominance": -0.4},
    "embarrassed": {"valence": 0.1, "arousal": 0.2, "dominance": -0.45},
    "blushing": {"valence": 0.25, "arousal": 0.1, "dominance": -0.4},
    "surprised": {"valence": 0.2, "arousal": 0.75, "dominance": -0.15},
    "confused": {"valence": -0.15, "arousal": 0.25, "dominance": -0.3},
    "dizzy": {"valence": -0.1, "arousal": 0.3, "dominance": -0.4},
    "worried": {"valence": -0.4, "arousal": 0.3, "dominance": -0.25},
    "sad": {"valence": -0.6, "arousal": -0.45, "dominance": -0.3},
    "cry": {"valence": -0.7, "arousal": 0.1, "dominance": -0.35},
    "crying": {"valence": -0.7, "arousal": 0.1, "dominance": -0.35},
    "angry": {"valence": -0.55, "arousal": 0.7, "dominance": 0.25},
    "pout": {"valence": -0.3, "arousal": 0.05, "dominance": -0.35},
    "sleepy": {"valence": 0.05, "arousal": -0.6, "dominance": -0.1},
}
@dataclass(frozen=True)
class CharacterIntent:
    emotion: str = "neutral"
    behavior: str = ""
    intensity: float = 0.5
    attention: str = "user"
    energy: float = 0.5
    duration_ms: int | None = None
    natural_vad: dict[str, float] | None = None
    context_tags: tuple[str, ...] = ()
    motion_plan: dict[str, Any] | None = None
    # 2026-09-05 dual-emotion: the surface emotion the words project plus the
    # (optional) true feeling that leaks through — 口是心非. Same emotion
    # vocabulary, validated against allowed_emotions, None when sincere.
    leak: str | None = None

    @classmethod
    def from_llm_segment(
        cls,
        segment: dict[str, Any] | None,
        intensity: float = 0.5,
        *,
        allowed_emotions: Iterable[str] | None = None,
    ) -> "CharacterIntent":
        segment = segment if isinstance(segment, dict) else {}
        # 2026-09-05 structural root-cure: 口是心非 rides the emotion field
        # itself with a compound form "surface>leak" (e.g. "pout>happy") —
        # emotion is the one field the model NEVER misses, unlike optional
        # side fields. Plain values stay backward compatible.
        emotion_raw = str(segment.get("emotion", "neutral")).lower()
        if ">" in emotion_raw:
            surface_part, _, leak_part = emotion_raw.partition(">")
            emotion = surface_part.strip()
            leak_hint = leak_part.strip()
        else:
            emotion = emotion_raw
            leak_hint = str(segment.get("leak", "") or "").lower()
        behavior = str(segment.get("behavior", "")).lower()
        attention = str(segment.get("attention", "user")).lower()
        raw_intensity = cls._bounded_float(segment.get("intensity", intensity), intensity)
        raw_energy = cls._bounded_float(segment.get("energy", raw_intensity), raw_intensity)
        duration = segment.get("durationMs")
        raw_tags = segment.get("contextTags", segment.get("context_tags", ()))
        if isinstance(raw_tags, (list, tuple)):
            cleaned = [
                tag.strip().lower() for tag in raw_tags
                if isinstance(tag, str) and tag.strip()
            ]
            # Aliases first: they are the actionable ones, so they must survive the cap.
            aliased = [alias for tag in cleaned for alias in _TAG_ALIASES.get(tag, ())]
            tags = tuple(dict.fromkeys(aliased + cleaned))[:8]
        else:
            tags = ()
        accepted_emotions = cls._accepted_emotions(allowed_emotions)
        resolved_emotion = emotion if emotion in accepted_emotions else "neutral"
        natural_vad = dict(EMOTION_VAD.get(resolved_emotion, EMOTION_VAD["neutral"]))
        raw_leak = leak_hint
        leak = raw_leak if raw_leak in accepted_emotions and raw_leak != resolved_emotion else None
        return cls(
            emotion=resolved_emotion,
            behavior=behavior if behavior in BEHAVIORS else "",
            intensity=raw_intensity,
            attention=attention if attention in ATTENTIONS else "user",
            energy=raw_energy,
            duration_ms=int(duration) if isinstance(duration, (int, float)) and not isinstance(duration, bool) and 0 < duration <= 10000 else None,
            natural_vad=natural_vad,
            context_tags=tags,
            leak=leak,
            # motion_plan intentionally NOT parsed from LLM segments (2026-09-05
            # protocol slimming): choreography timing belongs to the local
            # director. response_validator still strips any motionPlan the
            # model emits out of habit.
        )

    @staticmethod
    def _accepted_emotions(allowed_emotions: Iterable[str] | None) -> set[str]:
        if allowed_emotions is None:
            return set(EMOTIONS)
        accepted = {
            str(value).strip().lower()
            for value in allowed_emotions
            if str(value).strip().lower() in EMOTIONS
        }
        accepted.add("neutral")
        return accepted

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def _natural_vad(value: Any) -> dict[str, float] | None:
        if not isinstance(value, dict):
            return None
        result: dict[str, float] = {}
        for key in ("valence", "arousal", "dominance"):
            try:
                result[key] = max(-1.0, min(1.0, float(value.get(key, 0))))
            except (TypeError, ValueError):
                result[key] = 0.0
        return result

    @staticmethod
    def _motion_plan(value: Any) -> dict[str, Any] | None:
        return normalize_motion_plan(value).plan

    @staticmethod
    def _bounded_float(value: Any, fallback: float) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = fallback
        if number != number or number in {float("inf"), float("-inf")}:
            number = fallback
        return max(0.0, min(1.0, number))
