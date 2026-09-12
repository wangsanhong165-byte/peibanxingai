"""Retrieval-key backfill: give stored rows the keys they never got.

Rows written before the extractor emitted tags/paraphrases cannot be reached by
a differently-worded query — "我的职业是什么来着" and "用户是软件开发人员" share
no bigrams, so without a key bridge the row is simply not retrievable.
Measured 2026-09-10: 71 of 83 active rows had no paraphrases.

The backfill is idempotent, bounded, offline, and fail-open.
"""

import json

from app.memory import embedder as embedder_module
from app.memory.embedder import LocalEmbedder
from app.memory.extractor import backfill_retrieval_keys
from app.memory.store import MemoryStore


class _RecordingEmbedder(LocalEmbedder):
    """Deterministic 4-D embedder that records every document it is asked for."""

    def __init__(self):
        super().__init__(base_dir=None)
        self.texts: list[str] = []

    def available(self) -> bool:  # noqa: D102
        return True

    def expected_dim(self) -> int:  # noqa: D102
        return 4

    def embed_query(self, text: str):  # noqa: D102
        return [0.5, 0.5, 0.5, 0.5]

    def embed_document(self, text: str):  # noqa: D102
        self.texts.append(text)
        return [0.5, 0.5, 0.5, 0.5]


class _FakeLLM:
    def __init__(self, reply: str):
        self._reply = reply
        self.calls: list[dict] = []

    def generate_text(self, **kwargs) -> str:
        self.calls.append(kwargs)
        return self._reply


def _store_with_rows(tmp_path, monkeypatch, contents=("用户是软件开发人员",)):
    monkeypatch.setattr(embedder_module, "_instance", _RecordingEmbedder())
    store = MemoryStore(base_dir=tmp_path)
    ids = [
        store.upsert_memory(
            memory_type="fact", subject="user", predicate=f"p{i}",
            content=content, character_id="monika", importance=0.7,
        )
        for i, content in enumerate(contents)
    ]
    return store, ids


def _row(store, memory_id):
    return store._get_conn().execute(
        "SELECT * FROM memories WHERE id = ?", (memory_id,)
    ).fetchone()


# ── candidate selection ───────────────────────────────────────────────────

def test_rows_missing_keys_selects_only_rows_without_paraphrases(tmp_path, monkeypatch):
    store, (keyless, keyed) = _store_with_rows(
        tmp_path, monkeypatch, ("用户是软件开发人员", "用户喜欢深夜聊天")
    )
    store.set_retrieval_keys(keyed, ["作息"], ["几点睡"])

    rows = store.rows_missing_retrieval_keys(character_id="monika", limit=50)

    assert [row["id"] for row in rows] == [keyless]


def test_rows_missing_keys_is_character_scoped(tmp_path, monkeypatch):
    store, _ = _store_with_rows(tmp_path, monkeypatch)
    assert store.rows_missing_retrieval_keys(character_id="someone-else", limit=50) == []


# ── writing keys ──────────────────────────────────────────────────────────

def test_set_retrieval_keys_writes_keys_and_reembeds_the_document(tmp_path, monkeypatch):
    store, (memory_id,) = _store_with_rows(tmp_path, monkeypatch)
    embedder = embedder_module._instance

    assert store.set_retrieval_keys(memory_id, ["职业"], ["做什么工作", "程序员"]) is True

    row = _row(store, memory_id)
    assert json.loads(row["tags"]) == ["职业"]
    assert json.loads(row["paraphrases"]) == ["做什么工作", "程序员"]
    # The embedded document is content + keys, so the keys must reach the model.
    assert embedder.texts, "no embed call happened"
    assert "相关说法" in embedder.texts[-1]
    assert "程序员" in embedder.texts[-1]
    assert row["embedding"] is not None


def test_set_retrieval_keys_leaves_the_activity_clock_alone(tmp_path, monkeypatch):
    """Restoring keys is not new information — recency/decay must not be faked."""
    store, (memory_id,) = _store_with_rows(tmp_path, monkeypatch)
    before = _row(store, memory_id)["updated_at"]

    store.set_retrieval_keys(memory_id, ["职业"], ["做什么工作"])

    assert _row(store, memory_id)["updated_at"] == before


def test_set_retrieval_keys_rejects_unknown_ids_and_empty_keys(tmp_path, monkeypatch):
    store, (memory_id,) = _store_with_rows(tmp_path, monkeypatch)

    assert store.set_retrieval_keys(999999, ["x"], ["y"]) is False
    assert store.set_retrieval_keys(memory_id, [], []) is False
    assert json.loads(_row(store, memory_id)["paraphrases"]) == []


# ── the backfill itself ───────────────────────────────────────────────────

def test_backfill_writes_keys_from_the_llm(tmp_path, monkeypatch):
    store, (memory_id,) = _store_with_rows(tmp_path, monkeypatch)
    llm = _FakeLLM(json.dumps([
        {"id": memory_id, "tags": ["职业", "编程"],
         "paraphrases": ["做什么工作", "程序员"]},
    ], ensure_ascii=False))

    stats = backfill_retrieval_keys(store, llm, "monika")

    assert stats == {"candidates": 1, "updated": 1}
    assert json.loads(_row(store, memory_id)["paraphrases"]) == ["做什么工作", "程序员"]
    # The row is no longer a candidate: the pass is idempotent.
    assert store.rows_missing_retrieval_keys(character_id="monika", limit=50) == []


def test_backfill_ignores_ids_outside_the_candidate_set(tmp_path, monkeypatch):
    store, (memory_id,) = _store_with_rows(tmp_path, monkeypatch)
    llm = _FakeLLM(json.dumps([
        {"id": memory_id + 500, "tags": ["x"], "paraphrases": ["y"]},
        {"id": "not-an-int", "tags": ["x"], "paraphrases": ["y"]},
    ]))

    stats = backfill_retrieval_keys(store, llm, "monika")

    assert stats == {"candidates": 1, "updated": 0}
    assert json.loads(_row(store, memory_id)["paraphrases"]) == []


def test_backfill_drops_absurd_keys(tmp_path, monkeypatch):
    store, (memory_id,) = _store_with_rows(tmp_path, monkeypatch)
    llm = _FakeLLM(json.dumps([
        {"id": memory_id, "tags": ["职业", "x" * 80, "", "职业"],
         "paraphrases": ["做什么工作", "   "]},
    ], ensure_ascii=False))

    backfill_retrieval_keys(store, llm, "monika")

    row = _row(store, memory_id)
    assert json.loads(row["tags"]) == ["职业"]
    assert json.loads(row["paraphrases"]) == ["做什么工作"]


def test_backfill_is_fail_open_on_empty_and_unparsable_replies(tmp_path, monkeypatch, caplog):
    store, (memory_id,) = _store_with_rows(tmp_path, monkeypatch)

    assert backfill_retrieval_keys(store, _FakeLLM(""), "monika")["updated"] == 0
    with caplog.at_level("WARNING"):
        assert backfill_retrieval_keys(store, _FakeLLM("抱歉，我做不到"), "monika")["updated"] == 0
    assert json.loads(_row(store, memory_id)["paraphrases"]) == []
    assert any("not a JSON array" in r.getMessage() for r in caplog.records)


def test_backfill_is_a_noop_without_an_adapter(tmp_path, monkeypatch):
    store, _ = _store_with_rows(tmp_path, monkeypatch)

    assert backfill_retrieval_keys(store, None, "monika") == {"candidates": 0, "updated": 0}


def test_backfill_accepts_code_fenced_json(tmp_path, monkeypatch):
    store, (memory_id,) = _store_with_rows(tmp_path, monkeypatch)
    llm = _FakeLLM(
        "```json\n" + json.dumps([{"id": memory_id, "tags": ["职业"],
                                   "paraphrases": ["做什么工作"]}], ensure_ascii=False)
        + "\n```"
    )

    assert backfill_retrieval_keys(store, llm, "monika")["updated"] == 1


def test_backfill_bounds_the_batch(tmp_path, monkeypatch):
    store, _ = _store_with_rows(
        tmp_path, monkeypatch, tuple(f"用户的事实内容第{i}条，足够长了" for i in range(5))
    )
    llm = _FakeLLM("[]")

    stats = backfill_retrieval_keys(store, llm, "monika", limit=2)

    assert stats["candidates"] == 2


# ── wiring: the offline cycle must actually run it ────────────────────────

def test_extraction_cycle_runs_the_key_backfill(tmp_path, monkeypatch):
    from app.memory import ticker as ticker_mod

    store, _ = _store_with_rows(tmp_path, monkeypatch)
    seen: list[tuple] = []
    monkeypatch.setattr(
        ticker_mod, "backfill_retrieval_keys",
        lambda store_, llm, cid="", **kw: seen.append((store_, cid)) or {
            "candidates": 0, "updated": 0},
    )
    monkeypatch.setattr(
        ticker_mod, "run_extraction_pipeline",
        lambda *a, **k: {"summary": "", "facts_stored": 0},
    )
    monkeypatch.setattr(ticker_mod, "compile_today_and_assemble", lambda cid="": None)
    ticker = ticker_mod.MemoryTicker(llm_adapter=_FakeLLM("[]"), store=store)

    ticker._run_extraction_cycle("monika")

    assert seen == [(store, "monika")]
