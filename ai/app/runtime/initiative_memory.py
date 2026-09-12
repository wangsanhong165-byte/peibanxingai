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
# A user message this short carries no thread to continue ("行", "hi"), which is the
# one case where raising a memory note while he is present is still the right move.
# Measured 2026-09-12: with such a reference, "行" scores 0.480 against an unrelated
# note, i.e. the embedder cannot judge relevance from it at all.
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
        self, character_id: str, recent_texts: list[str] | None = None
    ) -> dict | None:
        """Pick a note to raise, or None.

        NOTE (2026-09-12, measured): this is only called when there is **no live
        thread worth continuing** — i.e. she is breaking a silence, or what he just
        said carried no content ("行"). While he is mid-conversation the caller does
        NOT ask for a note at all, because an A/B on 4 contentful exchanges measured
        continuing-the-thread at **0.480** semantic linkage (normal replies: 0.487)
        versus **0.419** when a relevance-filtered note was raised and **0.430** for
        the old unfiltered note. Raising a note mid-conversation is the defect the
        user reported; the fix is to not raise one.

        An earlier version of this method took `thread_texts` and kept only notes
        above a cosine floor. It was removed on the same evidence: the note that
        helped most (reply linkage 0.692) and the note that hurt most (0.334) scored
        the SAME relevance (0.562), so the embedder cannot separate them and no
        floor can be calibrated.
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
                if recent_vectors and self._recently_discussed(
                    str(memory.get("content", "")),
                    str(memory.get("observed_at", "")),
                    recent_vectors,
                ):
                    continue
                return {
                    "topic": memory.get("content", ""),
                    "reason": reason,
                    "memory_id": memory.get("id"),
                    "importance": memory.get("importance", 0.5),
                    "observed_at": memory.get("observed_at", ""),
                }
        return None
