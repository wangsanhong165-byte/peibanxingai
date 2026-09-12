"""Freeze a small, stable regression corpus for the personality detectors.

Why (handoff §4 step 3): an evaluation needs FROZEN inputs. My first A/B pulled
turns straight out of `turns.db`, so it could not be re-run later — the window had
moved. This writes a committed corpus instead: for every mechanical check, the
first and last real turn that tripped it, plus a few clean turns as controls.

It freezes the DETECTOR's behaviour, not the model's: the fixture says "this exact
turn tripped this check on 2026-09-12". If a later change makes the detector stop
firing there, that is a real signal (either the detector regressed or the check was
wrong), and `personality_fixture_run.py` fails.

Usage:
    python scripts/personality_fixture_freeze.py --limit 500
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sqlite3
import sys
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import personality_checks  # noqa: E402

FIXTURE_DIR = ROOT / "tests" / "fixtures" / "personality"
MAX_PER_CHECK = 2
REPLY_CHARS = 400


def _load_turns(db: pathlib.Path, limit: int) -> list[dict]:
    con = sqlite3.connect(str(db))
    con.row_factory = sqlite3.Row
    rows = []
    for row in con.execute(
        "SELECT turn_id, created_at, phase, origin, detail_json FROM turn_traces "
        "ORDER BY created_at ASC LIMIT ?", (limit,)
    ):
        try:
            detail = json.loads(row["detail_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        rows.append({
            "turn_id": row["turn_id"], "created_at": row["created_at"],
            "phase": row["phase"], "origin": row["origin"], "detail": detail,
        })
    con.close()
    return rows


def _freeze(row: dict, expects: str | None, context: dict | None = None) -> dict:
    """Keep only what the checks read, so fixtures stay small and reviewable.

    `context` carries the neighbouring replies that context-dependent checks need
    (`verbatim_repeat`, `self_near_repeat`). Without it those fixtures cannot be
    replayed standalone and just fail the runner — which is how this was found.
    """
    detail = row["detail"]
    performance = detail.get("performance") or {}
    return {
        "_fixture": {
            "frozenFrom": "data/runtime/turns.db",
            "turnId": row["turn_id"],
            "phase": row["phase"],
            "origin": row["origin"],
            "createdAt": row["created_at"],
            "expects": expects,  # the check this turn must still trip (None = clean control)
            "context": context or {},
        },
        "input": {
            "text": ((detail.get("input") or {}).get("text") or "")[:300],
            "inputMode": (detail.get("input") or {}).get("inputMode"),
            "visual": {"hasVisionInput": bool(((detail.get("input") or {}).get("visual") or {}).get("hasVisionInput"))},
        },
        "response": {
            "text": ((detail.get("response") or {}).get("text") or "")[:REPLY_CHARS],
            "segments": [
                {k: s.get(k) for k in ("text", "emotion", "behavior", "attention", "energy", "intensity", "contextTags")}
                for s in ((detail.get("response") or {}).get("segments") or [])
                if isinstance(s, dict)
            ][:6],
        },
        "performance": {
            k: performance.get(k)
            for k in ("emotion", "leak", "behavior", "attention", "energy", "intensity", "contextTags")
        },
        "memory": {
            # A LIST, not a count: `check_capability_overclaim` does len(retrieved).
            # Freezing it as an int made the fixture crash the detector — freeze
            # exactly the shape the checks read.
            "retrieved": [
                str((item or {}).get("content") if isinstance(item, dict) else item)[:60]
                for item in (((detail.get("memory") or {}).get("retrieved")) or [])
            ][:3]
        },
        "tools": details_tools(detail),
        "warnings": [str(w)[:80] for w in (detail.get("warnings") or [])][:6],
    }


def details_tools(detail: dict) -> dict:
    """Same reason as memory: the detector reads `.calls` for truthiness."""
    tools = detail.get("tools") or {}
    calls = tools.get("calls") if isinstance(tools, dict) else None
    if isinstance(calls, list):
        return {"calls": [str(c)[:60] for c in calls][:3]}
    if isinstance(tools, dict) and tools:
        return {"calls": ["<tool-activity>"]}
    return {"calls": []}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(ROOT / "data" / "runtime" / "turns.db"))
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()

    rows = _load_turns(pathlib.Path(args.db), args.limit)
    per_check: dict[str, list[dict]] = {}
    clean: list[dict] = []
    window: list[str] = []          # rolling replies, so each pick keeps its context
    contexts: dict[str, dict] = {}  # turnId -> {previousReply, recentReplies}
    for row in rows:
        segments = (row["detail"].get("response") or {}).get("segments") or []
        if not segments:
            continue
        context = {"previousReply": window[-1] if window else "",
                   "recentReplies": list(window[-3:])}
        contexts[str(row["turn_id"])] = context
        findings = personality_checks.run_checks(
            row["detail"], previous_reply=context["previousReply"],
            recent_replies=tuple(context["recentReplies"]),
        )
        if not findings and len(clean) < 4:
            clean.append(row)
        for finding in findings:
            per_check.setdefault(finding.check, []).append(row)
        reply = str((row["detail"].get("response") or {}).get("text") or "").strip()
        if reply:
            window.append(reply)
            window = window[-3:]

    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    for old in FIXTURE_DIR.glob("*.json"):
        old.unlink()

    manifest = {
        "_readme": (
            "冻结回归语料：每条纹在 2026-09-12 由哪条判据命中。它们冻结的是**判据的行为**，"
            "不是模型的行为——若判据不再命中，说明判据退化或当初写错了。重新生成："
            "python scripts/personality_fixture_freeze.py"
        ),
        "turnsScanned": len(rows),
        "fixtures": [],
    }
    written = 0
    for check, group in sorted(per_check.items()):
        picks = [group[0]] if len(group) == 1 else [group[0], group[-1]]
        for index, row in enumerate(picks[:MAX_PER_CHECK], start=1):
            name = f"{check}__{index}.json"
            (FIXTURE_DIR / name).write_text(
                json.dumps(_freeze(row, check, contexts.get(str(row["turn_id"]))),
                           ensure_ascii=False, indent=2) + "\n", "utf-8"
            )
            manifest["fixtures"].append({"file": name, "check": check, "turnId": row["turn_id"]})
            written += 1
    for index, row in enumerate(clean, start=1):
        name = f"clean__{index}.json"
        (FIXTURE_DIR / name).write_text(
            json.dumps(_freeze(row, None, contexts.get(str(row["turn_id"]))),
                       ensure_ascii=False, indent=2) + "\n", "utf-8"
        )
        manifest["fixtures"].append({"file": name, "check": None, "turnId": row["turn_id"]})
        written += 1

    counts = Counter(f["check"] for f in manifest["fixtures"] if f["check"])
    manifest["countsAtFreeze"] = dict(sorted(counts.items()))
    (FIXTURE_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", "utf-8"
    )
    print(f"wrote {written} fixtures to {FIXTURE_DIR}")
    for check, count in counts.most_common():
        print(f"  {check:30s} {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
