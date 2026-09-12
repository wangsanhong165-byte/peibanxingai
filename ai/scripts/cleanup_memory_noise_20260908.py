"""One-shot memory hygiene pass after the 2026-09-08 noise audit.

Root causes fixed in code the same day (regex learning fired inside
interrogative clauses; question-shaped extractions became preferences). This
script cleans the surviving rows:

  retire (soft, active=0 — reversible):
    #40  monika  "用户的幸运数字是42"            — duplicate of #17 (preference)
    #26  monika  "用户的幸运数字是42" (fact)     — same fact double-stored
    #52  monika  "用户喜欢朦胧唯美的文学风格"     — duplicate of #142
    #131 monika  "用户偏好朦胧、唯美的美学风格"   — duplicate of #142
    #220 jingyu  "用户喜欢提拉米苏"              — regex duplicate written
                                                  during the user's denial turn
    #7   monika  "用户询问Monika是否喜欢他"      — question stored as preference
    #219 jingyu  "用户喜欢吃什么"                — question stored as preference
  retype:
    #183 jingyu  "用户被领导批评报告写得不用心…"  preference → episode (one-shot
                                                  event, not a stable dislike)

Every operation verifies the row's id AND content prefix AND active flag
before touching anything, and aborts on any mismatch. Touched rows are
dumped to data/backups/memory-cleanup-20260908.json first.

Usage: D:/conda/python.exe scripts/cleanup_memory_noise_20260908.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.memory.store import memory_store  # noqa: E402

_RETIRE = [
    (40, "用户的幸运数字是42"),
    (26, "用户的幸运数字是42"),
    (52, "用户喜欢朦胧唯美的文学风格"),
    (131, "用户偏好朦胧、唯美的美学风格"),
    (220, "用户喜欢提拉米苏"),
    (7, "用户询问Monika是否喜欢他"),
    (219, "用户喜欢吃什么"),
]
_RETYPE = [
    (183, "用户被领导批评报告写得不用心", "episode"),
]

_BACKUP = Path(__file__).resolve().parents[1] / "data" / "backups" / (
    "memory-cleanup-20260908.json"
)


def _row(memory_id: int) -> dict:
    row = memory_store._get_conn().execute(
        "SELECT * FROM memories WHERE id = ?", (memory_id,)
    ).fetchone()
    return dict(row) if row else {}


def main() -> int:
    touched: list[dict] = []
    for memory_id, expected in _RETIRE + [(i, c) for i, c, _t in _RETYPE]:
        row = _row(memory_id)
        if not row:
            print(f"ABORT: id {memory_id} not found")
            return 1
        if not str(row["content"]).startswith(expected):
            print(
                f"ABORT: id {memory_id} content drifted: "
                f"{str(row['content'])[:60]!r}"
            )
            return 1
        touched.append(row)

    _BACKUP.write_text(
        json.dumps(touched, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8",
    )
    print(f"backup: {_BACKUP} ({len(touched)} rows)")

    retired = 0
    for memory_id, expected in _RETIRE:
        row = _row(memory_id)
        if row["active"] == 0:
            print(f"skip retire #{memory_id} (already inactive)")
            continue
        if memory_store.forget_memory(memory_id):
            retired += 1
            print(f"retired #{memory_id}: {str(row['content'])[:40]}")
        else:
            print(f"FAILED retire #{memory_id}")

    conn = memory_store._get_conn()
    retyped = 0
    for memory_id, expected, new_type in _RETYPE:
        row = _row(memory_id)
        if row["memory_type"] == new_type:
            print(f"skip retype #{memory_id} (already {new_type})")
            continue
        conn.execute(
            "UPDATE memories SET memory_type = ?, updated_at = "
            "strftime('%Y-%m-%dT%H:%M:%S+00:00','now') WHERE id = ?",
            (new_type, memory_id),
        )
        retyped += 1
        print(f"retyped #{memory_id}: preference -> {new_type}")
    conn.commit()

    print(f"\ndone: {retired} retired, {retyped} retyped")

    print("\n--- remaining ACTIVE preference rows ---")
    for r in conn.execute(
        "SELECT id, character_id, importance, content FROM memories "
        "WHERE memory_type='preference' AND active=1 ORDER BY character_id, id"
    ):
        print(dict(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
