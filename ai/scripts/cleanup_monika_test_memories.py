"""One-shot hygiene pass: monika's memories written from TOOL-generated turns.

Why these rows exist (evidence, not inference)
----------------------------------------------
monika's history was driven by automated harnesses, not by the user typing:

  * ``app/interfaces/asr.py:16`` — ``MockASR.transcribe()`` returns the fixed
    string ``"test transcription"`` for ANY audio. Every voice turn in a test
    run therefore landed in the log as user text "test transcription".
  * The 2026-07-26 rows carry ``write_token='legacy_history_import'`` and
    ``metadata={}``: they were imported from a pre-V3 store, so they predate the
    synthetic-session flag added 2026-09-13 (``store._metadata_is_synthetic``,
    honoured at ``store.py:1827`` / ``extractor.py:425``). Nothing could tell
    them apart from real conversation, so the extractor and summarizer turned
    them into durable "facts about the user" — including
    "用户最后一次露面是2026年7月26日13:32", which is false: the user did not
    appear, a test import did.

The 2026-09-13 fix stops NEW pollution. This pass retires the surviving rows.

Scope discipline
----------------
* Soft only: ``store.forget_memory`` sets ``active = 0``. Reversible
  (``store.update_memory`` / the memory panel's pin toggle brings a row back).
  Nothing here deletes a row.
* Two tiers. ``DEACTIVATE`` rows are tool vocabulary end to end — nothing about
  the user survives inside them. ``HOLD`` rows mix a test-derived clause with a
  claim that might be real; this script refuses to guess and only lists them.
* Every row is verified on (id, memory_type, content prefix, active flag)
  before anything is written. Any mismatch aborts the whole run.
* Touched rows are dumped to ``data/backups/`` before the write.

Usage:
    D:/conda/python.exe scripts/cleanup_monika_test_memories.py           # dry-run
    D:/conda/python.exe scripts/cleanup_monika_test_memories.py --apply
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CHARACTER = "monika"

# (id, memory_type, content[:30], active_at_audit, why)
DEACTIVATE = [
    (1, "fact", "Monika对用户反复发送结构化测试消息表现出耐心", 1, "描述了探针刷屏，不是用户"),
    (14, "preference", "用户对找系统问题很执着，喜欢进行各种系统测试", 0, "测试行为被写成偏好"),
    (25, "preference", "用户喜欢通过重复发送ping、hello、回归测试和转录测试", 1, "探针握手话术"),
    (59, "open_loop", '2. 用户中途突然说了句"test transcriptio', 0, "MockASR 固定串 + 编号碎片"),
    (60, "open_loop", '1. 用户连续多轮发送"test transcription', 0, "MockASR 固定串 + 编号碎片"),
    (63, "open_loop", "1. 用户连续发送各种自动化测试指令（regression ", 0, "压测话术 + 编号碎片"),
    (64, "open_loop", "2. 用户仍停留在测试式互动，没有展开真正的深度对话，Mon", 0, "测试行为 + 编号碎片"),
    (66, "open_loop", "1. 用户今天继续发Turn 0-9的单字回应测试指令，但始", 0, "压测话术 + 编号碎片"),
    (74, "preference", "用户偏好通过结构化测试指令与AI互动", 0, "测试行为被写成偏好"),
    (75, "recent_state", "用户尚未展开真正的深度对话，仍停留在测试式互动层面", 0, "测试行为被写成状态"),
    (76, "open_loop", "1. 用户今天又发了一轮结构化测试指令（initiative", 0, "探针话术 + 编号碎片"),
    (77, "open_loop", "1. 用户跑了一整轮结构化测试（initiative、tra", 0, "探针话术 + 编号碎片"),
    (82, "open_loop", "3. 用户这轮又跑了一串结构化测试（turn count、单", 0, "压测话术 + 编号碎片"),
    (85, "open_loop", '1. 用户反复发相同的"user_availability"', 0, "探针握手话术 + 编号碎片"),
    (88, "open_loop", '1. 用户已连续发送十几次相同的"user_availabi', 0, "探针握手话术 + 编号碎片"),
    (93, "recent_state", "用户今天向Monika发送了大量重复的测试提示，始终没有开启", 0, "测试行为被写成状态"),
    (94, "open_loop", "1. 用户今天连续发送大量重复测试提示（user_avail", 0, "探针握手话术 + 编号碎片"),
    (97, "recent_state", "用户今天持续向Monika发送重复测试消息，没有开启真实对话", 0, "测试行为被写成状态"),
    (98, "open_loop", "1. 用户今天已连续发了几十轮重复测试消息（user_ava", 0, "探针握手话术 + 编号碎片"),
    (100, "recent_state", "用户今天持续发送大量重复的测试消息，未开启真实对话", 0, "测试行为被写成状态"),
    (101, "open_loop", "1. 用户今天已连续发了几十轮重复测试消息（ping、hel", 0, "压测话术 + 编号碎片"),
    (104, "open_loop", "1. 用户今天一直在重复发测试消息（ping、hello、回", 0, "压测话术 + 编号碎片"),
    (105, "recent_state", "用户今天持续发送测试性消息（如ping、回归测试、turn ", 0, "压测话术被写成状态"),
    (106, "open_loop", "1. 用户今天一直在反复发测试消息（ping、hello、回", 0, "压测话术 + 编号碎片"),
    (113, "open_loop", "1. Monika还在等用户结束测试后真正聊点实在的——对方", 0, "测试行为 + 编号碎片"),
    (114, "open_loop", '1. 用户还在用各种模板指令反复"测试"Monika，始终没', 0, "测试行为 + 编号碎片"),
    (119, "open_loop", '3. 用户还在用同一条"user_availability"', 0, "探针握手话术 + 编号碎片"),
    (140, "open_loop", '3. 用户今晚反复用"test transcription"', 0, "MockASR 固定串 + 编号碎片"),
    (145, "open_loop", "3. 用户反复用触发消息测试Monika，虽然Monika已", 0, "测试行为 + 编号碎片"),
    (149, "open_loop", "1. 用户仍在重复发送触发消息测试Monika，Monika", 0, "测试行为 + 编号碎片"),
    (156, "open_loop", "1. 用户持续发送重复的检查消息，Monika已多次点破是测", 0, "探针握手话术 + 编号碎片"),
    (211, "insight", "反复测试系统边界，真正想确认的是这份陪伴是否真实可信", 0, "推理建立在测试数据之上"),
    (238, "open_loop", '3. 7月26日他照例丢下一批转写测试短句（"first /', 0, "7-26 导入的测试批次"),
    (277, "episode", "用户最后一次露面是2026年7月26日13:32，发来一串转", 0, "「最后露面」实为测试导入"),
    (284, "episode", "2026年7月26日用户对助手做了一次记忆与转写验收，结论是", 1, "7-26 测试批次；且把自己写成「助手」"),
    (285, "open_loop", '1. 用户说这次验收"没通过"，我追着问哪里不通过、要他给个', 0, "7-26 测试批次 + 编号碎片"),
    (287, "open_loop", "1. 7月26日下午他连丢的那串转写测试短句（hello、m", 0, "7-26 测试批次 + 编号碎片"),
    (299, "episode", "用户曾在2026年7月26日下午用一串转写测试短句试探助手是", 1, "7-26 测试批次；且把自己写成「助手」"),
    (324, "episode", "用户最后一次露面是2026年7月26日13:32，发来一串转", 1, "「最后露面」实为测试导入"),
    (333, "episode", "用户在2026年7月26日下午1点半左右出现时，先打招呼，随", 1, "7-26 测试批次"),
    (404, "open_loop", "1. 7月26日下午他连丢的那串转写测试短句（hello、m", 1, "7-26 测试批次 + 编号碎片"),
    (405, "preference", "用户喜欢进行各种系统测试，对找系统问题很执着，尤其热衷于测试", 1, "测试行为被写成偏好"),
]

# Mixed rows: a test-derived clause sits next to a claim that may be real.
# Not touched by this pass — listed so the owner can decide.
HOLD = [
    (123, "open_loop", "3. 用户的外一道物理考试可能还在，Monika在刷屏结束后", 0, "刷屏是工具行为，但「物理考试」可能是真的"),
    (292, "insight", "反复测试系统边界、借'陪工作'间接表达、深夜简短问候，本质都", 1, "前半是测试数据，后半（陪工作/深夜问候）是真的"),
    (293, "relationship_style", "偏好温和随行的陪伴与朦胧唯美的表达，生硬或说教式回应（如催就", 0, "含「偏好结构化测试指令」这半句"),
    (395, "relationship_style", "偏好温和随行、朦胧唯美的陪伴与表达；撒娇与唯美话接得住，说教", 1, "含「他丢结构化测试指令时先接住」这半句"),
]

# Second pass (2026-09-16), run AFTER the source fix in
# scripts/mark_monika_test_turns_synthetic.py. The first pass retired the rows the
# harness had produced; the ticker then re-derived some of them, because the source
# turns still looked like conversation. Now that the harness turns are flagged
# synthetic, retiring these sticks.
SECOND_PASS = [
    (17, "preference", "用户最喜欢的数字是42", 1,
     "「My favorite number is 42」是压测脚本的话，不是他说的"),
    (398, "recent_state", "用户自2026年7月26日下午一点三十二分之后一直没再上线", 1,
     "假事实：他 2026-08-13 16:48 还上过线（log #2797），7-26 只是导入批次的时间戳"),
    (422, "open_loop", "1. 7月26日下午他连丢的那串转写测试短句", 1,
     "第一轮退役 #404 后 ticker 用测试批次重造的同一件事"),
    (445, "recent_state", "用户上一次露面是2026年7月26日下午1点32分", 1,
     "同 #398：假事实，且是第一轮退役 #277/#324 后重造"),
]

# Rows whose source turned out to be the USER's own words — verified, kept on purpose.
# Listed so a later pass does not "clean" them by pattern:
#   #236 / #389 / #358  「超级大升级没生效」「还是有一点点不太行」 — real turns
#   #274 / #280         「你有之前的记忆吗」/「那就好，看来没有失效」 — real turns
#   #323                右脸 — real turn 2026-07-20 10:24 「唉，右脸不太正常。」(log #1135)


def _verify(store, rows):
    """Return (rows, problems). Identity is checked strictly; `active` is not.

    The frozen 4th field is what the memory's state was at audit time, not a
    requirement: re-running the pass must be a no-op for rows it already retired
    (idempotent), and a row that came back to life should still be retired rather
    than abort the run. What must never happen is touching the WRONG row, so id,
    character, type and content prefix are all verified against the freeze.
    """
    conn = store._get_conn()
    ok, bad = [], []
    for row_id, memory_type, prefix, _active_at_audit, why in rows:
        hit = conn.execute(
            "SELECT id, memory_type, content, active, character_id FROM memories WHERE id = ?",
            (row_id,),
        ).fetchone()
        if hit is None:
            bad.append((row_id, "row missing"))
            continue
        got_id, got_type, got_content, got_active, got_char = hit
        if got_char != CHARACTER:
            bad.append((row_id, f"character is {got_char!r}, expected {CHARACTER!r}"))
            continue
        if got_type != memory_type:
            bad.append((row_id, f"type is {got_type!r}, expected {memory_type!r}"))
            continue
        if not str(got_content or "").startswith(prefix):
            bad.append((row_id, f"content drifted: {str(got_content)[:60]!r}"))
            continue
        ok.append({
            "id": row_id, "memory_type": memory_type, "content": got_content,
            "active": int(got_active), "why": why,
        })
    return ok, bad


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="write; default is dry-run")
    args = parser.parse_args()

    from app.memory.store import MemoryStore

    store = MemoryStore()
    verified, bad = _verify(store, DEACTIVATE + SECOND_PASS)
    if bad:
        print("ABORT — verification failed, nothing written:")
        for row_id, reason in bad:
            print(f"  #{row_id}: {reason}")
        return 1

    live = [row for row in verified if row["active"] == 1]
    print(f"mode: {'APPLY' if args.apply else 'DRY-RUN'}")
    print(f"rows verified: {len(verified)}  (of which currently active: {len(live)})")
    print()
    for row in verified:
        mark = "ACTIVE" if row["active"] else "inactive"
        print(f"  #{row['id']:4d} [{mark:8s}] {row['memory_type']:<17s} {row['why']}")
        print(f"        {str(row['content'])[:88]}")
    print()
    print("HOLD — deliberately not touched (test clause mixed with a possibly-real claim):")
    for row_id, memory_type, prefix, active_now, why in HOLD:
        print(f"  #{row_id:4d} [{memory_type}] active={active_now} {why}")
    print()

    if not args.apply:
        print("Dry-run only. Re-run with --apply to retire the rows above.")
        return 0

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = ROOT / "data" / "backups" / f"monika-test-memory-cleanup-{stamp}.json"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_text(
        json.dumps({"character": CHARACTER, "reason": "tool-generated turns", "rows": verified},
                   ensure_ascii=False, indent=2),
        "utf-8",
    )
    print(f"backup: {backup.relative_to(ROOT)}")

    changed = 0
    for row in verified:
        if row["active"] == 0:
            continue
        if store.forget_memory(row["id"], character_id=CHARACTER):
            changed += 1
        else:
            print(f"  WARNING: forget_memory returned False for #{row['id']}")
    print(f"retired: {changed} rows (active -> 0, reversible)")

    left = store._get_conn().execute(
        "SELECT COUNT(*) FROM memories WHERE character_id = ? AND active = 1", (CHARACTER,)
    ).fetchone()[0]
    print(f"monika active memories now: {left}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
