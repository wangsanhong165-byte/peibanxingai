"""Select high-value memory topics for proactive conversation."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

# A candidate topic whose content sits this close to a recent conversation
# turn is considered "just discussed" and suppressed (Qwen3-0.6B calibrated:
# unrelated bulk p95 ≈ 0.572, just-discussed pairs land 0.6+).
RECENT_DISCUSSION_COSINE = 0.60
# Floor for "this note is actually about what he just said". Used only when the
# selector is told the live thread (see `select`). Chosen between the measured
# medians: a normal reply scores 0.487 against his message, the old note-driven
# initiative 0.347, and the shipped bridging fix 0.422 — a note has to be at least
# as related to the thread as an ordinary reply is, or it is not worth interrupting
# with. Env-overridable so the floor can be tuned without a code change.
THREAD_RELEVANCE = float(os.environ.get("INITIATIVE_THREAD_RELEVANCE") or 0.45)
# Messages this short carry no topical signal, and the embedder gives them spurious
# similarity to anything (measured 2026-09-12: "行" scored 0.480 against "用户喜欢憋尿",
# i.e. above the floor). Below this length the thread is treated as unusable, which
# means "do not raise a note" rather than "raise one because a number came out high".
MIN_THREAD_CHARS = int(os.environ.get("INITIATIVE_MIN_THREAD_CHARS") or 6)
# Topics last observed longer ago than this window are allowed back even when
# semantically similar to recent turns — old threads may be revisited.
RECENT_DISCUSSION_WINDOW_DAYS = 14


class InitiativeMemorySelector:
    def __init__(self, store: Any, cooldown_seconds: float = 21600):
        self.store = store
        self.cooldown_seconds = cooldown_seconds
        self._embed_cache: dict[str, list[float]] = {}

    def _embed(self, text: str) -> list[float] | None:
        """Embed once per distinct text (the same note is scored for two purposes)."""
        if not text:
            return None
        cached = self._embed_cache.get(text)
        if cached is not None:
            return cached
        try:
            from app.memory.embedder import get_embedder

            embedder = get_embedder()
            if embedder is None:
                return None
            vector = embedder.embed_document(text)
        except Exception:
            return None
        if vector:
            if len(self._embed_cache) > 512:
                self._embed_cache.clear()
            self._embed_cache[text] = vector
            return vector
        return None

    @staticmethod
    def _cosine(left: list[float], right: list[float]) -> float:
        dot = sum(a * b for a, b in zip(left, right))
        na = sum(a * a for a in left) ** 0.5
        nb = sum(b * b for b in right) ** 0.5
        return dot / (na * nb) if na and nb else 0.0

    def _is_expired(self, memory: dict) -> bool:
        """Belt-and-braces validity check on top of active_only filtering."""
        raw = str(memory.get("expires_at") or "").strip()
        if not raw:
            return False
        try:
            expiry = datetime.fromisoformat(raw)
        except (ValueError, TypeError):
            return False
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return expiry <= datetime.now(timezone.utc)

    def _recently_discussed(
        self,
        topic: str,
        observed_at: str,
        recent_vectors: list[tuple[list[float], Any]],
    ) -> bool:
        """True when the topic is semantically near a recent turn.

        Only applies to topics observed inside the freshness window — older
        threads are allowed back. Embedding failures degrade to no suppression.
        """
        observed = str(observed_at or "").strip()
        if not observed:
            return False
        try:
            seen = datetime.fromisoformat(observed)
        except (ValueError, TypeError):
            return False
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - seen > timedelta(
            days=RECENT_DISCUSSION_WINDOW_DAYS
        ):
            return False
        try:
            from app.memory.embedder import get_embedder

            embedder = get_embedder()
            if embedder is None:
                return False
            topic_vec = embedder.embed_document(topic)
            if not topic_vec:
                return False
        except Exception:
            return False
        for vec, _ in recent_vectors:
            dot = sum(a * b for a, b in zip(topic_vec, vec))
            if dot >= RECENT_DISCUSSION_COSINE:
                return True
        return False

    def select(
        self, character_id: str, recent_texts: list[str] | None = None,
        thread_texts: list[str] | None = None,
    ) -> dict | None:
        """Pick a note to raise, or None.

        `thread_texts` = what the user just said. When it is provided, she is
        INTERRUPTING a live conversation, so a note is only worth raising if it is
        actually about that thread (cosine >= THREAD_RELEVANCE, best one wins across
        ALL tiers); if nothing clears the floor this returns None and the caller
        falls back to simply continuing the conversation.

        Measured 2026-09-12 (204 real initiative turns): the note she was handed was
        lexically detached from the user's last message 100% of the time, and her
        replies shared content with it only 8% of the time (normal replies: 36%).
        The old behaviour returned the first surviving note regardless, which is why
        she opened with month-old threads ("近期状态" observed 08-13) or already
        fulfilled ones ("等甜点到位再算", fulfilled 10 minutes earlier).

        `thread_texts=None` keeps the old behaviour byte for byte: breaking a silence
        with a memory thread is correct ("you still owe me that dessert").
        """
        now = time.time()
        priority = (
            ("open_loop", "unfinished_topic"),
            ("recent_state", "recent_user_state"),
            ("episode", "shared_experience"),
            ("preference", "known_preference"),
        )
        # Semantic freshness needs vectors of the recent turns; built once per
        # call, reused across all candidate topics.
        recent_vectors: list[tuple[list[float], Any]] = []
        if recent_texts:
            for text in recent_texts[:8]:
                vec = self._embed(text)
                if vec:
                    recent_vectors.append((vec, text))
        usable_thread = [t for t in (thread_texts or []) if len(str(t).strip()) >= MIN_THREAD_CHARS]
        thread_vectors = [vec for vec in (self._embed(t) for t in usable_thread[:3]) if vec]
        # "no thread given" (idle) and "thread given but unscorable" are DIFFERENT
        # situations with opposite correct answers: the first keeps the old
        # note-driven behaviour, the second must refuse rather than raise a note it
        # cannot judge. Conflating them let an unscorable note through (caught by
        # tests/test_initiative_selection.py).
        thread_mode = bool(thread_texts)
        best: tuple[float, dict] | None = None

        for memory_type, reason in priority:
            memories = self.store.list_memories(
                character_id=character_id, memory_type=memory_type,
                active_only=True, limit=10,
            )
            for memory in memories:
                if self._is_expired(memory):
                    continue
                # 廉价过滤先行（冷却/置信度），语义抑制（每候选一次嵌入）
                # 只对幸存者执行——把每轮检查的嵌入次数压到最少。
                if now - self.store.initiative_last_used(
                    character_id, memory.get("id")
                ) < self.cooldown_seconds:
                    continue
                if float(memory.get("confidence", 0)) < 0.65:
                    continue
                topic_text = str(memory.get("content", ""))
                if recent_vectors and self._recently_discussed(
                    topic_text, str(memory.get("observed_at", "")), recent_vectors
                ):
                    continue
                candidate = {
                    "topic": topic_text,
                    "reason": reason,
                    "memory_id": memory.get("id"),
                    "importance": memory.get("importance", 0.5),
                    "observed_at": memory.get("observed_at", ""),
                }
                if not thread_mode:
                    return candidate
                topic_vec = self._embed(topic_text)
                if topic_vec is None or not thread_vectors:
                    # Cannot judge relevance: raising an unjudged note while he is
                    # mid-conversation is exactly the defect being fixed.
                    continue
                relevance = max(self._cosine(topic_vec, vec) for vec in thread_vectors)
                if relevance < THREAD_RELEVANCE:
                    continue
                candidate["relevance"] = round(relevance, 3)
                if best is None or relevance > best[0]:
                    best = (relevance, candidate)
        return best[1] if best else None
