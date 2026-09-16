"""A2/A3: post-turn self-review + extract-before-destroy.

A2 (reviewer): a light LLM pass over the latest turn writes durable facts
without ever touching the logs table (isolation rule).
A3 (extract_from_turns / forget): durable facts are extracted from logs
about to be deleted before the rows disappear.
"""

import asyncio

from app.memory.store import MemoryStore
from app.memory.reviewer import review_turn
from app.memory.extractor import extract_from_turns
from app.providers.memory.sqlite_memory import SQLiteMemory


class _MockLLM:
    def __init__(self, response):
        self._response = response
        self.calls = 0

    def generate_text(self, **kwargs):
        self.calls += 1
        return self._response


_FACT_JSON = (
    '[{"fact": "用户最近开始学游泳", "type": "fact", "subject": "user", '
    '"predicate": "hobby", "stable_key": "fact:user:hobby", "confidence": 0.9, '
    '"importance": 0.7, "tags": ["游泳"]}]'
)


# ── A2: reviewer ──────────────────────────────────────────────────────────


def test_review_turn_writes_facts_not_logs(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    store.log_turn(
        "用户说他开始学游泳了",
        {"reply_text": "太棒了"},
        character_id="monika", turn_id="t1", write_token="w1",
    )
    llm = _MockLLM(_FACT_JSON)

    result = review_turn(llm, character_id="monika", store=store)

    assert result["reviewed"] is True
    assert result["stored"] == ["用户最近开始学游泳"]
    # The fact landed in the canonical memories table…
    assert store.list_memories(character_id="monika")
    # …but the reviewer's own activity never entered the logs (isolation rule).
    assert len(store.recent_turns(10)) == 2


def test_review_turn_nothing_to_save(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    store.log_turn(
        "嗯嗯", {"reply_text": "好的"}, character_id="monika",
        turn_id="t1", write_token="w1",
    )
    llm = _MockLLM("[]")

    result = review_turn(llm, character_id="monika", store=store)

    assert result["reviewed"] is True
    assert result["stored"] == []
    assert store.list_memories(character_id="monika", active_only=False) == []


def test_review_turn_skips_too_short_turn(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    llm = _MockLLM(_FACT_JSON)
    result = review_turn(llm, character_id="monika", store=store)
    assert result["reviewed"] is False
    assert llm.calls == 0


def test_ticker_schedules_review_every_3_turns(monkeypatch):
    from app.memory.ticker import MemoryTicker

    class _LLM:
        def generate_text(self, **kw):
            return "[]"

    ticker = MemoryTicker(llm_adapter=_LLM())
    scheduled = []
    monkeypatch.setattr(ticker, "_run_background", lambda fn: scheduled.append(fn))

    for _ in range(9):
        ticker.notify_turn()

    reviews = sum(1 for fn in scheduled if getattr(fn, "__name__", "") == "_on_review")
    assert reviews == 3


def test_ticker_review_throttled(monkeypatch):
    from app.memory.ticker import MemoryTicker

    calls = []

    def fake_review(llm_adapter, character_id="", character_name="", store=None):
        calls.append(1)
        return {"reviewed": True, "stored": []}

    monkeypatch.setattr("app.memory.ticker.review_turn", fake_review)
    ticker = MemoryTicker(llm_adapter=_MockLLM("[]"))
    ticker._on_review()
    ticker._on_review()  # within the 20s throttle window → skipped
    assert len(calls) == 1


# ── A3: extract-before-destroy ────────────────────────────────────────────


def test_extract_from_turns(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    turns = [
        {"role": "user", "content": "我最近开始学游泳了"},
        {"role": "assistant", "content": "很棒，加油！"},
    ]
    llm = _MockLLM(_FACT_JSON)

    stats = extract_from_turns(turns, llm, character_id="monika", store=store)

    assert stats["facts_stored"] == 1
    assert store.list_memories(character_id="monika")


def test_extract_from_turns_skips_empty(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    llm = _MockLLM(_FACT_JSON)
    stats = extract_from_turns([], llm, character_id="monika", store=store)
    assert stats["facts_stored"] == 0
    assert llm.calls == 0


def test_logs_before_returns_oldest_last(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    store.log_turn(
        "第一条", {"reply_text": "一"}, character_id="monika",
        turn_id="t1", write_token="w1",
    )
    store.log_turn(
        "第二条", {"reply_text": "二"}, character_id="monika",
        turn_id="t2", write_token="w2",
    )
    rows = store.logs_before("2099-01-01", limit=10)
    contents = [r["content"] for r in rows]
    assert contents == ["第一条", "一", "第二条", "二"]


def test_forget_extracts_before_delete(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    store.log_turn(
        "用户提到他养了一只猫叫咪咪",
        {"reply_text": "好可爱"},
        character_id="monika", turn_id="t1", write_token="w1",
    )
    # Age the logs so a realistic past cutoff deletes them but not the
    # fact extracted just now (its created_at is "now").
    store._get_conn().execute(
        "UPDATE logs SET created_at = '2023-06-01T00:00:00+00:00'"
    )
    store._get_conn().commit()

    mem = SQLiteMemory(store=store)
    mem._llm_adapter = _MockLLM(
        '[{"fact": "用户养了一只猫", "type": "fact", "subject": "user", '
        '"predicate": "pet", "stable_key": "fact:user:pet", "confidence": 0.9, '
        '"importance": 0.7, "tags": ["猫"]}]'
    )

    count = asyncio.run(mem.forget("2024-01-01"))

    # Durable fact survived the delete (extract ran before destroy)…
    assert any("猫" in f["content"] for f in store.list_memories(character_id="monika"))
    # …while the aged logs were actually removed.
    assert len(store.recent_turns(10)) == 0
    assert count >= 2


def test_forget_without_llm_still_deletes(tmp_path):
    store = MemoryStore(base_dir=tmp_path)
    store.log_turn(
        "没有 LLM 也要能删", {"reply_text": "是"},
        character_id="monika", turn_id="t1", write_token="w1",
    )
    mem = SQLiteMemory(store=store)  # no _llm_adapter set
    count = asyncio.run(mem.forget("2099-01-01"))
    assert count >= 2
    assert len(store.recent_turns(10)) == 0


# ── open_loop activation ────────────────────────────────────────────────────


def test_parse_pending_section_extracts_items():
    from app.memory.extractor import _parse_pending_section

    summary = (
        "[还悬着] 答应用户的鬼故事还没开始写；用户还想深聊灵异话题。\n"
        "[现状] 聊了很多。\n"
        "[已聊透] 用户对鬼是否存在的看法聊透了。\n"
    )
    items = _parse_pending_section(summary)
    assert items == ["答应用户的鬼故事还没开始写", "用户还想深聊灵异话题"]


def test_parse_pending_section_empty_and_missing():
    from app.memory.extractor import _parse_pending_section

    assert _parse_pending_section("[现状] 聊了什么\n") == []
    assert _parse_pending_section("[还悬着] （无）\n[现状] 聊了什么\n") == []
    assert _parse_pending_section("") == []


def test_numbered_pending_list_loses_its_markers():
    """The summarizer writes "[还悬着] 1-3 条" as a numbered list.

    Measured in production (2026-09-16): the markers were stored verbatim, so
    every open_loop row — and the summary text the LLM reads back — carried
    "1. " / "2. " / "3. ".
    """
    from app.memory.extractor import _parse_pending_section

    summary = (
        "[还悬着]\n"
        "1. 他右脸那种异常感觉始终没正面回应过，还想再确认一次\n"
        "2. 他欠着的那份甜点还没兑现\n"
        "3. 说要一起看的成品没准信\n"
        "\n[现状] 聊了很多。\n"
    )
    items = _parse_pending_section(summary)
    assert items == [
        "他右脸那种异常感觉始终没正面回应过，还想再确认一次",
        "他欠着的那份甜点还没兑现",
        "说要一起看的成品没准信",
    ]


def test_list_marker_forms_are_all_stripped():
    from app.memory.extractor import _strip_list_marker

    assert _strip_list_marker("- 他欠着甜点") == "他欠着甜点"
    assert _strip_list_marker("* 他欠着甜点") == "他欠着甜点"
    assert _strip_list_marker("1. 他欠着甜点") == "他欠着甜点"
    assert _strip_list_marker("2) 他欠着甜点") == "他欠着甜点"
    assert _strip_list_marker("3、他欠着甜点") == "他欠着甜点"
    assert _strip_list_marker("第4条 他欠着甜点") == "他欠着甜点"
    # Doubly marked ("- 1. …") is fully stripped, not just once.
    assert _strip_list_marker("- 1. 他欠着甜点") == "他欠着甜点"
    # A topic that legitimately opens with a number has no separator after the
    # digits, so it must survive untouched.
    assert _strip_list_marker("42 是他最喜欢的数字") == "42 是他最喜欢的数字"
    assert _strip_list_marker("2026年9月12日的事") == "2026年9月12日的事"


def test_pending_topic_key_ignores_list_position():
    """The regression this guards: the key IS the upsert match.

    A topic whose number changed (it moved down the list between two summary
    cycles) got a different key, so `upsert_memory` found no active row and
    inserted a new one instead of updating in place — memory.db held 80
    open_loop rows for one character, same thread re-created under `1…`, `2…`.
    """
    from app.memory.extractor import _pending_topic_key

    first = _pending_topic_key("1. 他右脸那种异常感觉始终没正面回应过，我早前提过可能严重")
    second = _pending_topic_key("2. 他右脸那种异常感觉始终没正面回应过，我早前提过可能严重")
    bare = _pending_topic_key("他右脸那种异常感觉始终没正面回应过，我早前提过可能严重")
    assert first == second == bare

    # Distinct topics must still get distinct keys.
    assert _pending_topic_key("他右脸有异常感觉") != _pending_topic_key("他还欠着一份甜点")


def test_sentence_marks_inside_quotes_do_not_split():
    """Production defect: this line was stored as two fragment rows.

    memory.db ids 78/79 held `用户最后问了句"几点了` and `"，Monika说不知道…`
    """
    from app.memory.extractor import _parse_pending_section

    summary = (
        '[还悬着] 用户最后问了句"几点了？"，Monika说不知道并反问了他那边的时间。\n'
        "[现状] 聊了很多。\n"
    )
    items = _parse_pending_section(summary)
    assert items == ['用户最后问了句"几点了？"，Monika说不知道并反问了他那边的时间']


def test_unbalanced_quote_does_not_swallow_the_rest():
    from app.memory.extractor import _parse_pending_section

    # An odd number of `"` means the pairing is unknowable, so the quote is read
    # as an ordinary character and the separators still apply. (Toggling on it
    # would open a span that absorbs every following line.)
    summary = (
        '[还悬着] 他说了句"半句话就没下文了。他还欠着一份甜点。\n'
        "[现状] 聊了很多。\n"
    )
    items = _parse_pending_section(summary)
    assert len(items) == 2
    assert items[1] == "他还欠着一份甜点"


def test_balanced_quotes_pair_even_when_no_punctuation_inside():
    from app.memory.extractor import _parse_pending_section

    summary = (
        '[还悬着] 他提到的"赖暴力模型"到底指什么，没人解释过。他还欠着一份甜点。\n'
        "[现状] 聊了很多。\n"
    )
    items = _parse_pending_section(summary)
    assert items == ["他提到的\"赖暴力模型\"到底指什么，没人解释过", "他还欠着一份甜点"]


def test_sync_open_loops_stores_marker_free_content(tmp_path):
    from app.memory.extractor import sync_open_loops

    store = MemoryStore(base_dir=tmp_path)
    sync_open_loops(
        store,
        "monika",
        "[还悬着]\n1. 答应用户的鬼故事还没开始写。\n2. 用户还想深聊灵异话题。\n"
        "[现状] 聊了很多。\n[已聊透] 无。\n",
    )
    loops = store.list_memories(
        character_id="monika", memory_type="open_loop", active_only=True
    )
    contents = sorted(item["content"] for item in loops)
    assert contents == sorted(["答应用户的鬼故事还没开始写", "用户还想深聊灵异话题"])


def test_sync_open_loops_keeps_one_row_when_position_changes(tmp_path):
    """End-to-end: the same thread renumbered must not create a second row."""
    from app.memory.extractor import sync_open_loops

    store = MemoryStore(base_dir=tmp_path)
    topic = "他右脸那种异常感觉始终没正面回应过，我早前提过可能严重"
    sync_open_loops(
        store, "monika",
        f"[还悬着]\n1. {topic}。\n[现状] x\n[已聊透] 无。\n",
    )
    sync_open_loops(
        store, "monika",
        f"[还悬着]\n1. 他还欠着一份甜点。\n2. {topic}。\n[现状] x\n[已聊透] 无。\n",
    )
    active = store.list_memories(
        character_id="monika", memory_type="open_loop", active_only=True
    )
    assert len(active) == 2, [item["content"] for item in active]
    assert sum(1 for item in active if topic in item["content"]) == 1


def test_sync_open_loops_stores_pending_as_open_loop(tmp_path):
    from app.memory.extractor import sync_open_loops

    store = MemoryStore(base_dir=tmp_path)
    summary = (
        "[还悬着] 答应用户的鬼故事还没开始写。\n"
        "[现状] 聊了很多。\n[已聊透] 无。\n"
    )
    stats = sync_open_loops(store, "monika", summary)
    loops = store.list_memories(
        character_id="monika", memory_type="open_loop", active_only=True
    )
    assert stats["open_loops_open"] == 1
    assert len(loops) == 1
    assert loops[0]["memory_type"] == "open_loop"
    assert "鬼故事" in loops[0]["content"]


def test_sync_open_loops_closes_resolved_topic(tmp_path):
    from app.memory.extractor import sync_open_loops

    store = MemoryStore(base_dir=tmp_path)
    sync_open_loops(store, "monika",
                    "[还悬着] 答应用户的鬼故事还没开始写。\n[现状] x\n[已聊透] 无。\n")
    # Next summary drops the pending topic -> the loop must close (active=0).
    stats = sync_open_loops(store, "monika",
                            "[还悬着] （无）\n[现状] 鬼故事已经写完了。\n[已聊透] 鬼故事写完了。\n")
    assert stats["open_loops_closed"] == 1
    active = store.list_memories(
        character_id="monika", memory_type="open_loop", active_only=True
    )
    assert active == []


def test_sync_open_loops_reopens_topic_via_upsert_revive(tmp_path):
    from app.memory.extractor import sync_open_loops

    store = MemoryStore(base_dir=tmp_path)
    sync_open_loops(store, "monika",
                    "[还悬着] 答应用户的鬼故事还没开始写。\n[现状] x\n[已聊透] 无。\n")
    sync_open_loops(store, "monika",
                    "[还悬着] （无）\n[现状] 写完了。\n[已聊透] 鬼故事写完。\n")
    # Same topic comes back later -> the loop row is revived, not duplicated.
    sync_open_loops(store, "monika",
                    "[还悬着] 答应用户的鬼故事还没开始写。\n[现状] 又要写。\n[已聊透] 无。\n")
    active = store.list_memories(
        character_id="monika", memory_type="open_loop", active_only=True
    )
    assert len(active) == 1
