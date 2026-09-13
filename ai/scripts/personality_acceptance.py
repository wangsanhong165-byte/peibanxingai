"""One command that produces the ACCEPTANCE SHEET for the memory + personality layers.

The point is not a green tick. The point is that every line says **who judged, by what
rubric, on what frozen input, with what n** — and that the lines a machine cannot judge
are listed as such, with the file a human must open, instead of being quietly dropped.

Nothing here is a score for "how good she sounds". Those lines are marked 人 and stay
empty until a human fills them (docs/personality-rubric.md, performance-visual-review-queue.md).

Usage:
    python scripts/personality_acceptance.py            # full (runs pytest)
    python scripts/personality_acceptance.py --quick    # skip the full pytest run
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
PYTHON = sys.executable
ROWS: list[tuple[str, str, str, str]] = []   # (judge, item, verdict, evidence)


def run(cmd: list[str], cwd: pathlib.Path | None = None, timeout: int = 900) -> tuple[int, str]:
    """Run a child tool, capturing its output THROUGH A FILE, not a pipe.

    Measured 2026-09-13: this script hung on its own pytest step while the identical
    command completed in 101 s when run by hand, and while every other step finished in
    ~12 s. A captured pipe created by an already-captured parent is the difference (the
    sandbox documents that piped stdio is the fragile path). Writing to a file and reading
    it back also leaves a durable log of the acceptance run.
    """
    log = pathlib.Path(tempfile.gettempdir()) / "soullink-acceptance-last.log"
    with log.open("w", encoding="utf-8", errors="replace") as handle:
        result = subprocess.run(cmd, cwd=str(cwd or ROOT), stdout=handle,
                                stderr=subprocess.STDOUT, timeout=timeout)
    try:
        text = log.read_text("utf-8", errors="replace")
    except OSError:
        text = ""
    return result.returncode, text


def m(label: str, ok: bool, evidence: str) -> None:
    ROWS.append(("机器", label, "PASS" if ok else "FAIL", evidence))


def human(label: str, evidence: str) -> None:
    """A row a machine cannot decide. It is never auto-PASS."""
    ROWS.append(("人", label, "待判", evidence))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()

    # ── machine-judgeable ────────────────────────────────────────────────
    if not args.quick:
        code, out = run([PYTHON, "-m", "pytest", "tests/", "-q", "-p", "no:cacheprovider",
                         "--basetemp=" + str(pathlib.Path(tempfile.gettempdir()) / "soullink-accept-pytest")])
        match = re.search(r"(\d+) passed(?:, (\d+) skipped)?(?:, (\d+) failed)?", out)
        detail = match.group(0) if match else out[-120:]
        m("后端测试套件", code == 0, f"python -m pytest tests/ · {detail}")

    code, out = run([PYTHON, "scripts/personality_fixture_run.py"])
    m("冻结判据语料", code == 0,
      "tests/fixtures/personality（判据行为冻结；负向验证过）· " + ("全复现" if code == 0 else out[-120:]))

    code, out = run([PYTHON, "scripts/personality_field_audit_cli.py", "--era", "now"])
    clean = "字段问题 0 项" in out
    summary = next((line.strip() for line in out.splitlines() if "轮，字段问题" in line), out[-120:])
    m("字段跨字段一致性（当前时代）", clean, f"scripts/personality_field_audit_cli.py --era now · {summary}")

    code, out = run([PYTHON, "scripts/memory_persona_cleanup.py", "--check"])
    m("记忆里没有把自己写成 AI/助手（仍在生效的行）", code == 0,
      "scripts/memory_persona_cleanup.py --check · " + out.strip().splitlines()[-1].strip())

    quality_file = ROOT / ".tmp" / "emotion-control.json"
    if quality_file.exists():
        code, out = run([PYTHON, "-c",
                         "import json,sys;sys.path.insert(0,'.');sys.path.insert(0,'scripts');"
                         "import importlib.util,pathlib;"
                         "s=importlib.util.spec_from_file_location('q',pathlib.Path('scripts/personality_field_quality.py'));"
                         "q=importlib.util.module_from_spec(s);sys.modules['q']=q;s.loader.exec_module(q);"
                         "d=json.loads(pathlib.Path('.tmp/emotion-control.json').read_text('utf-8'));"
                         "r=q.summarise(d['rows']);print(r['idealPct'],r['wrong'],r['graded'])"])
        parts = out.strip().split()
        ok = code == 0 and parts and float(parts[0]) >= 80 and int(parts[1]) <= 3
        m("字段内容合宜性", ok,
          f"32 条极性标注输入（tests/fixtures/personality/emotion-inputs.json）· 理想 {parts[0]}% / "
          f"不该出现 {parts[1]} / 共 {parts[2]} 项评分")

    # ── the frontend suite is a different runtime; loop it the way package.json does
    frontend = ROOT / "frontend"
    if frontend.exists():
        package = json.loads((frontend / "package.json").read_text("utf-8"))
        files = (package["scripts"].get("pretest", "") + " " + package["scripts"]["test"]).replace(
            "node --test --experimental-strip-types ", "").split()
        bad = []
        for name in files:
            result = subprocess.run(["node", "--experimental-strip-types", name], cwd=str(frontend),
                                    capture_output=True, text=True, encoding="utf-8", errors="replace")
            if result.returncode != 0:
                bad.append(name)
        m("前端套件", not bad, f"{len(files)} 文件 · 失败 {len(bad)} {bad[:2]}")

    # ── judged by a human, listed with the file to open ──────────────────
    queue = ROOT / "docs" / "performance-visual-review-queue.md"
    if queue.exists():
        text = queue.read_text("utf-8")
        # Count TABLE ROWS, not any line that happens to mention the words: the first
        # version was `startswith("| ") and "待看" in line or "已改未看" in line`, whose
        # precedence made the second half stand alone (audited 2026-09-13).
        rows = 0
        for line in text.splitlines():
            if not line.startswith("| "):
                continue
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if any(marker in cell for cell in cells
                   for marker in ("待看", "已改未看", "待测", "待你定")):
                rows += 1
        human("表演层观感（她没有视觉判据）", f"{queue.name}：{rows} 条待看，需要眼睛")
    human("语言层盲测 A/B", "scripts/personality_blind.py 产出的匿名表 + key（判完才开 key）")
    for name in ("tease-probe-transcript-2026-09-13.md",):
        path = ROOT / "docs" / name
        if path.exists():
            human("主动轮读感（调戏/长对话/边界）", f"docs/{name} 等 3 组记录，判读权在人")
    human("『她更好听了吗』", "任何机器数字都不能回答；只能人按 docs/personality-rubric.md 判")

    # ── print the sheet ─────────────────────────────────────────────────
    width = max(len(label) for _j, label, _v, _e in ROWS)
    print("=" * 100)
    print("记忆层 + 人格层  验收单   (读-only；每行写明判读者/判据/输入/n)")
    print("=" * 100)
    for judge, label, verdict, evidence in ROWS:
        print(f"[{judge}] {label:<{width}}  {verdict:<4}  {evidence}")
    machine = [r for r in ROWS if r[0] == "机器"]
    failed = [r for r in machine if r[2] != "PASS"]
    print("-" * 100)
    print(f"机器可判 {len(machine)} 项，失败 {len(failed)} 项；"
          f"必须由人判 {len(ROWS) - len(machine)} 项（机器不代签）")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
