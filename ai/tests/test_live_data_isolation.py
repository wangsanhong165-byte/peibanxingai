"""The test session must never write the live data tree.

Regression guard for the 2026-09-10 incident: tests redirected MEMORY_DB_PATH
into a temp directory but left app.memory.compiler's base directory pointing at
the live repo. A test run therefore compiled against an EMPTY store while
writing into `data/memory/compiled/<character>/` — `facts_digest` and
`today_digest` saw "no facts, no turns" and called `_clear_section`, deleting
the live `facts.md` / `today.md` and rewriting `memory.md` with 「（暂无）」.

Those two calls are exactly what these tests exercise.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LIVE_COMPILED = REPO_ROOT / "data" / "memory" / "compiled"
LIVE_DATA = REPO_ROOT / "data"


def test_compiled_memory_base_is_redirected_away_from_the_live_repo():
    from app.memory import compiler

    assert compiler._get_base() != REPO_ROOT, (
        "the compiled-memory base still points at the live repo — a test run "
        "would clear real character sections"
    )
    assert not str(compiler._char_dir("jingyu")).startswith(str(LIVE_COMPILED))


def test_compiled_memory_writes_land_under_the_redirected_base():
    """Run the call that used to delete live sections and check where it wrote."""
    from app.memory import compiler

    compiler.compile_today_and_assemble("jingyu")

    char_dir = compiler._char_dir("jingyu")
    assert char_dir.is_relative_to(compiler._get_base())
    assert not char_dir.is_relative_to(LIVE_COMPILED)


def test_memory_store_points_at_a_temp_database():
    from app.memory.store import memory_store

    assert not Path(memory_store._db_path).is_relative_to(LIVE_DATA), (
        "tests must not open the live memory database"
    )


def test_prototype_vector_cache_is_redirected():
    from app.memory import emotion_prototypes

    assert not Path(emotion_prototypes._CACHE_DIR).is_relative_to(LIVE_DATA)
