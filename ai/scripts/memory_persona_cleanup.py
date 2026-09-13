"""③ Clean the stored memories that call the character an AI, and the screenshot-derived
"user facts". Dry-run by default; every change is backed up before it is applied.

Why the distinction matters: a blanket "remove every AI mention" would also delete real
user content — `用户在做…AI妹妹语音…项目` is the user's own project vocabulary, not a persona
leak. So each hit is classified:

  leak   the row describes HER as an AI / 助手 / 它   -> rewrite to the character's name or 她
  legit  "AI" is part of what the user does or uses  -> keep untouched
  screen the row records something only visible in a screenshot she saw -> deactivate
         (the mechanism is fixed in the extractor/prompts; these are the leftovers)

Usage:
    python scripts/memory_persona_cleanup.py            # dry-run, prints the diff
    python scripts/memory_persona_cleanup.py --apply    # writes a backup, then applies
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sqlite3
import sys
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CHARACTER = "jingyu"
CHARACTER_NAME = "鲸鱼娘"

# Rows whose ONLY reason to mention AI/助手/它 is that they describe her as such.
LEAK_PATTERNS = [
    (re.compile(r"误以为\s*AI\s*生气"), f"误以为{CHARACTER_NAME}生气"),
    (re.compile(r"误判\s*AI\s*生气"), f"误判{CHARACTER_NAME}生气"),
    (re.compile(r"和助手聊天"), f"和{CHARACTER_NAME}聊天"),
    (re.compile(r"逗它"), f"逗{CHARACTER_NAME}"),
]
# Rows where "AI" is the user's own subject matter — never touched.
LEGIT_HINTS = ("AI妹妹", "AI 妹妹", "AI技术", "AI 技术", "AI工具", "AI 工具", "AIGC")
# Rows that record something only she could see on his screen.
SCREEN_PATTERNS = [re.compile(r"protocol\.error"), re.compile(r"ping/?pong"),
                   re.compile(r"终端.*(报错|死磕)"), re.compile(r"屏幕(上|里)")]


def load_rows() -> list[dict]:
    con = sqlite3.connect(f"file:{ROOT / 'data' / 'memory' / 'memory.db'}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(
        "SELECT id, memory_type, content, active, confidence FROM memories "
        "WHERE character_id = ? ORDER BY id", (CHARACTER,))]
    con.close()
    return rows


def plan(rows: list[dict]) -> list[dict]:
    actions = []
    for row in rows:
        content = str(row["content"])
        if any(hint in content for hint in LEGIT_HINTS):
            continue
        rewritten = content
        for pattern, replacement in LEAK_PATTERNS:
            rewritten = pattern.sub(replacement, rewritten)
        if rewritten != content:
            actions.append({"id": row["id"], "kind": "leak",
                            "before": content, "after": rewritten,
                            "active": bool(row["active"])})
        else:
            if any(p.search(content) for p in SCREEN_PATTERNS):
                actions.append({"id": row["id"], "kind": "screen",
                                "before": content, "after": "(停用：内容来自她看到的屏幕，不是用户说的)",
                                "active": bool(row["active"])})
    return actions


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="写入（先落备份）")
    parser.add_argument("--check", action="store_true",
                        help="只检查：有命中就退出码 1（供验收单/CI 当守卫用，绝不写库）")
    args = parser.parse_args()

    rows = load_rows()
    actions = plan(rows)
    print(f"扫过 {len(rows)} 条 {CHARACTER} 记忆，命中 {len(actions)} 条需要处理：\n")
    for item in actions:
        mark = "改写" if item["kind"] == "leak" else "停用"
        state = "" if item["active"] else "（本来就已停用）"
        print(f"  [{mark}] id={item['id']} {state}")
        print(f"        - {item['before'][:78]}")
        print(f"        + {item['after'][:78]}")
    if not actions:
        print("  无需处理")
        return 0

    if args.check:
        # 只有"仍在生效"的行才算失败：已停用的行（active=0）是留档的历史，不会被回灌 prompt，
        # 不该让守卫报红——否则守卫永远红着，等于没有守卫。
        live = [item for item in actions if item["active"]]
        if live:
            print(f"\n  ⇒ --check：{len(live)} 条**仍在生效**的坏行，退出码 1（不写库）")
            return 1
        print(f"\n  ⇒ --check：{len(actions)} 条命中但都已停用（留档），退出码 0")
        return 0
    if not args.apply:
        print("\n（dry-run：没有写库。加 --apply 才执行，执行前会先写备份 JSON）")
        return 0

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    backup = ROOT / "data" / "backups" / f"memory-persona-cleanup-{stamp}.json"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_text(json.dumps({"actions": actions}, ensure_ascii=False, indent=2), "utf-8")
    print(f"\n备份已写：{backup.relative_to(ROOT)}")

    from app.memory.store import MemoryStore
    store = MemoryStore()
    rewritten = deactivated = failed = 0
    con = store._get_conn()
    for item in actions:
        try:
            if item["kind"] == "leak":
                # public API, not a hand-written UPDATE
                result = store.update_memory(int(item["id"]), character_id=CHARACTER,
                                             content=item["after"])
                if result is None:
                    failed += 1
                    print(f"  update_memory 返回 None: id={item['id']}")
                    continue
                # The stored embedding was derived from the OLD text; drop it so the
                # periodic backfill (ticker: backfill_embeddings) re-derives it. tags and
                # paraphrases describe the situation, not the word "AI", so they stay.
                con.execute("UPDATE memories SET embedding = NULL WHERE id = ? AND character_id = ?",
                            (item["id"], CHARACTER))
                rewritten += 1
            else:
                if not store.forget_memory(int(item["id"]), character_id=CHARACTER):
                    failed += 1
                    continue
                deactivated += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  失败 id={item['id']}: {type(exc).__name__}: {exc}")
    con.commit()
    print(f"改写 {rewritten} 条、停用 {deactivated} 条、失败 {failed} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
