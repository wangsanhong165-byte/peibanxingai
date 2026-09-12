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
from difflib import SequenceMatcher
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
RULE_INITIATIVE = "主动轮 · 别念话题笔记"
RULE_REPEAT = "跨轮 · 不复读自己"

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
CLAIM_SEEN = re.compile(
    r"(我(?:已经)?(?:看到|看到了|看见|看了)|我[^，。！？\s]{0,4}(?:看着|盯着)|屏幕上|我这边显示|画面里)"
)
CLAIM_SEARCHED = re.compile(r"(我(?:搜到|搜到了|查到|查到了|搜索到)|网上说)")
CLAIM_REMEMBER = re.compile(r"(我(?:记得|想起|想起来)|你(?:上次|之前|那天)(?:说|提)过)")

# the initiative payload's shape (app/runtime/prompts.py:50-68)
_INITIATIVE_NOTE = re.compile(r"要提及的话题:\s*(.+)")
_INITIATIVE_HISTORY = "最近对话:"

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
    """Rule 1: reply in her language only. Allowed brand words do not count.

    Measured false positive (2026-09-12, live probe): "…还有那次 Live2D 换装…" was
    flagged because the tokenizer saw `Live` inside the product name. Product names
    are Latin by nature, so they are stripped before scanning rather than added to
    the allowlist one fragment at a time.
    """
    text = re.sub(r"(?i)live2d", " ", _reply(turn))
    words = [w for w in LATIN_WORD.findall(text) if w.lower() not in LATIN_ALLOWED]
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


def check_initiative_note_echo(turn: dict, min_chars: int = 6) -> Finding | None:
    """An initiative turn must not simply re-say the note it was handed.

    The initiative payload carries `要提及的话题: <a whole pre-written sentence>`
    (`app/runtime/prompts.py:53`) and its rules never ask her to answer the user —
    so restating the note is the most compliant thing the model can do. Measured on
    a real pair (2026-09-12 22:52): note "唱歌这条：…甜点端上来才考虑哼两句…" →
    reply "…焦糖布丁端上来，本鲸鱼娘才考虑哼两句给你听", sharing "才考虑哼两句".

    A long shared run is strong evidence; the shared text is returned so a human can
    judge whether it is parroting or a deliberate callback. Threshold 6 chars because
    Chinese is dense (6 chars ≈ a clause).
    """
    note = initiative_note(turn)
    if not note:
        return None
    reply = _reply(turn)
    size, shared = _longest_common(note, reply)
    if size < min_chars:
        return None
    return Finding(
        "initiative_note_echo", RULE_INITIATIVE,
        f"与话题笔记共有 {size} 字：{shared!r}",
        {"shared": shared, "size": size},
    )


def check_near_repeat(turn: dict, recent_replies: Iterable[str] = (), min_chars: int = 8) -> Finding | None:
    """Not just verbatim: the same thing said again in slightly different words.

    `check_verbatim_repeat` only fires on whole-unit equality, which missed the
    2026-09-12 pattern (two initiative turns two minutes apart, both re-raising the
    same dessert debt — "端上来我才考虑哼两句" then "甜点端上来才考虑哼两句").
    Threshold 8 chars: high enough that shared stock phrases ("不过你还记得") do not
    trip it, and the shared text is reported so the call can be checked.
    """
    reply = _reply(turn).strip()
    if len(reply) < min_chars:
        return None
    best = (0, "")
    for previous in recent_replies:
        previous = (previous or "").strip()
        if not previous:
            continue
        size, shared = _longest_common(reply, previous)
        if size > best[0]:
            best = (size, shared)
    if best[0] < min_chars:
        return None
    return Finding(
        "self_near_repeat", RULE_REPEAT,
        f"与最近自己的话共有 {best[0]} 字：{best[1]!r}",
        {"shared": best[1], "size": best[0]},
    )


# ── context linkage: containment + a control distribution ───────────────────
#
# The first attempt at "does she connect to what he just said" used a character-level
# longest common substring and reported "99% weak" — useless, because natural
# conversation does not have to share characters, so the metric could not tell
# "picked up the thread" from "ignored it". It was declared invalid and then, worse,
# the only metric that DID work (cadence) silently took over the priority — the user
# caught that. This is the replacement, and its 口径 is deliberately comparative:
# the same number is computed for ORDINARY replies, which answer him by construction,
# so the gap means something and the absolute value does not.
STOP_CHARS = set(
    "的了是我你他她它们不在都还很就也把被和与对会要能可以这那有些个吗呢啊吧嘛哦呀嗯哼"
    "一二三四五六七八九十上下前后什么怎么为因为所以但是不过然后现在时候一点没别让给"
    "好起来去做说想看听知道觉得真的吗哈嘿哎呀哪谁多少"
)


def content_bigrams(text: str) -> set[str]:
    """Topical 2-char windows (function characters removed) + Latin/digit tokens."""
    cleaned = "".join(ch if (ch.isalnum() or "\u4e00" <= ch <= "\u9fff") else " " for ch in text)
    grams = {
        cleaned[i:i + 2]
        for i in range(len(cleaned) - 1)
        if all("\u4e00" <= c <= "\u9fff" for c in cleaned[i:i + 2])
        and not (set(cleaned[i:i + 2]) & STOP_CHARS)
    }
    grams |= {
        word.lower() for word in cleaned.split()
        if len(word) > 1 and any(c.isascii() and c.isalnum() for c in word)
    }
    return grams


def linkage_containment(reply: str, reference: str) -> float:
    """Share of the reply's topical bigrams that came from `reference` (0..1)."""
    grams = content_bigrams(reply)
    if not grams or not reference.strip():
        return 0.0
    return len(grams & content_bigrams(reference)) / len(grams)


def is_synthetic_prompt(text: str) -> bool:
    """Test prompts typed into the app pollute the reference distribution."""
    markers = ("请只用", "不要描述", "用一句话", "回应这份", "只回答", "输出JSON", "system prompt")
    return any(marker in text for marker in markers)


def _longest_common(left: str, right: str) -> tuple[int, str]:
    """Longest common substring via difflib (C-implemented: a hand-rolled DP over
    ~500 turns x 3 comparisons was too slow to run interactively)."""
    if not left or not right:
        return 0, ""
    match = SequenceMatcher(None, left, right, autojunk=False).find_longest_match(
        0, len(left), 0, len(right)
    )
    return match.size, left[match.a:match.a + match.size]


def initiative_note(turn: dict) -> str:
    """The note the runtime handed her, or "" for a normal turn."""
    raw = str((turn.get("input") or {}).get("text") or "")
    found = _INITIATIVE_NOTE.search(raw)
    return found.group(1).strip() if found else ""


def initiative_history(turn: dict) -> str:
    """The `最近对话:` block of an initiative payload (context she was given)."""
    raw = str((turn.get("input") or {}).get("text") or "")
    if _INITIATIVE_HISTORY not in raw:
        return ""
    return raw.split(_INITIATIVE_HISTORY, 1)[1].split("\n规则:", 1)[0].strip()


def is_initiative(turn: dict) -> bool:
    return bool(initiative_note(turn))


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
    check_initiative_note_echo,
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
    (RULE_INITIATIVE, ("initiative_note_echo",)),
    (RULE_REPEAT, ("verbatim_repeat", "self_near_repeat")),
)


def run_checks(
    turn: dict, *, previous_reply: str = "", recent_replies: tuple[str, ...] = ()
) -> list[Finding]:
    findings = [check(turn) for check in ALL_CHECKS]
    findings.append(check_verbatim_repeat(turn, previous_reply))
    # `previous_reply` alone misses "she said the same thing in different words",
    # which is exactly how the 2026-09-12 initiative turns read: two minutes apart,
    # both pushing the same debt. Hence a window, not a single previous turn.
    window = recent_replies or ((previous_reply,) if previous_reply else ())
    findings.append(check_near_repeat(turn, window))
    return [finding for finding in findings if finding is not None]


def count_findings(turns: Iterable[dict]) -> dict[str, int]:
    """Corpus-level counts. `turns` must be in chronological order (repeat checks)."""
    counts: dict[str, int] = {}
    window: list[str] = []
    for turn in turns:
        for finding in run_checks(turn, previous_reply=window[-1] if window else "",
                                  recent_replies=tuple(window[-3:])):
            counts[finding.check] = counts.get(finding.check, 0) + 1
        reply = _reply(turn).strip()
        if reply:
            window.append(reply)
            window = window[-3:]
    return counts
