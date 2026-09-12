from __future__ import annotations

import gc
import os
import tempfile
from pathlib import Path


_TEST_RUNTIME_DIR: tempfile.TemporaryDirectory[str] | None = None


def pytest_configure(config) -> None:
    """Keep all runtime persistence produced by tests out of live files."""
    global _TEST_RUNTIME_DIR
    _TEST_RUNTIME_DIR = tempfile.TemporaryDirectory(prefix="soullink-pytest-")
    runtime_temp = Path(_TEST_RUNTIME_DIR.name)
    os.environ["SOULLINK_TURN_TRACE_DB"] = str(
        runtime_temp / "runtime" / "turns.db"
    )
    os.environ["MEMORY_DB_PATH"] = str(
        runtime_temp / "memory" / "memory.db"
    )
    # LLM provider profiles hold secrets; tests must never read the live file.
    os.environ["LLM_PROVIDERS_PATH"] = str(
        runtime_temp / "config" / "llm_providers.json"
    )
    # No GPU model belongs in a unit test. The cross-encoder that used to need
    # a switch here was removed from the project on 2026-09-11; the memory
    # layer is CPU-only now (ONNX embedder + cosine prototype classifiers).

    # The compiled-memory tree is NOT under the redirected DB path: it is a
    # directory tree resolved by app.memory.compiler._get_base(). Redirecting
    # only MEMORY_DB_PATH left that tree pointing at the live repo, so a test
    # session ran the compiler against an EMPTY store while writing (and
    # clearing) the real character directories — deleting facts.md/today.md
    # and rewriting memory.md with 「（暂无）」 for the live characters. That is
    # what emptied the production compiled memory (2026-09-10 incident; the
    # sections had been disappearing during test-heavy sessions since
    # 2026-08-28). Pin the base into the temp runtime dir for the session.
    _redirect_compiled_memory_base(runtime_temp)


def _redirect_compiled_memory_base(runtime_temp: Path) -> None:
    try:
        from app.memory import compiler as memory_compiler

        memory_compiler._BASE_DIR = runtime_temp
    except (ImportError, RuntimeError, AttributeError):
        pass
    # The prototype vector caches sit in the same live tree (data/memory) and
    # are resolved by their own module-level base.
    try:
        from app.memory import emotion_prototypes

        emotion_prototypes._CACHE_DIR = runtime_temp / "memory"
    except (ImportError, RuntimeError, AttributeError):
        pass


def pytest_unconfigure(config) -> None:
    """Close test SQLite stores before removing their isolated data."""
    global _TEST_RUNTIME_DIR
    try:
        from app.memory.store import MemoryStore

        for candidate in gc.get_objects():
            if isinstance(candidate, MemoryStore):
                candidate.stop()
        gc.collect()
    except (ImportError, RuntimeError):
        pass
    if _TEST_RUNTIME_DIR is not None:
        _TEST_RUNTIME_DIR.cleanup()
        _TEST_RUNTIME_DIR = None
