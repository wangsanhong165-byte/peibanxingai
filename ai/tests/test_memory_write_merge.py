"""Write-time near-duplicate merge: the corpus must stop accumulating siblings.

Retrieval-time collapse (retrieval.suppress_near_duplicates) already hides
duplicate siblings from the prompt, but it does not stop them being STORED —
measured 2026-09-11 on the live DB: 101 active rows carrying 7 near-duplicate
pairs (three "右脸异常感觉 / 未确认就医" rows, three "每隔几天回来确认还在"
rows, two "打听爱吃什么" rows). This layer folds such a row into the existing one
at write time, under the same rule the reader uses.
"""

import json

import pytest

from app.memory import embedder as embedder_module
from app.memory.embedder import LocalEmbedder
from app.memory.store import MemoryStore


class _TopicEmbedder(LocalEmbedder):
    """3-D embedder whose similarity is controlled by topic markers.

    Same marker -> cosine 1.0 (merge), different marker -> cosine 0.0
    (no merge), so the tests decide the case rather than the real model.
    """

    TOPICS = ("右脸", "猫", "甜点", "习惯")

    def __init__(self):
        super().__init__(base_dir=None)
        self.calls = 0

    def available(self) -> bool:  # noqa: D102
        return True

    def expected_dim(self) -> int:  # noqa: D102
        return 3

    def embed_query(self, text: str):  # noqa: D102
        return self.embed_document(text)

    def embed_document(self, text: str):  # noqa: D102
        self.calls += 1
        vector = [0.0, 0.0, 0.0]
        for index, topic in enumerate(self.TOPICS):
            if topic in str(text):
                vector[index] = 1.0
                return vector
        return vector


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(embedder_module, "_instance", _TopicEmbedder())
    monkeypatch.delenv("MEMORY_WRITE_MERGE", raising=False)
    return MemoryStore(base_dir=tmp_path)


def _active(store, character_id="monika"):
    return store.list_memories(character_id=character_id, active_only=True, limit=50)


# ── the merge itself ──────────────────────────────────────────────────────

def test_near_duplicate_is_folded_into_the_existing_row(store):
    first = store.upsert_memory(
        memory_type="recent_state", subject="user", predicate="face",
        content="用户右脸出现过异常感觉，被提醒可能需要就医后一直没有正面回应",
        character_id="monika", importance=0.6, stable_key="recent_state:user:face_a",
    )
    second = store.upsert_memory(
        memory_type="recent_state", subject="user", predicate="face",
        content="用户右脸有异常感觉，此事未得到正面说明，也未确认是否就医",
        character_id="monika", importance=0.8, stable_key="recent_state:user:face_b",
    )

    assert second == first, "the new write must land on the existing row"
    rows = _active(store)
    assert len(rows) == 1, f"no sibling should have been inserted: {[r['content'] for r in rows]}"


def test_merge_never_loses_information(store, caplog):
    store.upsert_memory(
        memory_type="recent_state", subject="user", predicate="face",
        content="用户右脸有异常感觉，此事未得到正面说明，也未确认是否就医",
        character_id="monika", importance=0.5, stable_key="recent_state:user:face_a",
        tags=["就医"], observed_at="2026-09-01T00:00:00+00:00",
    )
    with caplog.at_level("INFO"):
        store.upsert_memory(
            memory_type="recent_state", subject="user", predicate="face",
            content="用户右脸出现过异常感觉，被提醒可能需要就医后一直没有正面回应，至今未确认",
            character_id="monika", importance=0.9, stable_key="recent_state:user:face_b",
            tags=["右脸", "异常感觉"], paraphrases=["脸怎么了"],
            observed_at="2026-09-10T00:00:00+00:00",
        )

    row = _active(store)[0]
    # Longer text wins; the shorter variant stays recoverable from the log.
    assert "一直没有正面回应" in row["content"]
    # list_memories already decodes the JSON columns into lists.
    assert row["tags"] == ["就医", "右脸", "异常感觉"], "keys are unioned"
    assert row["paraphrases"] == ["脸怎么了"]
    assert row["importance"] == 0.9, "importance takes the max"
    assert row["observed_at"].startswith("2026-09-10"), "the later observation wins"
    assert any("Write-time merge" in r.getMessage() for r in caplog.records), (
        "the dropped variant must be logged, not silently discarded"
    )


def test_unrelated_memories_are_still_inserted(store):
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="pet",
        content="用户养了一只橘猫", character_id="monika",
        stable_key="fact:user:pet",
    )
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="likes",
        content="用户喜欢的甜点是提拉米苏", character_id="monika",
        stable_key="fact:user:dessert",
    )

    assert len(_active(store)) == 2


def test_wording_alone_does_not_merge_without_the_vector(store):
    """Deliberate asymmetry: write-time merge requires the vector signal.

    At write time a false positive DESTROYS a row (rather than just hiding a
    duplicate slot, which is all the retrieval-time collapse can do), so wording
    similarity alone — which is what makes template-like rows differ by one
    character — is not enough here.
    """
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="sleep",
        content="用户每隔几天就会回来找Monika，确认她还在、记忆没有丢失",
        character_id="monika", stable_key="fact:user:sleep",
    )
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="sleep",
        content="用户每隔几天就会来找Monika一次，确认她还在、记忆没有丢失",
        character_id="monika", stable_key="fact:user:sleep_b",
    )

    # The stub gives both texts a zero vector (no topic marker), so cosine is 0.
    assert len(_active(store)) == 2


def test_numeric_disagreement_vetoes_the_merge(store):
    """Numbers are the payload: same shape, different value = an update.

    Both texts carry the stub's shared marker, so their vectors are identical
    (cosine 1.0) and the numeric veto is the only thing blocking the fold.
    """
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="sleep",
        content="用户今年30岁，习惯凌晨两点才睡", character_id="monika",
        stable_key="fact:user:age",
    )
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="sleep",
        content="用户今年31岁，习惯凌晨两点才睡", character_id="monika",
        stable_key="fact:user:age_b",
    )

    assert len(_active(store)) == 2, "30 vs 31 must not fold into one memory"


# ── type rules ────────────────────────────────────────────────────────────

def test_durable_types_may_merge_across_types(store):
    """Live example: the same content stored once as relationship, once as fact.

    Uses identical wording on purpose — the live pair differed only in a trailing
    clause, and the point here is the TYPE rule, not the similarity detector
    (which the other tests cover through the vector and the wording paths).
    """
    store.upsert_memory(
        memory_type="relationship", subject="user", predicate="bond",
        content="用户隔三差五就会来打听鲸鱼娘爱吃什么甜点",
        character_id="monika", stable_key="relationship:user:bond",
    )
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="interest",
        content="用户隔三差五就会来打听鲸鱼娘爱吃什么甜点",
        character_id="monika", stable_key="fact:user:interest",
    )

    rows = _active(store)
    assert len(rows) == 1
    assert rows[0]["memory_type"] == "relationship", "the existing row survives as-is"


def test_ephemeral_types_never_merge_across_types(store):
    """A durable row must not absorb a recent_state (or vice versa): the
    validity window belongs to one observation."""
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="face",
        content="用户右脸出现过异常感觉，尚未确认是否就医",
        character_id="monika", stable_key="fact:user:face",
    )
    store.upsert_memory(
        memory_type="recent_state", subject="user", predicate="face",
        content="用户右脸出现异常感觉，仍未确认是否就医",
        character_id="monika", stable_key="recent_state:user:face",
    )

    assert len(_active(store)) == 2


def test_character_scoped(store):
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="pet",
        content="用户养了一只橘猫", character_id="monika", stable_key="fact:user:pet",
    )
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="pet",
        content="用户养了一只橘猫", character_id="alice", stable_key="fact:user:pet",
    )

    assert len(_active(store, "monika")) == 1
    assert len(_active(store, "alice")) == 1


# ── safety ────────────────────────────────────────────────────────────────

def test_switch_off_restores_plain_insert(store, monkeypatch):
    monkeypatch.setenv("MEMORY_WRITE_MERGE", "0")
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="pet",
        content="用户养了一只橘猫", character_id="monika", stable_key="fact:user:a",
    )
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="pet",
        content="用户养了一只橘猫", character_id="monika", stable_key="fact:user:b",
    )

    assert len(_active(store)) == 2


def test_failure_is_fail_open(store, monkeypatch, caplog):
    """Any error in the merge must degrade to a normal insert, never lose the write.

    The FIRST `_compute_embedding` call is the normal write path (before the
    merge is even considered), so only the second one — the re-embed inside the
    merge — is made to fail here.
    """
    calls = {"n": 0}
    original = MemoryStore._compute_embedding

    def flaky(self, *args, **kwargs):
        calls["n"] += 1
        # 1 = first write's own encode, 2 = second write's own encode,
        # 3 = the re-embed INSIDE the merge (the one under test).
        if calls["n"] > 2:
            raise RuntimeError("embedding unavailable")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(MemoryStore, "_compute_embedding", flaky)
    with caplog.at_level("ERROR"):
        store.upsert_memory(
            memory_type="fact", subject="user", predicate="pet",
            content="用户养了一只橘猫", character_id="monika",
            stable_key="fact:user:a",
        )
        row_id = store.upsert_memory(
            memory_type="fact", subject="user", predicate="pet",
            content="用户养了一只橘猫", character_id="monika",
            stable_key="fact:user:b",
        )

    assert row_id > 0, "the write must survive a failing merge"
    assert any("near-duplicate merge failed" in r.getMessage() for r in caplog.records)
    assert len(_active(store)) == 2, "fail-open means: insert normally"


def test_same_key_supersession_still_works(store):
    """The key-based paths must be untouched by the new hook."""
    first = store.upsert_memory(
        memory_type="fact", subject="user", predicate="city",
        content="用户住在北京", character_id="monika", stable_key="fact:user:city",
    )
    second = store.upsert_memory(
        memory_type="fact", subject="user", predicate="city",
        content="用户住在上海", character_id="monika", stable_key="fact:user:city",
    )

    assert second != first
    rows = _active(store)
    assert [r["content"] for r in rows] == ["用户住在上海"]
