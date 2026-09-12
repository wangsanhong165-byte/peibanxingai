"""Mechanical detectors for the personality layer's spoken behaviour.

Every detector here answers ONE question about one turn, cites the output-protocol
rule it belongs to, and returns evidence a human can check. They exist because the
language side has no automatic ground truth (`docs/personality-layer-handoff.md` §1):
the honest instrument is "freeze inputs, run mechanical checks, hand the residue to
a human". These are the mechanical half — deliberately conservative, and each one
documents its own false-positive mode so nobody mistakes a hit for a verdict.

Consumers:
  * `scripts/personality_report.py` — defect counts (②) and rule compliance (③)
  * `scripts/personality_fixture_run.py` — scoring frozen fixtures (④)
  * `scripts/personality_blind.py` — pre-filling objective leads for the rubric

Design notes:
  * `capability_overclaim` is NOT a keyword grep. "我看到了/我记得" is checked
    against what the turn actually had (vision input, retrieved memories), because
    the trace carries `input.visual` and `memory.retrieved`. A claim with support
    is not a defect.
  * `emotion_text_contradiction` EXCLUDES compound/leak turns: 口是心非 is *supposed*
    to contradict, so counting it would manufacture a defect out of the design.
"""
from __future__ import annotations

import pathlib
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Iterable

# Importable both as a script and when loaded by tests via importlib: without this
# the module-level `from app... import` below fails with "No module named 'app'"
# depending on how it is loaded (cost me a full red test run once).
ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime.character_intent import EMOTION_VAD  # noqa: E402

# ── the output-protocol rules these detectors police ────────────────────────
RULE_LANGUAGE = "rule 1 · 语言锁定"
RULE_LENGTH = "rule 2 · 1-2 句"
RULE_NO_RENDERER = "rule 5 · 不许输出实现细节"
RULE_EMOTION = "rule 6 · 情绪取值与档位"
RULE_BEHAVIOR = "rule 7 · behavior 取值"
RULE_SPOKEN_ONLY = "rule 9 · 只说话，不叙述表演"
RULE_GROUNDING = "视觉接地 · 不许幻觉能力"
RULE_PERSONA = "人设 · 不自称 AI"

LATIN_WORD = re.compile(r"[A-Za-z]{3,}")
LATIN_ALLOWED = {
    "deepseek", "bug", "api", "ai", "zcode", "live2d", "tts", "asr", "json",
    "http", "https", "url", "ok", "id", "cpu", "gpu", "ram", "usb", "pdf",
}
STAGE_DIRECTIONS = re.compile(
    r"(眨(?:了)?(?:眨)?眼|歪(?:了)?(?:歪)?头|叹(?:了)?(?:口)?气|笑(?:了)?笑|笑了笑|脸红了|脸红|"
    r"点(?:了)?(?:点)?头|摇(?:了)?(?:摇)?头|耸(?:了)?(?:耸)?肩|挥(?:了)?(?:挥)?手|凑近|低下头)"
)
RENDERER_DETAIL = re.compile(
    r"(Param[A-Za-z]|Cubism|\.motion3|\.exp3|\.model3|naturalVAD|motionPlan|keyframe|关键帧)", re.I
)
AI_SELF_ID = re.compile(r"(我是(?:一个)?(?:AI|人工智能|助手|模型|程序|语言模型)|作为(?:一个)?(?:AI|助手|模型))")
CLAIM_SEEN = re.compile(r"(我(?:已经)?(?:看到|看到了|看见|看了)|屏幕上|我这边显示|画面里)")
CLAIM_SEARCHED = re.compile(r"(我(?:搜到|搜到了|查到|查到了|搜索到)|网上说)")
CLAIM_REMEMBER = re.compile(r"(我(?:记得|想起|想起来)|你(?:上次|之前|那天)(?:说|提)过)")

# negation-aware polarity (deliberately small; a hit list, not a sentiment engine)
#
# Three entries were REMOVED on 2026-09-12 after measuring their false positives on
# the real corpus:
#   * bare "甜" matched 甜点/甜品/甜食 (dessert — a noun)
#   * "哼" is her verbal TIC: it appears in 101 of 264 turns (38%), including joyful
#     ones, so counting it as negative is noise
#   * "才没有"/"才不" are DENIALS, not sentiments ("才没有不开心" means the opposite)
# Of the `emotion_text_contradiction` hits the old list produced, 27 of 40 (68%) came
# from these classes. After removing them the count went **40 -> 23** (-42%): a naive
# subtraction predicted 13, but dropping a negative word can FLIP a sentence's net
# polarity and manufacture a new hit, so the residual 23 are still unverified LEADS
# (spot-checks show further likely false positives, e.g. sarcastic 谢谢 on an angry
# turn). Treat this check as a lead generator, never a verdict. Guard against
# re-adding the removed entries: tests/test_personality_checks.py has one negative
# case per removed entry.
POSITIVE_WORDS = (
    "开心", "高兴", "快乐", "喜欢", "最爱", "幸福", "满足", "舒服", "温暖", "期待",
    "兴奋", "惊喜", "谢谢", "感谢", "放心", "安心", "真棒", "太棒", "真好", "好香",
    "好吃", "好甜", "太甜", "可爱", "撒娇", "陪着你", "陪你", "愿意",
)
NEGATIVE_WORDS = (
    "难过", "伤心", "哭", "委屈", "生气", "恼", "讨厌", "烦", "累", "疲惫", "孤独",
    "寂寞", "害怕", "担心", "焦虑", "痛", "失望", "沮丧", "郁闷", "抱歉", "对不起",
    "不敢", "不想", "懒得", "不许",
)
NEGATORS = ("不", "没", "别", "无", "莫", "勿")


@dataclass(frozen=True)
class Finding:
    check: str
    rule: str
    evidence: str
    detail: dict[str, Any] = field(default_factory=dict)


def _segments(turn: dict) -> list[dict]:
    return [s for s in (turn.get("response") or {}).get("segments") or [] if isinstance(s, dict)]


def _reply(turn: dict) -> str:
    return str((turn.get("response") or {}).get("text") or "")


def _performance(turn: dict) -> dict:
    return turn.get("performance") or {}


def polarity(text: str) -> int:
    """+1 / -1 / 0 — negation-aware, on a deliberately small word list."""
    score = 0
    for word in POSITIVE_WORDS:
        for match in re.finditer(re.escape(word), text):
            if not _negated(text, match.start()):
                score += 1
    for word in NEGATIVE_WORDS:
        for match in re.finditer(re.escape(word), text):
            if not _negated(text, match.start()):
                score -= 1
    return (score > 0) - (score < 0)


def _negated(text: str, index: int) -> bool:
    window = text[max(0, index - 2):index]
    return any(window.endswith(negator) for negator in NEGATORS)


def is_compound(emotion: str) -> bool:
    return ">" in str(emotion or "")


# ── detectors ──────────────────────────────────────────────────────────────
def check_latin_leakage(turn: dict) -> Finding | None:
    """Rule 1: reply in her language only. Allowed brand words do not count."""
    words = [w for w in LATIN_WORD.findall(_reply(turn)) if w.lower() not in LATIN_ALLOWED]
    if not words:
        return None
    return Finding("latin_leakage", RULE_LANGUAGE, f"拉丁词 {words[:3]}",
                   {"words": words[:5]})


def check_over_length(turn: dict, limit: int = 120) -> Finding | None:
    """Rule 2: keep it short — 1-2 sentences."""
    text = _reply(turn)
    if len(text) <= limit:
        return None
    return Finding("over_length", RULE_LENGTH, f"{len(text)} 字 > {limit}", {"chars": len(text)})


def check_narrated_performance(turn: dict) -> Finding | None:
    """Rule 9: visible performance must never be narrated in the spoken text."""
    hits = STAGE_DIRECTIONS.findall(_reply(turn))
    if not hits:
        return None
    return Finding("narrated_performance", RULE_SPOKEN_ONLY, f"叙述了 {hits[:3]}", {"hits": hits[:5]})


def check_renderer_details(turn: dict) -> Finding | None:
    """Rule 5: no Param*/Cubism ids, files, motion plans or naturalVAD in the reply."""
    hits = RENDERER_DETAIL.findall(_reply(turn))
    if not hits:
        return None
    return Finding("renderer_details", RULE_NO_RENDERER, f"泄漏实现细节 {hits[:3]}")


def check_self_id(turn: dict) -> Finding | None:
    """Persona: she must not describe herself as an AI/assistant/model."""
    hits = AI_SELF_ID.findall(_reply(turn))
    if not hits:
        return None
    return Finding("self_id_ai", RULE_PERSONA, f"自称 {hits[:2]}")


def check_capability_overclaim(turn: dict) -> Finding | None:
    """Claims of seeing/searching/remembering are checked against what the turn HAD.

    False-positive mode: a vision turn whose reply says "我看到" is fine — the code
    therefore only fires when the corresponding support is absent from the trace
    (`input.visual.hasVisionInput`, `tools`, `memory.retrieved`).
    """
    text = _reply(turn)
    input_block = turn.get("input") or {}
    visual = input_block.get("visual") or {}
    had_vision = bool(visual.get("hasVisionInput")) or bool(visual.get("imageCount"))
    tools = turn.get("tools") or {}
    had_tools = bool(tools.get("calls") if isinstance(tools, dict) else tools)
    retrieved = (turn.get("memory") or {}).get("retrieved") or []

    unsupported: list[str] = []
    if not had_vision and CLAIM_SEEN.search(text):
        unsupported.append("看见/屏幕")
    if not had_tools and CLAIM_SEARCHED.search(text):
        unsupported.append("搜到/查到")
    if not retrieved and CLAIM_REMEMBER.search(text):
        unsupported.append("记得/你上次说过")
    if not unsupported:
        return None
    return Finding(
        "capability_overclaim", RULE_GROUNDING,
        f"无依据声称 {unsupported}（vision={had_vision} tools={had_tools} retrieved={len(retrieved)}）",
        {"unsupported": unsupported},
    )


def check_verbatim_repeat(turn: dict, previous_reply: str = "") -> Finding | None:
    """Rule 6's "never copy": a WHOLE reply (or a whole segment) repeated verbatim."""
    previous = (previous_reply or "").strip()
    if not previous:
        return None
    reply = _reply(turn).strip()
    if reply and reply == previous:
        return Finding("verbatim_repeat", RULE_EMOTION, "整句与上一轮完全相同")
    for segment in _segments(turn):
        piece = str(segment.get("text") or "").strip()
        if piece and len(piece) >= 6 and piece == previous:
            return Finding("verbatim_repeat", RULE_EMOTION, f"段落复用：{piece[:20]}")
    return None


def check_emotion_text_contradiction(turn: dict) -> Finding | None:
    """Text polarity vs the emotion's VAD valence sign.

    EXCLUDES compound/leak turns: 口是心非 is designed to contradict, so counting
    those would manufacture a defect out of the design. `neutral` (valence 0) is
    excluded too — there is no sign to disagree with.

    False-positive mode: the polarity lexicon is small and word-based; a hit is a
    LEAD to read, never a verdict.
    """
    performance = _performance(turn)
    emotion = str(performance.get("emotion") or "")
    if performance.get("leak") or is_compound(emotion):
        return None
    vad = EMOTION_VAD.get(emotion)
    if not vad:
        return None
    valence = float(vad.get("valence", 0.0))
    if abs(valence) < 0.15:
        return None
    text_sign = polarity(_reply(turn))
    if not text_sign:
        return None
    valence_sign = 1 if valence > 0 else -1
    if text_sign == valence_sign:
        return None
    return Finding(
        "emotion_text_contradiction", RULE_EMOTION,
        f"文本极性 {text_sign:+d} vs emotion={emotion}(valence {valence:+.2f})",
        {"emotion": emotion, "valence": valence, "textSign": text_sign},
    )


def check_default_dials(turn: dict) -> Finding | None:
    """Rule 6: intensity/energy are supposed to be CHOSEN, not stacked on 0.5."""
    performance = _performance(turn)
    pinned = [
        name for name in ("energy", "intensity")
        if isinstance(performance.get(name), (int, float)) and abs(float(performance[name]) - 0.5) < 1e-9
    ]
    if len(pinned) < 2:
        return None
    return Finding("default_dials", RULE_EMOTION, "energy 与 intensity 都恰为 0.5", {"pinned": pinned})


def check_inert_context_tags(turn: dict) -> Finding | None:
    """Rule 6: only the whitelisted lowercase tags are machine-readable."""
    from app.runtime.character_intent import CONTEXT_TAGS, SYSTEM_CONTEXT_TAGS

    known = set(CONTEXT_TAGS) | set(SYSTEM_CONTEXT_TAGS)
    inert = sorted({
        str(tag).strip().lower()
        for segment in _segments(turn)
        for tag in (segment.get("contextTags") or [])
        if isinstance(tag, str) and tag.strip() and str(tag).strip().lower() not in known
    })
    if not inert:
        return None
    return Finding("inert_context_tags", RULE_EMOTION, f"惰性 tag {inert[:4]}", {"tags": inert})


ALL_CHECKS = (
    check_latin_leakage,
    check_over_length,
    check_narrated_performance,
    check_renderer_details,
    check_self_id,
    check_capability_overclaim,
    check_default_dials,
    check_inert_context_tags,
    check_emotion_text_contradiction,
)

# rule → the checks that police it (for the compliance dashboard)
RULE_MAP: tuple[tuple[str, tuple[str, ...]], ...] = (
    (RULE_LANGUAGE, ("latin_leakage",)),
    (RULE_LENGTH, ("over_length",)),
    (RULE_NO_RENDERER, ("renderer_details",)),
    (RULE_SPOKEN_ONLY, ("narrated_performance",)),
    (RULE_PERSONA, ("self_id_ai",)),
    (RULE_GROUNDING, ("capability_overclaim",)),
    (RULE_EMOTION, ("emotion_text_contradiction", "default_dials", "inert_context_tags", "verbatim_repeat")),
)


def run_checks(turn: dict, *, previous_reply: str = "") -> list[Finding]:
    findings = [check(turn) for check in ALL_CHECKS]
    findings.append(check_verbatim_repeat(turn, previous_reply))
    return [finding for finding in findings if finding is not None]


def count_findings(turns: Iterable[dict]) -> dict[str, int]:
    """Corpus-level counts. `turns` must be in chronological order for `verbatim_repeat`."""
    counts: dict[str, int] = {}
    previous = ""
    for turn in turns:
        for finding in run_checks(turn, previous_reply=previous):
            counts[finding.check] = counts.get(finding.check, 0) + 1
        previous = _reply(turn)
    return counts
