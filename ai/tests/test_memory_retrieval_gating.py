"""P4 retrieval-noise-gate tests: an entry with zero lexical relation to the
query must not ride into the prompt on importance/confidence/recency weight
alone — unless the user actually pinned it.

"Pinned" is the memory panel's pin value (PINNED_IMPORTANCE = 1.0), not a high
LLM-assigned importance: extraction and merge cap their own importance below
it (MAX_LLM_IMPORTANCE = 0.95) so a model cannot buy the exemption for itself.
Measured 2026-09-10: with the old `>= 0.9` bar, exactly one live row (an
irrelevant roleplay preference the extractor had rated 0.9) bypassed the gate
in 21 of 87 queries, while no row was ever at the pin value.
"""

from app.memory.lifecycle import MAX_LLM_IMPORTANCE, PINNED_IMPORTANCE
from app.memory.store import MemoryStore


def _seed(store, content, *, importance=0.8, stable_key=None):
    return store.upsert_memory(
        memory_type="fact", subject="user", predicate="topic",
        content=content, character_id="monika",
        importance=importance, confidence=0.85,
        stable_key=stable_key or f"fact:user:{content[:12]}",
    )


def test_unrelated_importance_just_below_the_pin_value_is_not_retrieved(tmp_path):
    """0.95 is the highest importance a model may assign — still gated out."""
    store = MemoryStore(base_dir=tmp_path)
    _seed(store, "用户喜欢爬山，每周末都去郊外", importance=MAX_LLM_IMPORTANCE)

    results = store.search_memories("量子物理", character_id="monika")

    # No lexical overlap and not pinned: gated out even though the weight-only
    # score clears the 0.24 threshold.
    assert results == []


def test_lexically_related_memory_is_still_retrieved(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    _seed(store, "用户喜欢喝咖啡，每天早上都要来一杯", importance=0.6)

    results = store.search_memories("咖啡", character_id="monika")

    assert results
    assert "咖啡" in results[0]["content"]
    # Lexical evidence present (substring direct match or n-gram overlap).
    assert {"direct_match", "semantic_overlap"} & set(results[0]["reasons"])


def test_pinned_importance_still_passes_without_lexical_evidence(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    _seed(store, "叫我大哥，不要建议我早睡", importance=PINNED_IMPORTANCE,
          stable_key="fact:user:pinned_rule")

    results = store.search_memories("量子物理", character_id="monika")

    assert results
    assert results[0]["importance"] == PINNED_IMPORTANCE


def test_extraction_cannot_claim_the_pin_exemption(tmp_path):
    """A model rating its own output 1.0 must not become gate-exempt."""
    from app.memory.lifecycle import normalize_candidate

    item = normalize_candidate({
        "fact": "用户对某种冷门题材很感兴趣", "type": "preference",
        "importance": 1.0,
    })

    assert item is not None
    assert item["importance"] < PINNED_IMPORTANCE

    store = MemoryStore(base_dir=tmp_path)
    store.upsert_memory(
        memory_type=item["memory_type"], subject=item["subject"],
        predicate=item["predicate"], content=item["content"],
        character_id="monika", importance=item["importance"],
        stable_key=item["stable_key"],
    )
    assert store.search_memories("量子物理", character_id="monika") == []


def test_gate_keeps_character_scoping_intact(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    _seed(store, "monika 用户喜欢咖啡", importance=0.6)
    store.upsert_memory(
        memory_type="fact", subject="user", predicate="topic",
        content="alice 用户喜欢喝茶", character_id="alice",
        importance=0.6, confidence=0.85, stable_key="fact:user:tea",
    )

    monika_results = store.search_memories("咖啡", character_id="monika")
    alice_results = store.search_memories("咖啡", character_id="alice")

    assert monika_results and "咖啡" in monika_results[0]["content"]
    assert alice_results == []  # no cross-character leak via the shared query


# ── what counts as lexical evidence ───────────────────────────────────────

def test_a_shared_function_word_is_not_evidence():
    """One ubiquitous bigram used to unlock the gate on its own.

    "薛定谔方程的推导过程是什么" and a row about "晚霞为什么偏偏是红的…" share
    exactly one gram (「什么」), and that was enough to surface an unrelated
    memory (the only leak among six unrelated probe queries, 2026-09-10).
    """
    from app.memory.retrieval import score_memory

    row = {"content": "鲸鱼娘答应要讲的晚霞为什么偏偏是红的天空系列续集",
           "importance": 0.5, "confidence": 0.6, "access_count": 0}

    _score, reasons = score_memory("薛定谔方程的推导过程是什么", row)

    assert "semantic_overlap" not in reasons


def test_a_single_shared_content_gram_is_evidence():
    """The gate is the round-3 IDF floor, not a length rule.

    A 0.30 floor (plus "the shared text must name a topic") was tried on
    2026-09-11: it closed both abstention gaps but also rejected
    preference-frame recall, and the two are lexically identical — see
    docs/memory-personality-audit-2026-09-10.md §13. Scored with `df` because
    that is how the store calls it.
    """
    from app.memory.retrieval import document_frequencies, score_memory

    rows = [
        {"content": "用户负责写代码，常修bug"},
        {"content": "用户养了一只猫"},
        {"content": "用户喜欢巧克力蛋糕"},
        {"content": "用户习惯深夜活跃"},
    ]
    df = document_frequencies(rows)
    code_row = {**rows[0], "importance": 0.5, "confidence": 0.6, "access_count": 0}

    _s, reasons = score_memory("代码写完了", code_row, df=df)
    assert "semantic_overlap" in reasons

    # The single-gram alias bridge ("我爱吃"→"喜欢") rides the same channel.
    alias = {**rows[2], "importance": 0.5, "confidence": 0.6, "access_count": 0}
    _s, alias_reasons = score_memory("我爱吃巧克力", alias, df=df)
    assert {"semantic_overlap", "direct_match"} & set(alias_reasons)


# ── scaffolding-only matches: gated by default, tagged when re-enabled ────

def test_scaffolding_only_match_is_not_evidence(monkeypatch):
    """The default: a bare frame does not make a row an answer.

    "你喜欢吗" shares only the 喜欢 frame with any preference; on 266 real user
    turns that shape pulled in five preferences at once, four of them unrelated
    (docs/memory-personality-audit-2026-09-10.md §13).
    """
    monkeypatch.delenv("MEMORY_TOPIC_EVIDENCE", raising=False)
    from app.memory.retrieval import score_memory

    item = {"content": "用户最喜欢草莓蛋糕", "importance": 0.6, "confidence": 0.7}
    _s, reasons = score_memory("你喜欢吗", item)
    assert "semantic_overlap" not in reasons
    assert "scaffolding_match" not in reasons

    # A question that names the topic is evidence.
    _s, topic_reasons = score_memory("我喜欢吃草莓蛋糕吗", item)
    assert "semantic_overlap" in topic_reasons


def test_scaffolding_only_match_is_tagged_when_re_enabled(monkeypatch):
    """MEMORY_TOPIC_EVIDENCE=0 keeps the evidence and marks it instead."""
    monkeypatch.setenv("MEMORY_TOPIC_EVIDENCE", "0")
    from app.memory.retrieval import score_memory

    item = {"content": "用户最喜欢草莓蛋糕", "importance": 0.6, "confidence": 0.7}
    _s, reasons = score_memory("你喜欢吗", item)

    assert "semantic_overlap" in reasons
    assert "scaffolding_match" in reasons


# ── retrieval must never hand its order to a cross-encoder ────────────────

def test_no_cross_encoder_exists_in_the_memory_layer():
    """Guard the 2026-09-11 removal.

    The cross-encoder pass cost 10 points of rank-1 accuracy (rank_info@1
    89% → 79%, MRR 0.924 → 0.867, recall unchanged) because P(yes) is
    near-degenerate on short Chinese memories, so the module and its model
    were deleted. If someone wants it back, this test is the checkpoint: it
    should fail loudly together with a measurement showing it beats cosine.
    """
    import importlib.util

    assert importlib.util.find_spec("app.memory.reranker") is None


def test_retrieval_returns_the_fused_order(tmp_path):
    """Scores must be non-increasing — nothing silently reorders rows."""
    store = MemoryStore(base_dir=tmp_path)
    _seed(store, "用户是软件开发人员，需要处理bug", importance=0.6,
          stable_key="fact:user:occ")
    _seed(store, "用户写代码时容易烦躁", importance=0.6,
          stable_key="fact:user:mood")

    results = store.search_memories("我是做开发的，写代码", character_id="monika", limit=5)

    assert results
    scores = [row["score"] for row in results]
    assert scores == sorted(scores, reverse=True)
