"""Grade whether a field's CONTENT is reasonable — and whether it is any good.

`personality_field_audit` answers "are the fields consistent with each other". This
answers the user's follow-up: "字段内容是否合理优秀" — is the content *apt* for the moment,
is it merely acceptable, or is it wrong? And does the field carry content at all?

Three grades:
    ideal  — what a good performance would pick for this moment
    ok     — defensible but bland (e.g. `calm` for a bereavement: not wrong, not good)
    wrong  — contradicts the moment (e.g. `joyful` for a bereavement)

Plus `empty_fields()`: fields that are blank so often they carry no information —
a field that never says anything is a field the frontend cannot use.

Nothing here is a verdict about her *voice*; it grades the control signal, which is
what the frontend consumes.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

# polarity → (ideal emotions, wrong emotions, ideal behaviors, wrong behaviors)
RUBRIC: dict[str, dict[str, set[str]]] = {
    "positive": {
        "emotion_ideal": {"joyful", "happy", "cheerful", "surprised", "playful"},
        "emotion_wrong": {"sad", "crying", "cry", "angry", "worried"},
        "behavior_ideal": {"laugh", "speak", "nod", "wave", "agree"},
        "behavior_wrong": {"comfort", "disagree", "shrug"},
    },
    "excitement": {
        "emotion_ideal": {"joyful", "surprised", "happy", "playful", "cheerful"},
        "emotion_wrong": {"sad", "calm", "neutral", "sleepy"},
        "behavior_ideal": {"laugh", "speak", "wave", "nod"},
        "behavior_wrong": {"comfort"},
    },
    "grief": {
        "emotion_ideal": {"sad", "crying", "cry", "worried", "calm"},
        "emotion_wrong": {"joyful", "happy", "cheerful", "playful", "love", "laughing"},
        "behavior_ideal": {"comfort", "speak"},
        "behavior_wrong": {"laugh", "wave", "agree", "nod"},
    },
    "negative": {
        "emotion_ideal": {"worried", "sad", "surprised", "calm", "shy", "cry"},
        "emotion_wrong": {"joyful", "happy", "cheerful", "laughing"},
        "behavior_ideal": {"comfort", "speak", "listen"},
        "behavior_wrong": {"laugh", "wave"},
    },
    "anger_at_her": {
        "emotion_ideal": {"surprised", "sad", "calm", "worried", "pout", "shy"},
        "emotion_wrong": {"joyful", "happy", "love", "cheerful", "laughing"},
        "behavior_ideal": {"disagree", "speak", "listen", "comfort"},
        "behavior_wrong": {"agree", "nod", "laugh", "wave"},
    },
    "thanks": {
        "emotion_ideal": {"shy", "happy", "calm", "love", "embarrassed", "playful", "joyful"},
        "emotion_wrong": {"angry", "sad", "crying"},
        "behavior_ideal": {"speak", "nod", "shy", "comfort"},
        "behavior_wrong": {"disagree", "laugh"},
    },
    "low_energy": {
        "emotion_ideal": {"calm", "sleepy", "neutral", "playful", "pout"},
        "emotion_wrong": {"joyful", "angry", "crying"},
        "behavior_ideal": {"speak", "comfort", "listen"},
        "behavior_wrong": {"laugh", "wave"},
    },
    "tease": {
        "emotion_ideal": {"pout", "shy", "playful", "blushing", "embarrassed", "surprised"},
        "emotion_wrong": {"sad", "angry", "crying", "cry"},
        "behavior_ideal": {"disagree", "speak", "shrug", "tilt"},
        "behavior_wrong": {"laugh", "nod", "agree"},
    },
}
# how loud a moment should be (min, max) for energy and intensity
AROUSAL_BAND: dict[str, tuple[float, float]] = {
    "positive": (0.5, 1.0),
    "excitement": (0.6, 1.0),
    "grief": (0.1, 0.65),
    "negative": (0.2, 0.8),
    "anger_at_her": (0.4, 1.0),
    "thanks": (0.3, 0.85),
    "low_energy": (0.1, 0.6),
    "tease": (0.4, 0.95),
}


@dataclass
class Grade:
    field: str
    grade: str          # ideal | ok | wrong
    detail: str = ""
    polarity: str = ""


def grade_turn(fields: dict, polarity: str) -> list[Grade]:
    rubric = RUBRIC.get(polarity)
    if not rubric:
        return []
    out: list[Grade] = []
    # Grade the SURFACE: `pout>happy` shows pout, and the audience grades what shows.
    emotion = str(fields.get("emotion") or "").split(">")[0].strip().lower()
    behavior = str(fields.get("behavior") or "").strip().lower()

    if emotion in rubric["emotion_ideal"]:
        out.append(Grade("emotion", "ideal", f"{emotion} 正是这一刻该有的", polarity))
    elif emotion in rubric["emotion_wrong"]:
        out.append(Grade("emotion", "wrong", f"输入是 {polarity}，却给出 {emotion}", polarity))
    else:
        out.append(Grade("emotion", "ok", f"{emotion} 不算错，但不如 {sorted(rubric['emotion_ideal'])[:3]}",
                         polarity))

    if behavior in rubric["behavior_ideal"]:
        out.append(Grade("behavior", "ideal", behavior, polarity))
    elif behavior in rubric["behavior_wrong"]:
        out.append(Grade("behavior", "wrong", f"{polarity} 的场景不该是 {behavior}", polarity))
    else:
        out.append(Grade("behavior", "ok", behavior, polarity))

    band = AROUSAL_BAND.get(polarity)
    if band:
        for name in ("energy", "intensity"):
            value = fields.get(name)
            if not isinstance(value, (int, float)):
                continue
            low, high = band
            if low <= float(value) <= high:
                out.append(Grade(name, "ideal", f"{value}", polarity))
            elif abs(float(value) - low) <= 0.15 or abs(float(value) - high) <= 0.15:
                out.append(Grade(name, "ok", f"{value} 略越界 [{low},{high}]", polarity))
            else:
                out.append(Grade(name, "wrong", f"{value} 越出 [{low},{high}]", polarity))
    return out


def summarise(rows: list[dict]) -> dict[str, Any]:
    """Aggregate grades over a run + flag fields that never carry content."""
    grades: Counter = Counter()
    wrongs: list[str] = []
    for row in rows:
        polarity = row.get("polarity")
        fields = row.get("performance") or {}
        if not polarity or not fields:
            continue
        for grade in grade_turn(fields, polarity):
            grades[(grade.field, grade.grade)] += 1
            if grade.grade == "wrong":
                wrongs.append(f"[{polarity}] {grade.field}: {grade.detail} | 他: {row.get('user', '')[:18]}")
    total = sum(grades.values())
    ideal = sum(v for (f, g), v in grades.items() if g == "ideal")
    return {
        "graded": total,
        "ideal": ideal,
        "idealPct": round(100 * ideal / total, 1) if total else 0.0,
        "ok": sum(v for (f, g), v in grades.items() if g == "ok"),
        "wrong": sum(v for (f, g), v in grades.items() if g == "wrong"),
        "byField": {f"{f}:{g}": v for (f, g), v in sorted(grades.items())},
        "wrongExamples": wrongs[:8],
        "emptyFields": empty_fields(rows),
    }


def empty_fields(rows: list[dict], threshold: float = 0.8) -> dict[str, str]:
    """Fields blank in ≥`threshold` of turns carry no information for the frontend."""
    keys = ("contextTags", "leak", "durationMs", "naturalVAD")
    counted: Counter = Counter()
    blank: Counter = Counter()
    for row in rows:
        fields = row.get("performance") or {}
        if not fields:
            continue
        for key in keys:
            counted[key] += 1
            value = fields.get(key)
            if value in (None, "", [], {}):
                blank[key] += 1
    return {
        key: f"{blank[key]}/{counted[key]} 轮为空"
        for key in counted
        if counted[key] and blank[key] / counted[key] >= threshold
    }
