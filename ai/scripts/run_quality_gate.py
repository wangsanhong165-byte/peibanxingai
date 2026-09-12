"""One command: replay the fixed scenarios, judge the replies, assert the gate.

  python scripts/run_quality_gate.py

Exit code 0 = passed, 1 = failed. Artifacts land in .tmp/quality-gate/:
  replay.jsonl          one record per scenario (reply, segments, per-step ms,
                        warnings, error, measured persona score + judge reason)
  replay_metrics.json   the aggregated metrics the gate reads

Why this exists: `replay_scenarios.py` + `assert_quality_gate.py` were both in
the tree but wired to nothing and not even runnable directly (missing sys.path
bootstrap), which is how a repo accumulates "optimised a lot, never really
tested". This is the single entry point.

Environment: needs the live LLM (and the TTS service for tts_first_clip timings).
MEMORY_DB_PATH is expected to point at a SANDBOX copy so a replay cannot touch the
live corpus — pass --sandbox-db to have this script make that copy for you.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / ".tmp" / "quality-gate"
SCENARIOS = BASE / "tests" / "scenarios" / "runtime_v3_core.yaml"


def sandbox(source: Path, target: Path) -> Path:
    """WAL-consistent copy (a plain file copy misses the -wal contents)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    src = sqlite3.connect(str(source))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", default=str(SCENARIOS))
    parser.add_argument("--live-db", action="store_true",
                        help="replay against the LIVE memory DB (default: a sandbox copy)")
    parser.add_argument("--no-judge", action="store_true",
                        help="skip the rubric judge (the gate will then fail on "
                             "persona_score_not_measured unless allowed)")
    parser.add_argument("--allow-declared-persona", action="store_true")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BASE)

    if args.live_db:
        print("[warn] replaying against the LIVE memory DB — it will be written to")
    else:
        db = sandbox(BASE / "data" / "memory" / "memory.db", OUT / "sandbox.db")
        env["MEMORY_DB_PATH"] = str(db)
        print(f"sandbox memory DB: {db}")

    replay_cmd = [sys.executable, str(BASE / "scripts" / "replay_scenarios.py"),
                  "--scenarios", args.scenarios,
                  "--output", str(OUT / "replay.jsonl"),
                  "--metrics", str(OUT / "replay_metrics.json")]
    if not args.no_judge:
        replay_cmd.append("--judge")
    print("$ " + " ".join(replay_cmd))
    replay = subprocess.run(replay_cmd, cwd=str(BASE), env=env)
    if replay.returncode != 0:
        print("replay failed", file=sys.stderr)
        return replay.returncode

    gate_cmd = [sys.executable, str(BASE / "scripts" / "assert_quality_gate.py"),
                "--metrics", str(OUT / "replay_metrics.json")]
    if args.allow_declared_persona:
        gate_cmd.append("--allow-declared-persona")
    print("$ " + " ".join(gate_cmd))
    return subprocess.run(gate_cmd, cwd=str(BASE), env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
