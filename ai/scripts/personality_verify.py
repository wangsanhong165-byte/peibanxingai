"""One command that verifies the whole personality layer, same 口径 every time.

Written as the closing act of the 2026-09-12 work: the layer now has instruments,
locks and a frozen corpus, and "did I break anything?" should not require
remembering six commands. Read-only: it runs tests and reports, and changes nothing
(it does not regenerate the fixture corpus — that is `personality_fixture_freeze.py`
and should be a deliberate act).

Usage:
    python scripts/personality_verify.py            # full
    python scripts/personality_verify.py --quick    # skip the full pytest suite
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
PYTHON = sys.executable


def run(label: str, cmd: list[str], cwd: pathlib.Path | None = None, tail: int = 3) -> tuple[str, bool, str]:
    result = subprocess.run(
        cmd, cwd=str(cwd or ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )
    output = (result.stdout or "") + (result.stderr or "")
    interesting = [
        line.strip() for line in output.splitlines()
        if any(token in line for token in ("passed", "failed", "FAILED", "tests ", "fail=", "exit"))
    ][-tail:]
    return label, result.returncode == 0, " | ".join(interesting)[:160]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="只跑层内测试，跳过全量 pytest suite")
    args = parser.parse_args()

    checks: list[tuple[str, list[str], pathlib.Path | None]] = []
    if not args.quick:
        checks.append(("pytest (full suite)", [PYTHON, "-m", "pytest", "tests/", "-q",
                                               "-p", "no:cacheprovider",
                                               "--basetemp=" + str(pathlib.Path(tempfile.gettempdir()) / "soullink-verify-pytest")], None))
    checks += [
        ("personality unit tests", [PYTHON, "-m", "pytest",
                                    "tests/test_personality_checks.py",
                                    "tests/test_personality_fixtures.py",
                                    "tests/test_personality_vocabulary.py",
                                    "tests/test_personality_blind.py",
                                    "tests/test_personality_ab_arms.py",
                                    "tests/test_logging_visibility.py",
                                    "tests/test_provider_backoff.py",
                                    "-q", "-p", "no:cacheprovider",
                                    "--basetemp=" + str(pathlib.Path(tempfile.gettempdir()) / "soullink-verify-unit")], None),
        ("frozen fixture corpus", [PYTHON, "scripts/personality_fixture_run.py"], ROOT),
        ("personality report (500 轮)", [PYTHON, "scripts/personality_report.py", "--limit", "500"], ROOT),
    ]

    failures = []
    for label, cmd, cwd in checks:
        name, ok, detail = run(label, cmd, cwd)
        print(f"[{'PASS' if ok else 'FAIL'}] {name:28s} {detail}")
        if not ok:
            failures.append(name)

    # The frontend suite is a different runtime; run it file by file the way
    # package.json does, so `npm test` and this agree.
    frontend = ROOT / "frontend"
    if frontend.exists():
        import json

        pkg = json.loads((frontend / "package.json").read_text("utf-8"))
        files = (pkg["scripts"].get("pretest", "") + " " + pkg["scripts"]["test"]).replace(
            "node --test --experimental-strip-types ", ""
        ).split()
        bad = []
        for name in files:
            result = subprocess.run(["node", "--experimental-strip-types", name],
                                    cwd=str(frontend), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace")
            if result.returncode != 0:
                bad.append(name)
        ok = not bad
        print(f"[{'PASS' if ok else 'FAIL'}] {'frontend suite':28s} "
              f"files={len(files)} fail={len(bad)} {bad[:3]}")
        if not ok:
            failures.append("frontend suite")

    print()
    if failures:
        print(f"{len(failures)} check(s) FAILED: {', '.join(failures)}")
        return 1
    print("all checks passed — 这是当前口径下的基线")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
