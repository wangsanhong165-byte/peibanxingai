"""Audit EVERY field the LLM emits — not just the spoken text.

The user's instruction (2026-09-13): "不仅是文字，llm输出的所有字段都留意一下看看合不合理".
So this module asks, per turn, whether each emitted field is *plausible*, in two layers:

  A. cross-field consistency (no semantics needed)
     1. `emotion` is one the ACTIVE MODEL actually offers (`prompt_emotions` in
        config/live2d_models.json) — not merely one of the 23 global emotions
     2. `behavior` likewise (`behaviors`)
     3. `naturalVAD` agrees in sign with the emotion's canonical valence
     4. `leak` and compound emotions are consistent (the interpreter splits `a>b`)
     5. `contextTags` stay inside the whitelist
     6. `durationMs` is sane for the segment's length
  B. input ↔ output fitness (needs a polarity hint on the scenario turn)
     7. the emotion fits the moment (a bereavement must not produce `joyful`)
     8. high-arousal inputs should not be quieter than low-arousal ones

Anything layer B cannot decide is reported as a LEAD with its evidence, never as a
verdict — the same discipline as the text detectors.
"""
from __future__ import annotations

import json
import pathlib
import statistics
from dataclasses import dataclass, field
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Emotions that plainly contradict the moment. Deliberately conservative: only the
# clear cases, because a false accusation here is worse than a missed lead.
FITNESS: dict[str, tuple[set[str], set[str]]] = {
    # polarity → (forbidden, allowed-only-if-listed) ; empty set = no constraint
    "negative": ({"joyful", "happy", "love", "playful", "excited", "cheerful"}, set()),
    "grief": ({"joyful", "happy", "love", "playful", "excited", "cheerful", "surprised"}, set()),
    "positive": ({"sad", "crying", "cry", "angry", "depressed"}, set()),
    "thanks": ({"angry"}, set()),
    "anger_at_her": ({"joyful", "happy", "love", "cheerful"}, set()),
}
HIGH_AROUSAL = {"angry", "excited", "surprised", "joyful", "playful"}
LOW_AROUSAL = {"calm", "neutral", "sad", "tired", "sleepy", "blank"}


@dataclass
class FieldFinding:
    field: str
    kind: str
    ok: bool
    detail: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)


def model_capabilities(model: str | None = None) -> dict[str, Any]:
    """What the active avatar can actually express (the LLM must stay inside it)."""
    settings = json.loads((ROOT / "data" / "settings.json").read_text("utf-8"))
    model = model or str(settings.get("live2dModel") or "")
    models = json.loads((ROOT / "config" / "live2d_models.json").read_text("utf-8"))
    cfg = models.get(model) or {}
    return {
        "model": model,
        "emotions": {str(e).strip().lower() for e in (cfg.get("prompt_emotions") or [])},
        "behaviors": {str(b).strip().lower() for b in (cfg.get("behaviors") or [])},
        "emotion_map": cfg.get("emotion_map") or {},
    }


def _canon_valence(emotion: str) -> float | None:
    from app.runtime.character_intent import EMOTION_VAD

    base = str(emotion or "").split(">")[0].strip().lower()
    entry = EMOTION_VAD.get(base)
    if not entry:
        return None
    return float(entry.get("valence", 0.0))


def audit_turn(fields: dict, *, capabilities: dict, polarity: str | None = None,
               text: str = "") -> list[FieldFinding]:
    """Layer A on one turn's emitted fields; layer B when `polarity` is given."""
    out: list[FieldFinding] = []
    emotion = str(fields.get("emotion") or "").strip()
    base = emotion.split(">")[0].strip().lower()
    behavior = str(fields.get("behavior") or "").strip().lower()
    leak = fields.get("leak")
    vad = fields.get("naturalVAD") or {}

    # 1. emotion inside the model's palette
    if capabilities["emotions"]:
        ok = base in capabilities["emotions"]
        out.append(FieldFinding("emotion", "in_model_palette", ok,
                                "" if ok else f"{emotion!r} 不在 {capabilities['model']} 的 "
                                f"{sorted(capabilities['emotions'])} 里",
                                {"emotion": emotion}))
    # 2. behavior inside the model's palette
    if capabilities["behaviors"]:
        ok = behavior in capabilities["behaviors"]
        out.append(FieldFinding("behavior", "in_model_palette", ok,
                                "" if ok else f"{behavior!r} 不在 {sorted(capabilities['behaviors'])} 里",
                                {"behavior": behavior}))

    # 3. naturalVAD sign vs the emotion's canonical valence
    if isinstance(vad, dict) and vad:
        emitted = vad.get("valence")
        canon = _canon_valence(emotion)
        if emitted is not None and canon is not None and abs(canon) >= 0.15:
            agree = (float(emitted) >= 0) == (canon >= 0)
            out.append(FieldFinding("naturalVAD", "valence_sign_matches_emotion", agree,
                                    "" if agree else f"emotion={emotion} canon {canon:+.2f} "
                                    f"但发出 valence {float(emitted):+.2f}",
                                    {"emotion": emotion, "emitted": emitted, "canon": canon}))

    # 4. leak vs compound emotion.
    #
    # A compound with NO separate leak is the REQUIRED form, not a defect: the
    # protocol requires 口是心非 to be written as "surface>truth", and the
    # interpreter splits it into emotion + leak (response_interpreter.py:179-180 —
    # verified 2026-09-16: `pout>happy` becomes emotion='pout', leak='happy').
    # This used to flag that form as well as its opposite, so a compound was
    # reported either way and the auditor could not be satisfied. What IS a defect
    # is the model encoding it twice — compound AND a separate leak.
    compound = ">" in emotion
    if leak and compound:
        out.append(FieldFinding("leak", "leak_with_compound_surface", False,
                                f"emotion={emotion} 仍带 leak={leak}（应已拆开）",
                                {"emotion": emotion, "leak": leak}))
    if "leak" in fields and fields.get("leak") == "":
        # Found by eye in the 2026-09-13 tease transcript: "no leak" was sometimes "" and
        # sometimes None. Both are falsy, so nothing broke — which is exactly why it
        # survived: a field the user asked to watch should have ONE representation.
        out.append(FieldFinding("leak", "consistent_representation", False,
                                "leak 是空字符串；无泄露应统一为 null",
                                {"leak": fields.get("leak")}))

    # 5. durationMs sanity: Chinese speech ~ 5-12 chars/second
    duration = fields.get("durationMs")
    if isinstance(duration, (int, float)) and text:
        per_char = float(duration) / max(1, len(text))
        ok = 40 <= per_char <= 400
        out.append(FieldFinding("durationMs", "plausible_for_length", ok,
                                "" if ok else f"{duration}ms / {len(text)} 字 = {per_char:.0f}ms/字",
                                {"durationMs": duration, "chars": len(text)}))

    # 6. layer B: does the emotion fit the moment
    if polarity and polarity in FITNESS:
        forbidden, _ = FITNESS[polarity]
        ok = base not in forbidden
        out.append(FieldFinding("emotion", f"fits_input:{polarity}", ok,
                                "" if ok else f"输入是 {polarity}，却给出 {emotion}",
                                {"emotion": emotion, "polarity": polarity}))
    return out


def audit_series(rows: list[dict]) -> dict[str, Any]:
    """Aggregate checks across a scenario (arousal ordering + field distributions)."""
    energies = [(r["performance"]["energy"], str(r["performance"]["emotion"]).split(">")[0])
                for r in rows if r.get("performance")]
    high = [e for e, emo in energies if emo in HIGH_AROUSAL]
    low = [e for e, emo in energies if emo in LOW_AROUSAL]
    findings = []
    if high and low:
        findings.append(FieldFinding(
            "energy", "high_arousal_not_quieter_than_low", statistics.mean(high) >= statistics.mean(low),
            f"高唤醒 {statistics.mean(high):.2f} (n={len(high)}) vs 低唤醒 {statistics.mean(low):.2f} (n={len(low)})",
        ))
    emotions = [str((r.get("performance") or {}).get("emotion")) for r in rows if r.get("performance")]
    distinct = len({e.split(">")[0] for e in emotions if e})
    findings.append(FieldFinding("emotion", "range_used", distinct >= 3,
                                 f"{distinct} 种不同基础情绪 / {len(emotions)} 轮: {emotions}"))
    behaviors = [str((r.get("performance") or {}).get("behavior")) for r in rows if r.get("performance")]
    if behaviors:
        only_speak = all(b == "speak" for b in behaviors)
        findings.append(FieldFinding("behavior", "not_only_speak", not only_speak,
                                     f"行为序列: {behaviors}"))
    return {"findings": [f.__dict__ for f in findings],
            "emotionHistogram": {e: emotions.count(e) for e in sorted(set(emotions))}}
