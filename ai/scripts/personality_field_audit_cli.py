"""Field-level audit over the PRODUCTION traces, split by protocol era (read-only).

Added to the findings after the 2026-09-13 broad probe: the same auditors used on 67
scripted turns, applied to ~270 real turns, and split at the 2026-09-05 protocol
slimming because `naturalVAD` stopped being an LLM output then — the eight
sign-mismatches it finds are all from before that cut, and the current era is clean.

Run:
    python scripts/personality_field_audit.py            # both eras
    python scripts/personality_field_audit.py --era now  # current protocol only
"""
from __future__ import annotations

import argparse
import collections
import json
import pathlib
import sqlite3
import sys
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import personality_field_audit as audit  # noqa: E402  (same directory)

# naturalVAD stopped being an LLM field on 2026-09-05 (character_intent.py:35), so
# turns before this carry a VAD the model chose itself and need not match the emotion.
PROTOCOL_CUT = datetime(2026, 9, 5, tzinfo=timezone.utc).timestamp()


def sweep(rows: list[sqlite3.Row], *, capabilities: dict, lo: float, hi: float) -> dict:
    failures: collections.Counter = collections.Counter()
    examples: dict[str, str] = {}
    emotions: collections.Counter = collections.Counter()
    turns = 0
    for row in rows:
        if not (lo <= row["created_at"] < hi):
            continue
        detail = json.loads(row["detail_json"])
        if not ((detail.get("response") or {}).get("segments") or []):
            continue
        performance = detail.get("performance") or {}
        if not performance:
            continue
        turns += 1
        emotions[str(performance.get("emotion"))] += 1
        reply = str((detail.get("response") or {}).get("text") or "")
        for finding in audit.audit_turn(performance, capabilities=capabilities, text=reply):
            if not finding.ok:
                key = f"{finding.field}:{finding.kind}"
                failures[key] += 1
                examples.setdefault(key, finding.detail[:120])
    return {"turns": turns, "failures": dict(failures), "examples": examples,
            "emotions": dict(emotions.most_common(8))}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(ROOT / "data" / "runtime" / "turns.db"))
    parser.add_argument("--era", choices=("all", "now"), default="all")
    args = parser.parse_args()

    capabilities = audit.model_capabilities()
    print(f"模型 {capabilities['model']}：{len(capabilities['emotions'])} 情绪 / "
          f"{len(capabilities['behaviors'])} 行为")
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT created_at, detail_json FROM turn_traces ORDER BY created_at").fetchall()
    con.close()

    eras = [("旧时代(<09-05), 含 LLM 自报 VAD", 0.0, PROTOCOL_CUT),
            ("当前时代(>=09-05)", PROTOCOL_CUT, float("inf"))]
    if args.era == "now":
        eras = eras[1:]
    for label, lo, hi in eras:
        result = sweep(rows, capabilities=capabilities, lo=lo, hi=hi)
        total = sum(result["failures"].values())
        print(f"\n=== {label}: {result['turns']} 轮，字段问题 {total} 项 ===")
        for key, count in sorted(result["failures"].items(), key=lambda kv: -kv[1]):
            print(f"  {count:4d}  {key}")
            print(f"        例: {result['examples'][key]}")
        if not total:
            print("  （跨字段一致性全过）")
        hist = result["emotions"]
        if hist and result["turns"]:
            top = list(hist.items())[:4]
            covered = 100 * sum(v for _k, v in top) / result["turns"]
            print(f"  情绪 top4: {top}  → 占 {covered:.1f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
