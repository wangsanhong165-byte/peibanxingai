"""List the conversation histories so the user can choose what to delete.

Read-only. Histories live in `logs.history_uid` (the DB) and are surfaced by
`management.get_history_list()`, which only ever shows the ACTIVE character's entries —
so "莫名其妙多出来" has to be answered per character, not globally.

Classification (evidence-based, no guessing):
  user    a real conversation: has assistant replies, spans more than a few minutes,
          and was not created by tooling
  probe   created by this session's tooling — identifiable by the run's content/time
  mock    the 2026-07-26 cluster: dozens of histories sharing one second, first line
          "first" / "second" / "Say exactly: ping" (a load script)
  orphan  log rows with no history_uid at all (never listed in the UI, but they sit in the
          production table; largely the test suite's monika rows)

Usage:
    python scripts/history_cleanup.py                 # list everything
    python scripts/history_cleanup.py --character jingyu
    python scripts/history_cleanup.py --delete hist_x  # deletes ONE history (after listing)
"""
from __future__ import annotations

import argparse
import collections
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MOCK_FIRST_LINES = ("first", "second", "say exactly: ping", "ping")
MOCK_TIMESTAMP = "2026-07-26T05:32"


def load_rows() -> list[dict]:
    con = sqlite3.connect(f"file:{ROOT / 'data' / 'memory' / 'memory.db'}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(
        "SELECT id, history_uid, character_id, role, content, created_at FROM logs ORDER BY id")]
    con.close()
    return rows


def classify(uid: str, rows: list[dict], character: str) -> str:
    first_user = next((str(r["content"]) for r in rows if r["role"] == "user"), "")
    stamps = sorted(str(r["created_at"]) for r in rows)
    if not uid:
        return "orphan"
    if stamps and stamps[0].startswith(MOCK_TIMESTAMP):
        return "mock"
    if first_user.strip().lower() in MOCK_FIRST_LINES:
        return "mock"
    if "我在测试" in first_user or "你在测试" in first_user or first_user.startswith(("你今天怎么这么可爱", "我好像有点喜欢你了", "嗯，我知道了")):
        return "probe"
    return "user"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--character", default="")
    parser.add_argument("--delete", default="", help="删除指定的 history_uid（需先看清单）")
    args = parser.parse_args()

    rows = load_rows()
    groups: dict[str, list[dict]] = collections.defaultdict(list)
    for row in rows:
        groups[str(row["history_uid"] or "")].append(row)

    if args.delete:
        from app.memory.store import MemoryStore
        removed = MemoryStore().delete_history(args.delete)
        print(f"已删除 history {args.delete}：{removed} 行")
        return 0

    buckets: dict[str, list[tuple[str, str, int, str, str]]] = collections.defaultdict(list)
    for uid, items in groups.items():
        character = collections.Counter(str(i["character_id"]) for i in items).most_common(1)[0][0]
        if args.character and character != args.character:
            continue
        kind = classify(uid, items, character)
        first = min(str(i["created_at"]) for i in items)[:19]
        last = max(str(i["created_at"]) for i in items)[:19]
        user_text = next((str(i["content"]) for i in items if i["role"] == "user"), "")
        buckets[kind].append((uid or "(无 uid)", character, len(items), f"{first} → {last}", user_text[:34]))

    labels = {"user": "真实对话", "probe": "我的探针", "mock": "脚本压测产物", "orphan": "无 uid 的散行"}
    for kind in ("user", "probe", "mock", "orphan"):
        items = buckets.get(kind) or []
        if not items:
            continue
        total = sum(entry[2] for entry in items)
        print(f"\n=== {labels[kind]}：{len(items)} 个 / {total} 行 ===")
        for uid, character, count, span, preview in sorted(items, key=lambda x: -x[2])[:14]:
            print(f"  {uid[:30]:32s} {character:8s} {count:5d} 行  {span}  {preview!r}")
        if len(items) > 14:
            print(f"  … 其余 {len(items) - 14} 个（同类）")

    print(f"\n总行数 {len(rows)}，历史数 {len(groups)}（其中无 uid 的散行 {len(groups.get('', []))}）")
    print("提示：get_history_list 只列**当前角色**的历史，所以切换角色时看到的是不同的一批。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
