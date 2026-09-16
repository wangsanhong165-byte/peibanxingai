"""Pure interpretation of canonical LLM responses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.interfaces.llm import LLMResponse
from app.runtime.character_turn import CharacterTurn, PerformancePlan
from app.runtime.character_intent import (
    ATTENTIONS,
    CONTEXT_TAGS,
    SYSTEM_CONTEXT_TAGS,
    CharacterIntent,
)
from app.runtime.semantic_performance import normalize_motion_plan

def _is_renderer_key(key: Any) -> bool:
    normalized = str(key).casefold()
    return (
        normalized.startswith(("param", "cubism"))
        or normalized in {"expression", "motion", "model", "model_id"}
        or normalized.endswith((".exp3", ".model3", ".motion3"))
    )


def _segment_rank(value: Any, fallback: float = 0.5) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if number != number or number in {float("inf"), float("-inf")}:
        return fallback
    return max(0.0, min(1.0, number))


_EXPLICIT_SHY_EVIDENCE = (
    "害羞", "羞涩", "不好意思", "脸红", "心跳", "暧昧", "表白",
    "喜欢我", "喜欢你", "爱我", "爱你",
    "bashful", "blush", "embarrass", "romantic", "shy",
)
_PLAYFUL_MARKERS = (
    "哎呀", "诶呀", "嘿嘿", "逗你", "开玩笑", "调皮", "俏皮",
    "tease", "playful", "just kidding",
)


def _derive_tsundere_surface_and_leak(segments: list[dict[str, Any]], warnings: list[str]) -> None:
    """Local 口是心非 derivation (2026-09-05 root cure).

    Empirical finding across real turns and three prompt variants: glm-5.3-flash
    writes PERFECT tsundere text (哼/才没有/笨蛋/突然说什么啦) but labels those
    protest segments "neutral" and never self-reports the leak field, in any
    prompt shape. The pattern is lexically unmistakable, so we derive it here
    with a high-precision marker set instead of trusting the model's labels:
      - a marker-carrying segment labeled neutral is re-labeled pout (surface);
      - if a LATER segment turns positive, that emotion is the leak — the body
        betrays the truth during/after the warm turn;
      - a lone protest keeps surface only (safe literal degradation).
    Failure mode of a missed match = the old literal performance (safe).
    """
    import re as _re

    marker = _re.compile(
        r"哼|才没有|才不是|才不想|谁要|谁招架|笨蛋|说什么啦|不许乱|别误会|突、突|勉强"
        r"|又来了|好几遍|就剩|词库|都说了"
    )
    positive = {"happy", "joyful", "playful", "love", "cheerful", "laughing"}
    candidate_index: int | None = None
    for index, segment in enumerate(segments):
        emotion = str(segment.get("emotion", ""))
        text = str(segment.get("text", ""))
        # Surface candidates: an unlabeled protest (neutral+marker → promote to
        # pout) OR an already-labeled surface emotion (pout/angry+marker — the
        # model sometimes gets the surface right but still omits the leak).
        is_surface = (
            (emotion == "neutral" or emotion in {"pout", "angry"})
            and marker.search(text)
        )
        if is_surface:
            if emotion == "neutral":
                segment["emotion"] = "pout"
            # `None`, not `""`: an empty string and null both mean "no leak" but they
            # serialize differently, and a segment carrying `leak=""` while another
            # carries `leak=None` is a field-level inconsistency (13 vs 124 in the
            # 2026-09-13 probe). Every consumer here uses truthiness, so this is
            # behaviour-preserving.
            segment["leak"] = None
            candidate_index = index
    if candidate_index is not None:
        for segment in segments[candidate_index + 1:]:
            if str(segment.get("emotion", "")) in positive:
                segments[candidate_index]["leak"] = str(segment["emotion"])
                break
        warnings.append("tsundere_leak_derived")


def _adapt_semantic_emotion(segment: dict[str, Any], user_text: str) -> tuple[str, str | None]:
    """Reject a conspicuous expression when this turn provides no evidence.

    This is semantic validation, not round-robin variety: genuine bashfulness
    stays shy, while a persona's habitual coy wording cannot pin every turn to
    the same replacement-eye asset.
    """
    emotion = str(segment.get("emotion", "neutral")).casefold()
    if emotion not in {"shy", "embarrassed"}:
        return emotion, None
    text = f"{user_text}\n{segment.get('text', '')}".casefold()
    if any(marker in text for marker in _EXPLICIT_SHY_EVIDENCE):
        return emotion, None

    vad = segment.get("naturalVAD")
    vad = vad if isinstance(vad, dict) else {}
    valence = _segment_rank(vad.get("valence"), 0.0)
    arousal = _segment_rank(vad.get("arousal"), 0.35)
    if any(marker in text for marker in _PLAYFUL_MARKERS):
        adapted = "playful"
    elif valence >= 0.62:
        adapted = "smile"
    elif arousal <= 0.3:
        adapted = "calm"
    else:
        adapted = "neutral"
    return adapted, f"emotion_semantically_adapted:{emotion}->{adapted}"


@dataclass
class InterpretedResponse:
    reply_text: str
    reasoning: str
    segments: list[dict[str, Any]]
    tool_calls: list[Any]
    performance: PerformancePlan
    warnings: list[str] = field(default_factory=list)


class ResponseInterpreter:
    """Normalize an LLMResponse into renderer-independent turn output."""

    def interpret(
        self,
        response: LLMResponse,
        turn: CharacterTurn,
    ) -> InterpretedResponse:
        warnings: list[str] = []
        segments: list[dict[str, Any]] = []
        for raw in response.segments or []:
            cleaned = {
                key: value
                for key, value in dict(raw).items()
                if not _is_renderer_key(key)
            }
            if len(cleaned) != len(raw):
                warnings.append("renderer_details_removed")
            # NOTE: this normalization is a DEFENSIVE SANITIZER, not a data path, and it
            # was briefly removed on 2026-09-16 on the reasoning that "nothing reads the
            # result" — the same wrong yardstick that was tried on the protocol's
            # forbidden-output list and on `final_reply`. Its job is to keep renderer
            # primitives (Param*, Cubism IDs) out of the segment if a model emits a
            # plan anyway; that it currently has no consumer is the point, not a defect.
            # tests/test_decision_components_v3.py locks it.
            if "motionPlan" in cleaned or "motion_plan" in cleaned:
                key = "motionPlan" if "motionPlan" in cleaned else "motion_plan"
                normalized = normalize_motion_plan(cleaned.get(key))
                warnings.extend(normalized.warnings)
                cleaned.pop("motion_plan", None)
                if normalized.plan is None:
                    cleaned.pop("motionPlan", None)
                else:
                    cleaned["motionPlan"] = normalized.plan
            adapted_emotion, adaptation_warning = _adapt_semantic_emotion(
                cleaned, turn.user_text,
            )
            parsed_intent = CharacterIntent.from_llm_segment(
                {"emotion": adapted_emotion, "leak": cleaned.get("leak", "")},
                allowed_emotions=turn.allowed_emotions,
            )
            resolved_emotion = parsed_intent.emotion
            cleaned["emotion"] = resolved_emotion
            # 口是心非 rides the compound "surface>truth" form that the protocol
            # REQUIRES. `from_llm_segment` splits it into emotion + leak, so the
            # truth half must be put back on the segment: writing only `.emotion`
            # dropped it, which is why the dominant-segment parse below (and the
            # downstream LeakArcScheduler) never saw a leak from the model
            # (measured 2026-09-12: 0/257 turns carried a compound emotion).
            if parsed_intent.leak and not cleaned.get("leak"):
                cleaned["leak"] = parsed_intent.leak
            if adaptation_warning:
                warnings.append(adaptation_warning)
            expected_surface = (
                adapted_emotion.partition(">")[0].strip()
                if ">" in adapted_emotion
                else adapted_emotion
            )
            if resolved_emotion != expected_surface:
                warnings.append(
                    f"emotion_not_supported:{adapted_emotion}->{resolved_emotion}"
                )
            segments.append(cleaned)

        _derive_tsundere_surface_and_leak(segments, warnings)

        # contextTags are only actionable when they name a tag the prompt
        # actually whitelisted (CONTEXT_TAGS) — the frontend policy ignores
        # everything else. Measured 2026-09-11 on 500 real turns: 97 distinct
        # tags arrived, 89 of them inert (including Chinese words the prompt
        # explicitly says are ignored). That silent waste is invisible unless it
        # is counted, so record ONE aggregated warning per turn (the flight
        # recorder keeps only the first 20 warnings — one entry per turn cannot
        # crowd out the tts/memory ones).
        unrecognized = {
            str(tag).strip().lower()
            for segment in segments
            for tag in (segment.get("contextTags") or [])
            if isinstance(tag, str) and tag.strip()
        } - set(CONTEXT_TAGS) - set(SYSTEM_CONTEXT_TAGS)
        if unrecognized:
            warnings.append(f"context_tags_unrecognized:{len(unrecognized)}")

        # attention is the one intent field ResponseValidator does NOT normalise,
        # so it is still raw here. CharacterIntent.from_llm_segment silently
        # rewrites anything outside ATTENTIONS to "user" — measured 2026-09-11:
        # attention was "user" on 500/500 turns, so this counter is the only way
        # to tell "the model always says user" from "the model's choice was
        # thrown away".
        coerced_attention = sum(
            1
            for segment in segments
            if str(segment.get("attention", "user")).lower() not in ATTENTIONS
        )
        if coerced_attention:
            warnings.append(f"attention_coerced:{coerced_attention}")

        dominant = max(
            enumerate(segments),
            key=lambda item: (
                _segment_rank(item[1].get("intensity", 0.5)),
                _segment_rank(item[1].get("energy", item[1].get("intensity", 0.5))),
                -item[0],
            ),
        )[1] if segments else {}
        intent = CharacterIntent.from_llm_segment(
            dominant,
            allowed_emotions=turn.allowed_emotions,
        )
        performance = PerformancePlan(
            emotion=intent.emotion,
            behavior=intent.behavior or ("speak" if response.reply else ""),
            intensity=intent.intensity,
            attention=intent.attention,
            energy=intent.energy,
            speaking=bool(response.reply),
            duration_ms=intent.duration_ms,
            natural_vad=intent.natural_vad,
            context_tags=list(intent.context_tags),
            motion_plan=intent.motion_plan,
            leak=intent.leak,
        )
        return InterpretedResponse(
            reply_text=response.reply,
            reasoning=response.reasoning,
            segments=segments,
            tool_calls=list(response.tool_calls),
            performance=performance,
            warnings=list(dict.fromkeys(warnings)),
        )
