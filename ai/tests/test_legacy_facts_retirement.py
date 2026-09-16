"""The legacy `facts` table retirement (MemoryStore._retire_legacy_facts).

Context: `facts` was written by `add_fact`, which lost its last caller in V3, so
nothing could add to it any more; `backfill_legacy_facts` copied it into
`memories` at startup and was idempotent by stable_key. Once every row was
provably represented, the table (and its FTS index, rebuilt on every
`rebuild_index` for a table nothing queried) became dead weight. The retirement
runs from `_init_db`, so these tests drive it by opening a store over a
hand-built legacy database.

The precondition is the point of these tests: dropping is only safe because the
rows are already in `memories`. A database that still needs the migration must
keep its table, or the retirement would silently destroy the only copy.
"""

import sqlite3

from app.memory.lifecycle import normalize_candidate
from app.memory.store import MemoryStore

FACT = "用户最近因为修复程序错误而烦躁"


def _legacy_db(tmp_path) -> str:
    """Build a pre-V3 database: a `facts` table with one row, no memories yet."""
    db = tmp_path / "data" / "memory" / "memory.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db))
    conn.executescript("""
        CREATE TABLE facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fact TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '[]',
            time TEXT,
            source TEXT DEFAULT '',
            importance REAL DEFAULT 0.5,
            character_id TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
    """)
    conn.execute(
        "INSERT INTO facts(fact, tags, importance, character_id, created_at) "
        "VALUES (?, '[\"情绪\"]', 0.7, 'monika', '2026-01-01T00:00:00+00:00')",
        (FACT,),
    )
    conn.commit()
    conn.close()
    return str(db)


def _table_names(store) -> set[str]:
    return {
        row[0] for row in store._get_conn().execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }


def test_legacy_facts_table_is_retired_once_its_rows_are_migrated(tmp_path):
    db_path = _legacy_db(tmp_path)

    # Seed the migrated counterpart exactly the way the old startup migration did.
    seed = MemoryStore(base_dir=tmp_path)
    candidate = normalize_candidate({"fact": FACT, "importance": 0.7, "confidence": 0.7})
    seed.upsert_memory(character_id="monika", **candidate)
    seed._get_conn().commit()

    store = MemoryStore(base_dir=tmp_path)

    tables = _table_names(store)
    assert "facts" not in tables
    assert "facts_fts" not in tables
    # The row itself survives as a memory, so nothing was lost by dropping.
    assert any(
        item["content"] == FACT
        for item in store.list_memories(character_id="monika", active_only=False)
    )
    # …and a copy was kept next to the database it came from.
    backups = list((tmp_path / "data" / "memory").glob("memory.db.facts-retired-*.json"))
    assert len(backups) == 1
    assert FACT in backups[0].read_text("utf-8")
    assert db_path  # the database under test is the one we built


def test_legacy_facts_table_is_kept_when_a_row_is_not_migrated_yet(tmp_path):
    _legacy_db(tmp_path)

    store = MemoryStore(base_dir=tmp_path)

    assert "facts" in _table_names(store)
    assert store._get_conn().execute("SELECT COUNT(*) FROM facts").fetchone()[0] == 1
    assert not list(
        (tmp_path / "data" / "memory").glob("memory.db.facts-retired-*.json")
    )


def test_fresh_database_has_no_facts_table(tmp_path):
    store = MemoryStore(base_dir=tmp_path)

    tables = _table_names(store)
    assert "facts" not in tables
    assert "facts_fts" not in tables
