"""Normalize extracted candidates before durable storage."""

from __future__ import annotations

from typing import Any
import re


VALID_TYPES = {
    "fact", "preference", "recent_state", "episode",
    "relationship", "open_loop", "insight", "relationship_style",
}

# ── "pinned" has to mean pinned ──────────────────────────────────────────
# The retrieval gate exempts pinned-level rows from its evidence requirement so
# user-pinned memories always surface (store.search_memories). The pin toggle
# in the memory panel writes importance = PINNED_IMPORTANCE, so that value is
# the only thing allowed to claim the exemption, and LLM-produced importance is
# capped below it.
#
# Measured 2026-09-10: the bar used to be 0.9, which the extraction model can
# reach on its own. Exactly one live row sat at 0.9 (an irrelevant roleplay
# preference, LLM-assigned), no row was ever at 1.0 (nobody had used the pin
# toggle), and that single row bypassed the gate in 21 of 87 measured queries —
# so the exemption had no upside and a measurable downside.
PINNED_IMPORTANCE = 1.0
MAX_LLM_IMPORTANCE = 0.95

# Question-shaped content is never a durable fact: "用户喜欢吃什么" once sat
# in the preferences table at importance 0.8 and surfaced in the prompt's
# learned-likes line every turn (2026-09-08 audit). Drop it — 宁缺毋滥.
_QUESTION_SHAPE = re.compile(
    r"是否|什么时候|啥时候|何时|为什么|为啥|多少|怎么|难道"
    r"|吗[？?。！!～~]*$|呢[？?。！!～~]*$|什么[？?。！!～~]*$"
)

# A preference is a stable like/dislike; today/yesterday wording marks a
# one-shot event, which belongs in the episode bucket instead.
_SINGLE_EVENT_MARKERS = (
    "今天", "昨天", "前天", "今晚", "昨晚", "今早", "刚才", "刚刚",
)

# Same trigger words the fact→preference retype below uses: a question-shaped
# fact would otherwise be silently retyped into a fake preference.
_PREFERENCE_WORDS = ("喜欢", "讨厌", "不喜欢", "偏好")

# Trait-level types are the WEEKLY reflection's job (`reflection.py`): it reads a week
# of memories before concluding anything about the relationship, and it writes through
# `store.upsert_memory` directly, so it does not pass through here. The per-turn
# extractor sees one conversation, so its trait verdicts are a single data point
# wearing the clothes of a character judgement.
#
# Measured 2026-09-13 (multi-turn probe): one scripted conversation that asked the same
# preference question twice produced two durable verdicts —
#   relationship conf 0.7 "用户爱向鲸鱼娘盘问私人偏好…被挡回去后仍会绕回来问"
#   relationship conf 0.6 "…常靠反复确认细节（如最喜欢的颜色）来延长聊天"
# The extractor prompt already said "不要从单次对话猜测性格" and then allowed
# `relationship` — an instruction nothing enforced. This is the enforcement: the
# observation is kept, it just stops claiming to be a verdict about who he is.
# (Owner gave the go-ahead; the two guard tests pinning the old contract were updated
# in the same commit, with this reasoning recorded there.)
_TRAIT_TYPES = {"relationship", "relationship_style"}
_TRAIT_RETYPE = "episode"


def normalize_candidate(raw: dict[str, Any]) -> dict | None:
    content = str(raw.get("fact") or raw.get("content") or "").strip()
    confidence = float(raw.get("confidence", 0.7) or 0.7)
    if len(content) < 5 or confidence < 0.55:
        return None
    memory_type = str(raw.get("type", "fact"))
    if memory_type not in VALID_TYPES:
        memory_type = "fact"
    if memory_type in _TRAIT_TYPES:
        # Non-destructive: the observation is kept, it just stops claiming to be a
        # verdict about who the user is (see _TRAIT_TYPES above).
        memory_type = _TRAIT_RETYPE
    if _QUESTION_SHAPE.search(content) and (
        memory_type == "preference"
        or (memory_type == "fact" and any(
            word in content for word in _PREFERENCE_WORDS
        ))
    ):
        return None
    if memory_type == "preference" and any(
        marker in content for marker in _SINGLE_EVENT_MARKERS
    ):
        memory_type = "episode"
    if memory_type == "fact":
        if any(word in content for word in ("喜欢", "讨厌", "不喜欢", "偏好")):
            memory_type = "preference"
        elif any(word in content for word in ("最近", "正在", "目前")):
            memory_type = "recent_state"
        elif any(word in content for word in ("提醒", "下次", "别忘")):
            memory_type = "open_loop"
    predicate = str(raw.get("predicate", memory_type))
    subject = str(raw.get("subject", "user"))
    stable_key = str(raw.get("stable_key", "")).strip()
    if not stable_key:
        preference_match = re.search(
            r"(?:喜欢|不喜欢|讨厌|偏好)([^，。！？,.!?]{1,30})", content
        )
        if memory_type == "preference" and preference_match:
            topic = re.sub(r"\s+", "", preference_match.group(1))
            stable_key = f"preference:{subject}:{topic}"
        elif predicate != memory_type or raw.get("subject"):
            stable_key = f"{memory_type}:{subject}:{predicate}"
        else:
            signature = re.sub(r"[\W_]+", "", content.lower())[:48]
            stable_key = f"{memory_type}:{subject}:{signature}"
    # Semantic time + retrieval keys. The extractor is instructed to rewrite
    # relative time into absolute dates inside `content`; `observed` is when
    # the fact was seen. Unparseable values are dropped by the store.
    observed = str(raw.get("observed") or raw.get("time") or "").strip() or None
    # Retrieval keys come from the model; scaffolding-only keys are dropped
    # here too, so a memory never becomes the answer to every question of that
    # shape (retrieval.clean_retrieval_keys owns the rule).
    from app.memory.retrieval import clean_retrieval_keys

    tags = clean_retrieval_keys(raw.get("tags"), cap=8)
    paraphrases = clean_retrieval_keys(raw.get("paraphrases"), cap=6)
    return {
        "memory_type": memory_type,
        "subject": subject,
        "predicate": predicate,
        "content": content,
        # Capped below PINNED_IMPORTANCE on purpose: extraction may not claim
        # the pinned-level retrieval exemption by rating itself 1.0.
        "importance": min(
            MAX_LLM_IMPORTANCE, float(raw.get("importance", 0.65) or 0.65)
        ),
        "confidence": confidence,
        "stable_key": stable_key,
        "observed_at": observed,
        "tags": tags,
        "paraphrases": paraphrases,
    }


def store_candidates(store, candidates: list[dict], character_id: str = "") -> list[int]:
    stored = []
    for raw in candidates:
        item = normalize_candidate(raw)
        if item is None:
            continue
        stored.append(store.upsert_memory(character_id=character_id, **item))
    return stored
