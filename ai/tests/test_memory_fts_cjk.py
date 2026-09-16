"""FTS5 CJK retrieval: trigram tokenizer + LIKE fallback.

unicode61 treated a whole CJK run as one token, so no Chinese substring
matched and search_logs had no fallback at all. The fix moves logs_fts to the
trigram tokenizer (>=3 char substrings index) with a LIKE fallback for 1-2 char
queries.

(The legacy `facts` table and its FTS index were retired on 2026-09-16 together
with the rest of the pre-V3 facts subsystem, so the two tests that exercised
`add_fact`/`search_facts` are gone; the tokenizer migration they also covered is
now tested through logs_fts.)
"""

import sqlite3

from app.memory.store import MemoryStore


def _make_store(tmp_path) -> MemoryStore:
    return MemoryStore(base_dir=tmp_path)


def test_search_logs_single_char_falls_back_to_like(tmp_path):
    store = _make_store(tmp_path)
    store.log_turn(
        "用户说猫很可爱",
        {"reply_text": "是的"},
        character_id="monika", turn_id="t1", write_token="w1",
    )
    results = store.search_logs("猫", limit=5, character_id="monika")
    assert any("猫很可爱" in r["content"] for r in results)


def test_search_logs_two_char_falls_back_to_like(tmp_path):
    store = _make_store(tmp_path)
    store.log_turn(
        "最近开始学习游泳了",
        {"reply_text": "加油"},
        character_id="monika", turn_id="t1", write_token="w1",
    )
    results = store.search_logs("游泳", limit=5, character_id="monika")
    assert any("游泳" in r["content"] for r in results)


def test_english_trigram_still_works(tmp_path):
    store = _make_store(tmp_path)
    store.log_turn(
        "the quick brown fox",
        {"reply_text": "ok"},
        character_id="monika", turn_id="t1", write_token="w1",
    )
    results = store.search_logs("quick brown", limit=5, character_id="monika")
    assert any("quick brown" in r["content"] for r in results)


def test_legacy_unicode61_fts_migrates_to_trigram(tmp_path):
    db = tmp_path / "data" / "memory" / "memory.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE logs (id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, "
        "content TEXT NOT NULL, intent TEXT DEFAULT '', character_id TEXT DEFAULT '', "
        "created_at TEXT NOT NULL, turn_id TEXT, write_token TEXT, history_uid TEXT, "
        "metadata_json TEXT DEFAULT '{}')"
    )
    conn.execute(
        "CREATE VIRTUAL TABLE logs_fts USING fts5(content, content=logs, "
        "content_rowid=id, tokenize='unicode61')"
    )
    conn.execute(
        "INSERT INTO logs(role, content, character_id, created_at) "
        "VALUES ('user', '用户最近开始学游泳', 'monika', '2026-01-01T00:00:00+00:00')"
    )
    conn.commit()
    conn.close()

    store = _make_store(tmp_path)
    # The legacy FTS table was rebuilt as trigram…
    sql = store._get_conn().execute(
        "SELECT sql FROM sqlite_master WHERE name='logs_fts'"
    ).fetchone()[0]
    assert "trigram" in sql
    assert "unicode61" not in sql
    # …and existing rows were re-indexed: a 3-char CJK query now hits.
    results = store.search_logs("学游泳", limit=5, character_id="monika")
    assert any("学游泳" in r["content"] for r in results)
