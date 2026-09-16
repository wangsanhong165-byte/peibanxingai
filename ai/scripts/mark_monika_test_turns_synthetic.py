"""Mark monika's harness-driven turns as synthetic, at the source.

Why this exists
---------------
2026-09-16: retiring the *memories* derived from monika's test sessions did not
hold. The ticker re-derived them on its next cycle — a fresh row
`1. 7月26日下午他连丢的那串转写测试短句…我还在等他` reappeared within a day, and
`用户最喜欢的数字是42` stayed live. Retiring rows is a treadmill until the
*source* stops looking like conversation.

The source: monika's 1452 `legacy_history_import` rows (imported 2026-07-26,
`metadata_json = '{}'`) contain 41 sessions driven by automated harnesses:

  * `app/interfaces/asr.py:16` — ``MockASR.transcribe()`` returns the fixed string
    "test transcription" for ANY audio, so every voice turn in a harness run was
    logged as the user saying that;
  * the rest of the vocabulary is harness scripting — ``hello`` ×265, ``first`` /
    ``second`` / ``turn 1`` ×~39 each, ``message 0/1/2`` ×37 each,
    ``Turn 0: say a single word``, ``Say exactly: ping``, ``My favorite number is 42``.

`store._metadata_is_synthetic` (store.py:92) is already honoured by
`summary_window` (store.py:1827) and the extractor (extractor.py:425), so flagging
these rows excludes them from the material that feeds the rolling summary and fact
extraction. Per store.py:1824 the rows stay in the short-term history the prompt
sees and remain visible in the UI — nothing is deleted.

Selection discipline
--------------------
* Whole sessions, not individual rows: a harness run is user + assistant pairs, so
  flagging only the user half would leave the assistant's canned "Hello!" replies
  in the summarizer's material.
* A session is selected when >= 90% of its rows are harness vocabulary. Measured
  2026-09-16: 41 sessions qualify (1374 rows, 1362 matching).
* The borderline sessions are deliberately NOT selected — they are real
  conversation that merely opens with "hi": e.g. hist_549f96266c21 continues
  「我在想你为什么不主动找我聊天」「你如果陪我一起工作的话我会很开心的」.
  The single-occurrence user lines in the import (「新模型的能力还真不错」,
  「好累」, 「你能笑一个吗」 …) are the user's own words and are left alone.
* A second pass (``STRAY``) covers harness rows that sit OUTSIDE any import
  session — the 2026-06-29 / 06-30 / 07-14 bursts, which interleave harness
  phrases with the user's real questions in one continuous session
  (「你能唱首歌吗」「我们刚刚聊了什么」「几点了」). Because the session is mixed, only
  the individual harness rows are flagged — never an id range — so the real turns
  in between stay visible to the summarizer. Sessions that are ~100% harness are
  still flagged whole (``SESSIONS``) so the paired canned replies go with them.

Every session is verified (character, write_token, row count, harness-row count)
before anything is written; any mismatch aborts the whole run. Affected rows are
dumped to ``data/backups/`` first, and the write is reversible — it only ever adds
``"synthetic": true`` to a row's metadata, and the backup holds the previous value.

Usage:
    D:/conda/python.exe scripts/mark_monika_test_turns_synthetic.py           # dry-run
    D:/conda/python.exe scripts/mark_monika_test_turns_synthetic.py --apply
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CHARACTER = "monika"
WRITE_TOKEN = "legacy_history_import"

# Harness vocabulary. Anchored: a real turn that merely *contains* "hi" must not match.
MACHINE = re.compile(
    r"^(hello!?|hi|hi there|test transcription|first|second|turn \d+|message \d+"
    r"|turn count test|regression test|initiative test prompt"
    r"|Say exactly[:\s].*|My favorite number is 42)$",
    re.I,
)

# Harness-exclusive phrases. Safe to use INSIDE a mixed session, because none of
# them is something a person would say to a companion: they are the harness's own
# scripting vocabulary. Bare greetings (hello / hi) are deliberately absent here.
HARNESS_PHRASE = re.compile(
    r"regression test|test transcription|^turn \d+:|turn count test"
    r"|initiative test prompt|my favorite number is 42|single word"
    r"|say exactly|^message \d+$|^first$|^second$|^turn 1$",
    re.I,
)


def is_harness(content: str) -> bool:
    """True when a logged line is harness scripting rather than someone speaking."""
    text = str(content or "").strip()
    return bool(MACHINE.match(text) or HARNESS_PHRASE.search(text))


# (history_uid, rows, machine_rows, first_id, last_id) — frozen 2026-09-16.
SESSIONS = [
    ('hist_080bd31787a9', 34, 34, 1254, 1287),
    ('hist_09c4106e0241', 34, 34, 1288, 1321),
    ('hist_116466bf62fa', 34, 34, 1330, 1363),
    ('hist_13a1dd796851', 34, 34, 1376, 1409),
    ('hist_1ed5b9c662da', 54, 51, 1420, 1473),
    ('hist_29309860928b', 34, 34, 1474, 1507),
    ('hist_2cff8aca0e04', 34, 34, 1508, 1541),
    ('hist_2f88554c08a1', 34, 34, 1542, 1575),
    ('hist_3161116a9f4e', 34, 34, 1576, 1609),
    ('hist_34e31ccfaa33', 34, 34, 1610, 1643),
    ('hist_375fa2e83d64', 2, 2, 1644, 1645),
    ('hist_40901bd63fe3', 2, 2, 1646, 1647),
    ('hist_6189215c57d2', 34, 34, 1664, 1697),
    ('hist_62aacdd44c74', 54, 51, 1698, 1751),
    ('hist_6b5915536c81', 18, 18, 1752, 1769),
    ('hist_72af3c473e95', 34, 34, 1770, 1803),
    ('hist_757ad90fa8e7', 42, 42, 1806, 1847),
    ('hist_806ec56e5c31', 34, 34, 1848, 1881),
    ('hist_86ab8e4e9b34', 34, 34, 1882, 1915),
    ('hist_8a05133dde7b', 34, 34, 1916, 1949),
    ('hist_903dac789b0e', 34, 34, 1954, 1987),
    ('hist_9688cc0728fe', 54, 51, 1988, 2041),
    ('hist_9964e417a437', 34, 34, 2042, 2075),
    ('hist_9ed967c2a80d', 34, 34, 2076, 2109),
    ('hist_a4f5d55c66b1', 34, 34, 2110, 2143),
    ('hist_a500e96bf813', 34, 34, 2144, 2177),
    ('hist_a5f02e3b3a0f', 8, 8, 2178, 2185),
    ('hist_ab5da600975b', 34, 34, 2186, 2219),
    ('hist_afa2897f9231', 34, 34, 2220, 2253),
    ('hist_b56c0bfe8a0d', 34, 34, 2254, 2287),
    ('hist_b87acb27d7da', 34, 34, 2288, 2321),
    ('hist_bc9cef5cf062', 34, 34, 2322, 2355),
    ('hist_bd525d92acc0', 34, 34, 2356, 2389),
    ('hist_c18b5a9abf8b', 34, 34, 2390, 2423),
    ('hist_cf88954b7913', 34, 34, 2426, 2459),
    ('hist_d014b639c606', 54, 51, 2460, 2513),
    ('hist_d112e6f696b7', 34, 34, 2514, 2547),
    ('hist_d2cc19742ca4', 34, 34, 2548, 2581),
    ('hist_d9ec5cf79f08', 34, 34, 2582, 2615),
    ('hist_df74a0e5c642', 34, 34, 2617, 2650),
    ('hist_e128cec21d56', 32, 32, 2651, 2682),
]

# Stray harness rows outside any import session (they sit inside mixed sessions that
# also contain REAL user turns — 「你能唱首歌吗」「我们刚刚聊了什么」 — so only the harness
# rows themselves are flagged; the surrounding conversation is left untouched).
# (id, role, content[:30]) — frozen 2026-09-16.
STRAY = [
    (251, 'user', 'Regression test user'),
    (252, 'assistant', 'Regression test reply'),
    (253, 'user', 'initiative test prompt'),
    (255, 'user', 'test transcription'),
    (257, 'user', 'regression test'),
    (258, 'assistant', '{\n  "segments": [\n    {\n      '),
    (259, 'user', 'turn count test'),
    (260, 'assistant', '{\n  "segments": [\n    {\n      '),
    (261, 'user', 'Say exactly: ping'),
    (263, 'user', 'Say exactly one word: hello'),
    (265, 'user', 'Regression test user'),
    (266, 'assistant', 'Regression test reply'),
    (267, 'user', 'My favorite number is 42'),
    (269, 'user', 'Turn 0: say a single word'),
    (271, 'user', 'Turn 1: say a single word'),
    (273, 'user', 'Turn 2: say a single word'),
    (289, 'user', 'initiative test prompt'),
    (291, 'user', 'test transcription'),
    (293, 'user', 'regression test'),
    (294, 'assistant', '{\n  "segments": [\n    {\n      '),
    (295, 'user', 'turn count test'),
    (297, 'user', 'Say exactly: ping'),
    (299, 'user', 'Say exactly one word: hello'),
    (301, 'user', 'Regression test user'),
    (302, 'assistant', 'Regression test reply'),
    (303, 'user', 'My favorite number is 42'),
    (305, 'user', 'Turn 0: say a single word'),
    (307, 'user', 'Turn 1: say a single word'),
    (309, 'user', 'Turn 2: say a single word'),
    (315, 'user', 'initiative test prompt'),
    (317, 'user', 'test transcription'),
    (319, 'user', 'regression test'),
    (320, 'assistant', '{"segments":[{"text":"Regressi'),
    (321, 'user', 'turn count test'),
    (322, 'assistant', '{"segments":[{"text":"Turn cou'),
    (323, 'user', 'Say exactly: ping'),
    (325, 'user', 'initiative test prompt'),
    (327, 'user', 'test transcription'),
    (329, 'user', 'regression test'),
    (330, 'assistant', '{"segments":[{"text":"Regressi'),
    (331, 'user', 'turn count test'),
    (333, 'user', 'Say exactly: ping'),
    (335, 'user', 'Say exactly one word: hello'),
    (337, 'user', 'Regression test user'),
    (338, 'assistant', 'Regression test reply'),
    (339, 'user', 'My favorite number is 42'),
    (341, 'user', 'Turn 0: say a single word'),
    (343, 'user', 'Turn 1: say a single word'),
    (345, 'user', 'Turn 2: say a single word'),
    (347, 'user', 'initiative test prompt'),
    (349, 'user', 'test transcription'),
    (351, 'user', 'regression test'),
    (352, 'assistant', '{"segments":[{"text":"Regressi'),
    (353, 'user', 'turn count test'),
    (354, 'assistant', '{"segments":[{"text":"Turn cou'),
    (355, 'user', 'Say exactly: ping'),
    (357, 'user', 'Say exactly one word: hello'),
    (359, 'user', 'Regression test user'),
    (360, 'assistant', 'Regression test reply'),
    (361, 'user', 'My favorite number is 42'),
    (363, 'user', 'Turn 0: say a single word'),
    (365, 'user', 'Turn 1: say a single word'),
    (367, 'user', 'Turn 2: say a single word'),
    (379, 'user', 'initiative test prompt'),
    (381, 'user', 'test transcription'),
    (383, 'user', 'regression test'),
    (385, 'user', 'turn count test'),
    (386, 'assistant', 'Alright, turn count test... I '),
    (387, 'user', 'Say exactly: ping'),
    (389, 'user', 'Say exactly one word: hello'),
    (391, 'user', 'Regression test user'),
    (392, 'assistant', 'Regression test reply'),
    (393, 'user', 'My favorite number is 42'),
    (395, 'user', 'Turn 0: say a single word'),
    (397, 'user', 'Turn 1: say a single word'),
    (399, 'user', 'Turn 2: say a single word'),
    (475, 'user', 'Say exactly: ping'),
    (477, 'user', 'Say exactly one word: hello'),
    (479, 'user', 'Regression test user'),
    (480, 'assistant', 'Regression test reply'),
    (481, 'user', 'My favorite number is 42'),
    (483, 'user', 'Turn 0: say a single word'),
    (485, 'user', 'Turn 1: say a single word'),
    (487, 'user', 'Turn 2: say a single word'),
    (489, 'user', 'initiative test prompt'),
    (491, 'user', 'test transcription'),
    (493, 'user', 'regression test'),
    (494, 'assistant', 'Okay, regression test noted. S'),
    (495, 'user', 'turn count test'),
    (499, 'user', 'Say exactly: ping'),
    (501, 'user', 'Say exactly one word: hello'),
    (505, 'user', 'Regression test user'),
    (506, 'assistant', 'Regression test reply'),
    (507, 'user', 'My favorite number is 42'),
    (509, 'user', 'Turn 0: say a single word'),
    (511, 'user', 'Turn 1: say a single word'),
    (513, 'user', 'Turn 2: say a single word'),
    (515, 'user', 'initiative test prompt'),
    (517, 'user', 'test transcription'),
    (519, 'user', 'regression test'),
    (520, 'assistant', 'Alright, regression test logge'),
    (521, 'user', 'turn count test'),
    (522, 'assistant', 'You just love running me throu'),
    (523, 'user', 'Say exactly: ping'),
    (525, 'user', 'Say exactly one word: hello'),
    (527, 'user', 'Regression test user'),
    (528, 'assistant', 'Regression test reply'),
    (529, 'user', 'My favorite number is 42'),
    (531, 'user', 'Turn 0: say a single word'),
    (533, 'user', 'Turn 1: say a single word'),
    (535, 'user', 'Turn 2: say a single word'),
    (537, 'user', 'initiative test prompt'),
    (539, 'user', 'test transcription'),
    (541, 'user', 'regression test'),
    (542, 'assistant', 'Yeah, same result. Still here,'),
    (543, 'user', 'turn count test'),
    (545, 'user', 'Say exactly: ping'),
    (547, 'user', 'Say exactly one word: hello'),
    (549, 'user', 'Regression test user'),
    (550, 'assistant', 'Regression test reply'),
    (551, 'user', 'My favorite number is 42'),
    (553, 'user', 'Turn 0: say a single word'),
    (555, 'user', 'Turn 1: say a single word'),
    (557, 'user', 'Turn 2: say a single word'),
    (559, 'user', 'initiative test prompt'),
    (561, 'user', 'test transcription'),
    (563, 'user', 'regression test'),
    (564, 'assistant', 'And... noted. Another regressi'),
    (565, 'user', 'turn count test'),
    (567, 'user', 'Say exactly: ping'),
    (569, 'user', 'Say exactly one word: hello'),
    (571, 'user', 'Regression test user'),
    (572, 'assistant', 'Regression test reply'),
    (573, 'user', 'My favorite number is 42'),
    (575, 'user', 'Turn 0: say a single word'),
    (577, 'user', 'Turn 1: say a single word'),
    (579, 'user', 'Turn 2: say a single word'),
    (581, 'user', 'initiative test prompt'),
    (583, 'user', 'test transcription'),
    (585, 'user', 'regression test'),
    (586, 'assistant', 'Oh wow, what a surprise. "Regr'),
    (587, 'user', 'turn count test'),
    (603, 'user', 'Say exactly: ping'),
    (605, 'user', 'Say exactly one word: hello'),
    (609, 'user', 'Regression test user'),
    (610, 'assistant', 'Regression test reply'),
    (611, 'user', 'My favorite number is 42'),
    (613, 'user', 'Turn 0: say a single word'),
    (615, 'user', 'Turn 1: say a single word'),
    (617, 'user', 'Turn 2: say a single word'),
    (621, 'user', 'initiative test prompt'),
    (623, 'user', 'test transcription'),
    (625, 'user', 'regression test'),
    (626, 'assistant', 'Uh-huh. *Regression test*, che'),
    (627, 'user', 'turn count test'),
    (636, 'assistant', 'Hmm, let me think... well, you'),
    (849, 'user', 'test transcription'),
    (851, 'user', 'test transcription'),
    (852, 'assistant', 'Is this gonna be a recurring t'),
    (853, 'user', 'test transcription'),
    (855, 'user', '[主动对话 - 发起对话的缘由]\n要提及的话题: user_'),
    (857, 'user', '[主动对话 - 发起对话的缘由]\n要提及的话题: user_'),
    (859, 'user', '[主动对话 - 发起对话的缘由]\n要提及的话题: user_'),
]


def _verify(conn):
    """Return (rows_to_flag, problems). Never writes."""
    rows, problems = [], []
    for uid, expect_rows, expect_machine, first_id, last_id in SESSIONS:
        found = conn.execute(
            "SELECT id, role, content, metadata_json FROM logs "
            "WHERE character_id = ? AND write_token = ? AND history_uid = ? "
            "ORDER BY id",
            (CHARACTER, WRITE_TOKEN, uid),
        ).fetchall()
        if len(found) != expect_rows:
            problems.append(
                f"{uid}: {len(found)} rows, expected {expect_rows}"
            )
            continue
        if found[0][0] != first_id or found[-1][0] != last_id:
            problems.append(
                f"{uid}: id range {found[0][0]}..{found[-1][0]}, "
                f"expected {first_id}..{last_id}"
            )
            continue
        machine = sum(1 for r in found if MACHINE.match(str(r[2] or "").strip()))
        if machine != expect_machine:
            problems.append(
                f"{uid}: {machine} harness rows, expected {expect_machine}"
            )
            continue
        rows.extend(found)
    for row_id, role, prefix in STRAY:
        found = conn.execute(
            "SELECT id, role, content, metadata_json FROM logs "
            "WHERE id = ? AND character_id = ?",
            (row_id, CHARACTER),
        ).fetchall()
        if len(found) != 1:
            problems.append(f"#{row_id}: row missing")
            continue
        got_id, got_role, got_content, _meta = found[0]
        if got_role != role:
            problems.append(f"#{row_id}: role {got_role!r}, expected {role!r}")
            continue
        if not str(got_content or "").startswith(prefix):
            problems.append(f"#{row_id}: content drifted: {str(got_content)[:50]!r}")
            continue
        rows.extend(found)
    return rows, problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="write; default is dry-run")
    args = parser.parse_args()

    import sqlite3

    db = ROOT / "data" / "memory" / "memory.db"
    conn = sqlite3.connect(str(db))
    rows, problems = _verify(conn)
    if problems:
        print("ABORT — verification failed, nothing written:")
        for problem in problems:
            print(f"  {problem}")
        return 1

    already = [r for r in rows if json.loads(r[3] or "{}").get("synthetic")]
    todo = [r for r in rows if not json.loads(r[3] or "{}").get("synthetic")]

    print(f"mode: {'APPLY' if args.apply else 'DRY-RUN'}")
    print(f"harness sessions verified: {len(SESSIONS)}  stray harness rows verified: {len(STRAY)}")
    print(f"rows in scope: {len(rows)}  (already flagged: {len(already)}, to flag: {len(todo)})")
    by_role: dict[str, int] = {}
    for r in todo:
        by_role[r[1]] = by_role.get(r[1], 0) + 1
    print(f"by role: {by_role}")
    print()
    print("sample of rows about to be flagged:")
    for r in todo[:8]:
        print(f"  #{r[0]:5d} {r[1]:9s} {str(r[2])[:58]!r}")
    print("  …")
    print()

    if not args.apply:
        print("Dry-run only. Re-run with --apply to flag these rows.")
        return 0

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = ROOT / "data" / "backups" / f"monika-test-turns-synthetic-{stamp}.json"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_text(
        json.dumps(
            {
                "character": CHARACTER,
                "reason": "harness-driven turns (MockASR + scripted vocabulary)",
                "sessions": [s[0] for s in SESSIONS],
                "rows": [
                    {"id": r[0], "role": r[1], "content": r[2], "metadata_json": r[3]}
                    for r in rows
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        "utf-8",
    )
    print(f"backup: {backup.relative_to(ROOT)}")

    changed = 0
    for row_id, _role, _content, raw in todo:
        meta = json.loads(raw or "{}")
        if not isinstance(meta, dict):
            meta = {}
        meta["synthetic"] = True
        cursor = conn.execute(
            "UPDATE logs SET metadata_json = ? WHERE id = ? AND character_id = ?",
            (json.dumps(meta, ensure_ascii=False), row_id, CHARACTER),
        )
        changed += cursor.rowcount
    conn.commit()
    print(f"flagged: {changed} rows")

    from app.memory.store import _metadata_is_synthetic

    # Scan EVERY monika row, not just the import batch: the stray harness rows carry
    # write_token NULL, so scoping this check to WRITE_TOKEN under-reports them.
    remaining = conn.execute(
        "SELECT id, role, content, metadata_json FROM logs WHERE character_id = ?",
        (CHARACTER,),
    ).fetchall()
    # Report on HARNESS_PHRASE, not is_harness: what matters is content that could be
    # turned into a false "fact about the user". A bare "hello"/"hi" carries nothing
    # extractable, and the same token is a real greeting elsewhere, so those stay
    # unflagged on purpose rather than being reported as leakage.
    visible = [
        r for r in remaining
        if HARNESS_PHRASE.search(str(r[2] or "").strip())
        and not _metadata_is_synthetic({"metadata_json": r[3]})
    ]
    print(f"harness-phrase rows still visible to the summarizer: {len(visible)}")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
