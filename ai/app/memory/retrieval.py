"""Deterministic hybrid scoring for local memory retrieval."""

from __future__ import annotations

import math
import os
import re
import time
from difflib import SequenceMatcher
from typing import Any, Optional

_ALIASES = {
    "bug": "程序错误",
    "报错": "程序错误",
    "错误": "程序错误",
    "爱吃": "喜欢",
    "爱好": "喜欢",
    "喜好": "喜欢",
    "烦": "烦躁",
    "记得": "记忆",
}


def normalize(text: str) -> str:
    value = str(text or "").lower()
    for source, target in _ALIASES.items():
        value = value.replace(source, target)
    return re.sub(r"[\W_]+", "", value, flags=re.UNICODE)


def _ngrams(value: str, size: int = 2) -> set[str]:
    if len(value) < size:
        return {value} if value else set()
    return {value[i:i + size] for i in range(len(value) - size + 1)}


def document_frequencies(candidates: list[dict[str, Any]]) -> dict[str, int]:
    """Per-candidate-set bigram document frequencies (incl. tags).

    Computed once per search call over the whole candidate list; lets the
    lexical channel down-weight high-frequency grams ("喜欢" appears in every
    preference and must not count as evidence of relevance).
    """
    counts: dict[str, int] = {"__total__": 0}
    for item in candidates:
        grams = set(_ngrams(normalize(item.get("content") or item.get("fact") or "")))
        grams |= set(_ngrams(normalize(" ".join(str(t) for t in item.get("tags") or []))))
        grams.discard("")
        counts["__total__"] += 1
        for gram in grams:
            counts[gram] = counts.get(gram, 0) + 1
    return counts


def _weighted_overlap(
    qgrams: set[str], cgrams: set[str], df: dict[str, int] | None
) -> float:
    shared = qgrams & cgrams
    if not qgrams or not shared:
        return 0.0
    if not df:
        return len(shared) / len(qgrams)
    total = max(1, df.get("__total__", 1))

    def idf(gram: str) -> float:
        return math.log(1.0 + total / max(1, df.get(gram, 0)))

    return sum(idf(g) for g in shared) / sum(idf(g) for g in qgrams)


def _idf_dice(qgrams: set[str], cgrams: set[str], df: dict[str, int]) -> float:
    """IDF-weighted Dice coefficient (diagnostic/ranking aid, not a gate).

    Kept for score diagnostics; do NOT use as an evidence gate: preference-
    frame queries ("你知道我爱吃什么吗" → alias 喜欢; "我最喜欢吃的水果") are
    linguistically identical in structure whether or not a matching memory
    exists, so no bigram threshold can separate paraphrase recall from
    abstention — that separation lives downstream (temporal anchor + honest
    replies) and in stronger embedding models.
    """
    shared = qgrams & cgrams
    if not shared:
        return 0.0
    total = max(1, df.get("__total__", 1))

    def idf(gram: str) -> float:
        return math.log(1.0 + total / max(1, df.get(gram, 0)))

    return 2 * sum(idf(g) for g in shared) / (
        sum(idf(g) for g in qgrams) + sum(idf(g) for g in cgrams)
    )


def _text_overlap(query_norm: str, text_norm: str, qgrams: set[str]) -> float:
    """Normalized overlap of the query against one auxiliary text."""
    if not query_norm or not text_norm:
        return 0.0
    if query_norm in text_norm or text_norm in query_norm:
        return 1.0
    tgrams = _ngrams(text_norm)
    if not tgrams:
        return 0.0
    return len(qgrams & tgrams) / max(1, len(qgrams))


# ── question scaffolding is not a topic ───────────────────────────────────
# A retrieval key earns its keep by naming WHAT the memory is about. Keys that
# only spell out the question ("我最喜欢", "我是做什么的") match every question
# with that shape, which is exactly how abstention broke: the query
# "我最喜欢吃的水果是什么" reached "用户最喜欢的数字是42" purely through a key
# made of question scaffolding, and the row then answered a question about
# fruit with a fact about numbers (measured 2026-09-11, the abstain-fruit case
# in tests/fixtures/memory_eval.json).
#
# So a full-containment match only counts as EVIDENCE when the contained side
# still carries something after the scaffolding is stripped. The score weight
# is unaffected, and the alias bridge ("我爱吃"→"喜欢") rides the n-gram
# overlap channel rather than this one, so it is untouched.
_FRAME_WORDS = (
    "喜欢", "讨厌", "偏好", "爱吃", "爱看", "什么", "啥", "哪些", "哪个",
    "怎么", "如何", "多少", "几点", "几岁", "来着", "想要", "有没有",
    "是不是", "什么样", "做什么", "干什么",
)
_FRAME_CHARS = set(
    "我你他她它咱的了个是有在会能要想说做干最很超特别挺太呢吗吧啊呀嘛哦么什"
    "为几多哪这那不没来着过从和与就都也还而且往给对"
)


def _has_topic(text: str) -> bool:
    """True when `text` still says something once scaffolding is removed."""
    remainder = text
    for word in _FRAME_WORDS:
        remainder = remainder.replace(word, "")
    return any(char not in _FRAME_CHARS for char in remainder)


def _shared_run(query_norm: str, content_norm: str) -> str:
    """Longest common substring of the two normalized texts ("" when none).

    Used instead of a bare overlap ratio because the ratio's meaning depends on
    whether document frequencies were supplied (the store weights by IDF, the
    eval harness did not), so a single threshold could not hold across both.
    "What text do these two actually share" is regime-independent.
    """
    if not query_norm or not content_norm:
        return ""
    best = 0
    best_end = 0
    previous = [0] * (len(content_norm) + 1)
    for i in range(1, len(query_norm) + 1):
        current = [0] * (len(content_norm) + 1)
        qi = query_norm[i - 1]
        for j in range(1, len(content_norm) + 1):
            if qi == content_norm[j - 1]:
                length = previous[j - 1] + 1
                current[j] = length
                if length > best:
                    best = length
                    best_end = i
        previous = current
    return query_norm[best_end - best:best_end]


def shared_text_has_topic(query_norm: str, content_norm: str) -> bool:
    """True when the two texts share a stretch that names something.

    Sharing "最喜欢" or "什么" only means both are questions of the same shape;
    sharing "职业", "宠物" or "代码" means they are about the same thing. This is
    what separates evidence from coincidence, and it is what lets the character
    abstain instead of answering a question about fruit with a fact about
    numbers (tests/fixtures/memory_eval.json::abstain-fruit).
    """
    return _has_topic(_shared_run(query_norm, content_norm))


def matched_span(query_norm: str, text_norm: str) -> Optional[str]:
    """The contained side of a full-containment match, else None."""
    if not query_norm or not text_norm:
        return None
    if text_norm in query_norm:
        return text_norm
    if query_norm in text_norm:
        return query_norm
    return None


def clean_retrieval_keys(value: Any, *, cap: int) -> list[str]:
    """Normalize a tags/paraphrases list coming from an LLM, dropping scaffolding.

    One place owns the rule so the extractor, the backfill and any future
    producer agree: short, non-empty, de-duplicated, and — the part that
    matters — the key must still name a topic after scaffolding is stripped.
    """
    if not isinstance(value, (list, tuple)):
        return []
    cleaned: list[str] = []
    for entry in value:
        text = str(entry).strip().strip("，,、")
        if not text or len(text) > 24 or text in cleaned:
            continue
        if not _has_topic(normalize(text)):
            continue
        cleaned.append(text)
    return cleaned[:cap]


# ── near-duplicate suppression (one slot, one piece of information) ───────
# The prompt only gets a handful of memory slots per turn, and the corpus
# accumulates sibling rows over weeks: the same fact re-extracted under a
# different predicate and reworded. Measured 2026-09-10 on 87 paraphrased
# queries, 5 slots each: 9 targets were pushed off rank 1 — every one of them
# by a near-identical sibling — and the "same fact said three ways" pattern
# ("每隔几天回来确认记忆还在" x3) burned two slots per turn.
#
# Thresholds are measured, not guessed (same run, active corpus, 398 random
# pairs vs 6 known sibling pairs):
#     siblings   cosine 0.814-0.872
#     unrelated  cosine p99 0.659, max 0.816 | Dice p99 0.299, max 0.727
# `cosine >= 0.85 or Dice >= 0.75` catches 5/6 siblings with ZERO false
# positives in that sample. Suppression only ever hides a row in favour of a
# higher-ranked one with the same information, so precision is what matters.
NEAR_DUP_COSINE = 0.85
NEAR_DUP_DICE = 0.75


def _topic_evidence_required() -> bool:
    """Scaffolding-only shared text is NOT evidence (default ON).

    Measured 2026-09-11 on 266 REAL user messages replayed through the
    production ranking (docs/memory-personality-audit-2026-09-10.md §13):

        off: 254 rows returned, 42 of them scaffolding-only
        on : 215 rows returned,  0 scaffolding-only
             rows lost that were NOT scaffolding-only: 0

    Reading those scaffolding pairs by hand, ~80% are wrong matches — a bare
    "你喜欢吗" pulled in five different preferences (four of them unrelated), and
    "我喜欢吃什么？" pulled in a memory about a sunset-sky series. The root cause is
    the alias table: "爱吃"→"喜欢" rewrites the query and DESTROYS the topic token,
    leaving only the 喜欢 frame, which then matches every preference. So the
    bridge that buys preference recall IS the leak; the two cannot be separated
    without a semantic signal. Given ~80% of what the bridge returns is wrong,
    the honest default is to drop it: an empty memory slot makes the character
    say less, a wrong one makes it assert something false.

    Cost, measured on the same corpus: N=96 information recall 98% → 97% (the
    two cases are query==key tautologies from the key backfill), rank_info@1
    unchanged at 81%, MRR 0.875 → 0.872, and the named abstention case
    abstain-fruit is fixed (known gaps 1/3 → 2/3).

    MEMORY_TOPIC_EVIDENCE=0 restores the tag-only behaviour for A/B.
    """
    return os.environ.get("MEMORY_TOPIC_EVIDENCE", "1") not in {"0", "false", "no"}


def _evidence_min_overlap() -> float:
    """IDF-weighted overlap a shared n-gram must reach to count as evidence.

    Default 0.10, measured 2026-09-10 on 87 paraphrase queries (information
    recall must stay 100%) plus 6 unrelated probe queries (nothing may leak):

        floor   recall_info@5   rank_info@1   leak/query
        0.00    100%            93%           0.33      <- historical
        0.05    100%            93%           0.17
        0.10    100%            94%           0.00      <- chosen
        0.25    100%            94%           0.00

    It is deliberately NOT higher. A 0.30 floor closes the two documented
    abstention gaps but also rejects preference-frame recall (a query that
    shares only the 喜欢 frame with the preference it is asking about), and
    those two behaviours are lexically identical — see the comment at the call
    site and docs/memory-personality-audit-2026-09-10.md §13.

    Override with MEMORY_EVIDENCE_MIN_OVERLAP for A/B.
    """
    try:
        return max(0.0, float(os.environ.get("MEMORY_EVIDENCE_MIN_OVERLAP", "0.10")))
    except (TypeError, ValueError):
        return 0.10


def _dice(grams_a: set[str], grams_b: set[str]) -> float:
    if not grams_a or not grams_b:
        return 0.0
    return 2 * len(grams_a & grams_b) / (len(grams_a) + len(grams_b))


def _cosine(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def suppress_near_duplicates(
    ranked: list[dict[str, Any]],
    vector_of=None,
    *,
    cosine_threshold: float = NEAR_DUP_COSINE,
    dice_threshold: float = NEAR_DUP_DICE,
) -> list[dict[str, Any]]:
    """Drop rows that repeat information a higher-ranked row already carries.

    Order-preserving (input is the fused ranking, best first) and side-effect
    free. Two rows count as the same information when their stored vectors are
    at least `cosine_threshold` apart in cosine, OR their normalized contents
    overlap at least `dice_threshold` in Dice — the wording test catches pairs
    the vector misses and vice versa. A row with no vector still gets the
    wording test.
    """
    kept_rows: list[dict[str, Any]] = []
    kept_grams: list[set[str]] = []
    kept_vecs: list[list[float] | None] = []
    for row in ranked:
        grams = _ngrams(normalize(str(row.get("content") or row.get("fact") or "")))
        vector = None
        if vector_of is not None:
            try:
                vector = vector_of(row)
            except Exception:
                vector = None
        duplicate = False
        for index, keeper_grams in enumerate(kept_grams):
            keeper_vec = kept_vecs[index]
            if vector is not None and keeper_vec is not None:
                if _cosine(vector, keeper_vec) >= cosine_threshold:
                    duplicate = True
                    break
            if _dice(grams, keeper_grams) >= dice_threshold:
                duplicate = True
                break
        if duplicate:
            continue
        kept_rows.append(row)
        kept_grams.append(grams)
        kept_vecs.append(vector)
    return kept_rows


def score_memory(
    query: str, item: dict[str, Any], now: float | None = None,
    df: dict[str, int] | None = None,
) -> tuple[float, list[str]]:
    q = normalize(query)
    content = normalize(item.get("content") or item.get("fact") or "")
    if not q or not content:
        return 0.0, []

    reasons: list[str] = []
    qgrams, cgrams = _ngrams(q), _ngrams(content)
    overlap = _weighted_overlap(qgrams, cgrams, df)
    sequence = SequenceMatcher(None, q, content).ratio()
    if q in content or content in q:
        lexical = 1.0
        reasons.append("direct_match")
    else:
        lexical = max(overlap, sequence * 0.65)
        # Evidence has to mean "about the same thing", for two regime reasons
        # and one quality reason:
        #  - the overlap ratio is normalized against document frequencies when
        #    the store supplies them and not when it doesn't, so no single
        #    ratio threshold holds across both;
        #  - a shared scaffolding stretch ("什么", the 喜欢 frame) is not
        #    evidence, and bigrams straddle frame boundaries so filtering grams
        #    alone leaks ("最喜").
        # Evidence rule for the lexical channel. Round 3 (2026-09-10) raised the
        # bar from "any shared bigram" to an IDF-weighted floor so a ubiquitous
        # gram ("什么") could not unlock the gate on its own — that stands
        # (MEMORY_EVIDENCE_MIN_OVERLAP, default 0.10).
        #
        # 2026-09-11: a stricter variant (shared TEXT must name a topic, floor
        # 0.30) was implemented, measured and REVERTED. It fixed both documented
        # abstention gaps, but it also broke preference-frame recall, and the
        # two are lexically identical — measured on the real pairs:
        #     recall : "我喜欢吃什么"        vs "用户最喜欢草莓蛋糕"  share only 喜欢
        #     abstain: "我最喜欢吃的水果是什么" vs "用户最喜欢的数字是42" share only 喜欢
        # No lexical rule separates them; the difference is world knowledge
        # (food vs numbers), and the vector channel cannot supply it either:
        # legitimate scaffolding matches span raw cosine 0.215-0.686, which
        # overlaps the two abstention cases (0.447 / 0.485) — see
        # docs/memory-personality-audit-2026-09-10.md §13.
        #
        # So the unseparable class is TAGGED, not gated: a row whose only shared
        # text with the query is question scaffolding keeps its evidence (recall
        # must not regress) and additionally reports "scaffolding_match", which
        # makes the rate observable in production and lets a consumer treat it
        # as the weak signal it is.
        #
        # MEMORY_TOPIC_EVIDENCE=1 flips that to gating (scaffolding-only shared
        # text is not evidence). A/B it; the default follows the measurements in
        # §13, not intuition.
        if overlap >= _evidence_min_overlap():
            scaffolding_only = not shared_text_has_topic(q, content)
            if scaffolding_only and _topic_evidence_required():
                pass
            else:
                reasons.append("semantic_overlap")
                if scaffolding_only:
                    reasons.append("scaffolding_match")

    # Key-expansion channel (LongMemEval's "fact-augmented key expansion"):
    # tags and paraphrases let a differently-worded query hit a memory that
    # shares no surface text with it.
    auxiliary = [normalize(str(tag)) for tag in (item.get("tags") or [])]
    auxiliary += [normalize(str(p)) for p in (item.get("paraphrases") or [])]
    tag_score = 0.0
    topical_key_match = False
    for text in auxiliary:
        if not text:
            continue
        span = matched_span(q, text)
        if span is not None:
            # Full containment. Weight-wise it counts; as EVIDENCE it only
            # counts when the matched span names something (see _has_topic).
            tag_score = 1.0
            if _has_topic(span):
                topical_key_match = True
        else:
            tag_score = max(tag_score, _text_overlap(q, text, qgrams))
    if topical_key_match and "direct_match" not in reasons:
        reasons.append("tag_match")

    importance = max(0.0, min(1.0, float(item.get("importance", 0.5) or 0.5)))
    confidence = max(0.0, min(1.0, float(item.get("confidence", 0.6) or 0.6)))
    access_count = max(0, int(item.get("access_count", 0) or 0))
    familiarity = min(1.0, math.log1p(access_count) / math.log(11))
    created = float(item.get("updated_ts", item.get("created_ts", 0.0)) or 0.0)
    age_days = max(0.0, ((now or time.time()) - created) / 86400) if created else 30.0
    recency = math.exp(-age_days / 180.0)

    # The vector channel is enabled uniformly per search call (the store sets
    # "vector_enabled" on every candidate when the query itself embedded
    # successfully), so all rows in one ranking share the same weight set.
    vector_enabled = bool(item.get("vector_enabled"))
    if vector_enabled:
        vector = max(0.0, min(1.0, float(item.get("vector_score") or 0.0)))
        weights = (
            0.46 * lexical
            + 0.20 * vector
            + 0.10 * tag_score
            + 0.10 * importance
            + 0.08 * confidence
            + 0.04 * recency
            + 0.02 * familiarity
        )
        # Vector evidence: renormalized >= 0.25 == raw cosine >= ~0.59, i.e.
        # inside the measured related-pair band (see _renormalized_cosine).
        if vector >= 0.25 and "direct_match" not in reasons:
            reasons.append("vector_match")
    else:
        weights = (
            0.56 * lexical
            + 0.10 * tag_score
            + 0.13 * importance
            + 0.11 * confidence
            + 0.06 * recency
            + 0.04 * familiarity
        )
    score = weights
    if importance >= 0.75:
        reasons.append("important")
    if recency >= 0.8:
        reasons.append("recent")
    if familiarity >= 0.4:
        reasons.append("frequently_used")
    return score, reasons
