"""Score the frozen fixture corpus and fail if a detector's behaviour moved.

`tests/fixtures/personality/*.json` was frozen on 2026-09-12: each file records one
real turn plus the mechanical check it tripped (`_fixture.expects`). This runner:

  * re-runs every detector on the frozen turns;
  * FAILS if a fixture no longer trips its recorded check (the detector regressed,
    or the check was wrong when it was written);
  * FAILS if a control fixture (expects = null) starts tripping something;
  * prints the corpus summary so it can be compared across changes.

Fixtures are standalone, so `verbatim_repeat` (which needs the previous turn) is not
exercised here — that one is covered by `tests/test_personality_checks.py`.

Usage:
    python scripts/personality_fixture_run.py
    python scripts/personality_fixture_run.py --json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import personality_checks  # noqa: E402

FIXTURE_DIR = ROOT / "tests" / "fixtures" / "personality"


def score() -> tuple[list[dict], list[str]]:
    manifest_path = FIXTURE_DIR / "manifest.json"
    if not manifest_path.exists():
        raise SystemExit(f"no fixture corpus at {FIXTURE_DIR} — run personality_fixture_freeze.py")
    manifest = json.loads(manifest_path.read_text("utf-8"))
    results: list[dict] = []
    failures: list[str] = []
    for entry in manifest["fixtures"]:
        path = FIXTURE_DIR / entry["file"]
        if not path.exists():
            failures.append(f"{entry['file']}: missing")
            continue
        fixture = json.loads(path.read_text("utf-8"))
        meta = fixture.get("_fixture", {})
        expects = meta.get("expects")
        # Context-dependent checks need their neighbours, which the freezer stores.
        # Without this the `verbatim_repeat`/`self_near_repeat` fixtures can never
        # reproduce their recorded check.
        context = meta.get("context") or {}
        fired = [f.check for f in personality_checks.run_checks(
            fixture,
            previous_reply=str(context.get("previousReply") or ""),
            recent_replies=tuple(context.get("recentReplies") or ()),
        )]
        results.append({"file": entry["file"], "expects": expects, "fired": fired})
        if expects is None:
            if fired:
                failures.append(f"{entry['file']}: control fixture fired {fired}")
        elif expects not in fired:
            failures.append(f"{entry['file']}: expected {expects!r}, got {fired or 'nothing'}")
    return results, failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    results, failures = score()
    if args.json:
        print(json.dumps({"results": results, "failures": failures}, ensure_ascii=False, indent=2))
        return 1 if failures else 0

    counts: dict[str, int] = {}
    for item in results:
        key = item["expects"] or "(clean control)"
        counts[key] = counts.get(key, 0) + 1
    print(f"fixtures: {len(results)}")
    for check, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {check:30s} {count}")
    if failures:
        print("\nFAILURES:")
        for line in failures:
            print(f"  - {line}")
        return 1
    print("\nall fixtures reproduce their recorded check; all controls stayed clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
