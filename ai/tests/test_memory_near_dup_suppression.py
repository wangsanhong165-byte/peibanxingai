"""One slot, one piece of information.

The corpus accumulates sibling rows — the same fact re-extracted under a new
predicate and reworded — and they were (a) pushing the actual answer off rank 1
and (b) double-spending the handful of memory slots a turn gets.

Thresholds are measured (2026-09-10, active corpus): siblings sit at cosine
0.814-0.872 while 398 random pairs top out at 0.816 cosine / 0.727 Dice, so
`cosine >= 0.85 or Dice >= 0.75` suppresses siblings with zero measured false
positives.
"""

from app.memory.retrieval import (
    NEAR_DUP_COSINE,
    NEAR_DUP_DICE,
    _dice,
    _ngrams,
    normalize,
    suppress_near_duplicates,
)
from app.memory.store import MemoryStore


def _row(memory_id, content, vector=None):
    row = {"id": memory_id, "content": content}
    if vector is not None:
        row["vector"] = vector
    return row


def _vectors(table):
    return lambda row: table.get(row["id"])


# ── the pure function ─────────────────────────────────────────────────────

def test_reworded_sibling_is_suppressed_by_wording():
    a = "用户每隔几天就会回来找Monika，确认她还在、记忆没有丢"
    b = "用户每隔几天就会来找Monika一次，确认她还在、记忆没丢"
    rows = [_row(1, a), _row(2, b), _row(3, "用户喜欢深夜聊天")]

    kept = suppress_near_duplicates(rows)

    assert [r["id"] for r in kept] == [1, 3], "the sibling collapses into the higher-ranked row"


def test_sibling_with_different_wording_is_caught_by_the_vector():
    # Measured pair: same fact, very different surface text (Dice 0.143).
    a = "用户与Monika保持长期联系，会隔几天回来确认她还在、记忆没有丢"
    b = "用户相信这个世界存在鬼，对鬼神话题持笃定态度"
    vectors = {1: [1.0, 0.0], 2: [0.99, 0.141]}  # cosine ~0.99 after normalizing
    rows = [_row(1, a, vectors[1]), _row(2, b, vectors[2])]

    kept = suppress_near_duplicates(rows, _vectors(vectors))

    assert [r["id"] for r in kept] == [1]


def test_unrelated_rows_are_all_kept():
    rows = [
        _row(1, "用户是软件开发人员", [1.0, 0.0]),
        _row(2, "用户养了一只橘猫", [0.0, 1.0]),
        _row(3, "用户喜欢深夜聊天", [0.7, 0.7]),
    ]

    kept = suppress_near_duplicates(rows, _vectors({1: [1.0, 0.0], 2: [0.0, 1.0], 3: [0.7, 0.7]}))

    assert [r["id"] for r in kept] == [1, 2, 3]


def test_suppression_is_order_preserving_and_keeps_the_first():
    rows = [_row(1, "甲" * 20), _row(2, "甲" * 20), _row(3, "乙" * 20)]

    kept = suppress_near_duplicates(rows)

    assert [r["id"] for r in kept] == [1, 3]


def test_rows_without_vectors_still_get_the_wording_test():
    rows = [_row(1, "用户喜欢《魔法少女小圆》剧场版"), _row(2, "用户喜欢《魔法少女小圆》剧场版")]

    kept = suppress_near_duplicates(rows, _vectors({}))

    assert [r["id"] for r in kept] == [1]


def test_thresholds_are_inclusive_and_configurable():
    text = "用户喜欢《魔法少女小圆》剧场版"
    grams = _ngrams(normalize(text))
    assert _dice(grams, grams) == 1.0
    rows = [_row(1, text), _row(2, text)]

    assert len(suppress_near_duplicates(rows, dice_threshold=1.0)) == 1
    assert len(suppress_near_duplicates(rows, dice_threshold=1.01)) == 2
    assert NEAR_DUP_COSINE == 0.85 and NEAR_DUP_DICE == 0.75


def test_vector_lookup_failure_is_fail_open():
    def exploding(_row):
        raise RuntimeError("no vector")

    rows = [_row(1, "用户是软件开发人员"), _row(2, "用户养了一只橘猫")]

    kept = suppress_near_duplicates(rows, exploding)

    assert [r["id"] for r in kept] == [1, 2]


# ── integration: the ranking actually collapses siblings ──────────────────

def _seed(store, content, key, keys=()):
    return store.upsert_memory(
        memory_type="fact", subject="user", predicate="topic",
        content=content, character_id="monika", importance=0.7,
        confidence=0.85, stable_key=key, tags=list(keys),
    )


def test_search_returns_one_row_per_piece_of_information(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    # Realistic rows carry retrieval keys (the live corpus does after the
    # backfill); the evidence channel under test here is the collapse, so let
    # the key channel do the matching.
    _seed(store, "用户每隔几天就会回来找Monika，确认她还在、记忆没有丢", "fact:user:a",
          keys=["记忆确认"])
    _seed(store, "用户每隔几天就会来找Monika一次，确认她还在、记忆没丢", "fact:user:b",
          keys=["记忆确认"])
    _seed(store, "用户与Monika保持长期联系，会隔几天回来确认她还在", "fact:user:c",
          keys=["记忆确认"])

    results = store.search_memories("记忆确认", character_id="monika", limit=5)

    contents = [r["content"] for r in results]
    assert len(contents) == 1, f"siblings should collapse, got {contents}"


def test_the_freed_slot_goes_to_a_different_memory(tmp_path):
    """The point of collapsing siblings: more DISTINCT memories per turn."""
    store = MemoryStore(base_dir=tmp_path)
    _seed(store, "用户每隔几天就会回来找Monika，确认她还在、记忆没有丢", "fact:user:a",
          keys=["记忆确认"])
    _seed(store, "用户每隔几天就会来找Monika一次，确认她还在、记忆没丢", "fact:user:b",
          keys=["记忆确认"])
    _seed(store, "用户会隔几天回来确认Monika还记不记得他", "fact:user:c",
          keys=["记忆确认"])

    collapsed = store.search_memories("记忆确认", character_id="monika", limit=2)
    texts = [r["content"] for r in collapsed]

    assert len(texts) == len(set(texts))
    assert all("Monika" in t for t in texts)


def test_unrelated_memories_are_not_collapsed(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    _seed(store, "用户是软件开发人员，需要处理bug", "fact:user:a", keys=["开发工作"])
    _seed(store, "用户养了一只猫，猫很黏人", "fact:user:b", keys=["养猫"])

    # Both rows carry lexical evidence for this query ("开发工作" / "养猫") and
    # they are not near-duplicates of each other, so both must survive.
    results = store.search_memories("开发工作 养猫", character_id="monika", limit=5)

    contents = [r["content"] for r in results]
    assert len(contents) == 2, f"distinct memories must not collapse, got {contents}"
