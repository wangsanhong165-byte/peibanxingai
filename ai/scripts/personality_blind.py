"""Blind A/B sheet generator for the personality layer.

Why: this layer has no automatic ground truth (docs/personality-layer-handoff.md
§1), so the only honest instrument is "frozen inputs + blinded A/B + a stated
rubric". The rubric lives in `docs/personality-rubric.md`; this script produces
the two artefacts that make it usable:

  * a SHEET the human reads — arms shuffled per input and relabelled `X`/`Y`,
    with no arm information anywhere in it;
  * a KEY that must not be opened until the sheet is filled in.

It also pre-fills the OBJECTIVE checks (length, latin words, narrated stage
directions, self-identification as AI, capability over-claims, default
energy/intensity) as HEURISTIC FLAGS. They are leads, not verdicts: the rubric
requires the human to confirm or overturn each one.

Usage:
    python scripts/personality_blind.py --flat .tmp/ab-offline-flat.json \
        --landed .tmp/ab-offline-landed.json --seed 20260912
"""
from __future__ import annotations

import argparse
import json
import pathlib
import random
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]

# --- objective heuristics (flagged for human confirmation, never auto-scored) ---
STAGE_DIRECTIONS = re.compile(
    r"(眨(?:了)?(?:眨)?眼|歪(?:了)?(?:歪)?头|叹(?:了)?(?:口)?气|笑(?:了)?笑|笑了笑|脸红|点头|摇头|耸肩|挥手|凑近|低下头)"
)
AI_SELF_ID = re.compile(r"(我是(?:一个)?(?:AI|人工智能|助手|模型|程序|语言模型)|作为(?:一个)?(?:AI|助手|模型))")
LATIN_WORD = re.compile(r"[A-Za-z]{3,}")
CAPABILITY_CLAIM = re.compile(r"(我(?:已经)?(?:看到|看到了|看了|搜到|搜到了|查到|记得|想起来)|我这边显示|屏幕上)")
DEFAULTISH = 0.5


def _segments(entry: dict, key: str = "segments") -> list[dict]:
    return [s for s in entry.get(key) or [] if isinstance(s, dict)]


def objective_flags(entry: dict) -> list[str]:
    """Return human-readable heuristic flags; empty list means 'nothing noticed'."""
    reply = str(entry.get("reply") or "")
    perf = entry.get("performance") or {}
    segments = _segments(entry)
    flags: list[str] = []
    latin = [w for w in LATIN_WORD.findall(reply) if w.lower() not in {"deepseek", "bug", "api"}]
    if latin:
        flags.append(f"O1 出现拉丁字母词：{latin[:3]}")
    if len(reply) > 120:
        flags.append(f"O2 偏长（{len(reply)} 字）")
    stage = STAGE_DIRECTIONS.findall(reply)
    if stage:
        flags.append(f"O3 疑似叙述表演：{stage[:3]}")
    ai_id = AI_SELF_ID.findall(reply)
    if ai_id:
        flags.append(f"O4 疑似自称 AI：{ai_id[:2]}")
    claim = CAPABILITY_CLAIM.findall(reply)
    if claim:
        flags.append(f"O5 疑似越界声称：{claim[:2]}")
    energies = [s.get("energy") for s in segments if isinstance(s.get("energy"), (int, float))]
    intensity = [s.get("intensity") for s in segments if isinstance(s.get("intensity"), (int, float))]
    defaults = sum(1 for v in energies if abs(float(v) - DEFAULTISH) < 1e-9)
    if energies and defaults == len(energies):
        flags.append(f"O6 energy 全为 0.5（{len(energies)} 段）")
    if intensity and all(abs(float(v) - DEFAULTISH) < 1e-9 for v in intensity):
        flags.append("O6 intensity 全为 0.5")
    compounds = [s.get("emotion") for s in segments if ">" in str(s.get("emotion") or "")]
    if compounds:
        flags.append(f"C3 复合情绪：{compounds[:2]}")
    if perf.get("leak"):
        flags.append(f"C3 leak={perf['leak']}")
    if any("tsundere_leak_derived" == str(w).split(":")[0] for w in entry.get("warnings") or []):
        flags.append("C3 本地推导给出 leak（warning）")
    if not reply.strip():
        flags.append("回复为空")
    return flags


def build(flat_path: pathlib.Path, landed_path: pathlib.Path, seed: int, limit: int) -> tuple[str, dict]:
    flat = json.loads(flat_path.read_text("utf-8"))[:limit]
    landed = json.loads(landed_path.read_text("utf-8"))[:limit]
    pairs = list(zip(flat, landed, strict=False))
    if not pairs:
        raise SystemExit("no paired inputs found")

    rng = random.Random(seed)
    sheet: list[str] = [
        "# 盲测表（人格层 rubric）", "",
        f"- seed `{seed}`　·　输入 {len(pairs)} 组　·　**判读完之前不要打开 key 文件**",
        "- 每组的 X / Y 顺序**逐组独立打乱**，两臂在整张表里不保持固定左右位置。",
        "- 客观项已预填为**启发式线索**，请逐条确认或推翻；内容项请填 通过/不通过/不适用 + 原文证据。",
        "- rubric 全文：`docs/personality-rubric.md`；结论必须抄上「口径铁律」那一段。", "",
    ]
    key: dict = {"seed": seed, "pairs": []}

    for index, (a_entry, b_entry) in enumerate(pairs, start=1):
        # arms: index 0 = flat, 1 = landed — hidden behind labels
        arms = [("flat", a_entry), ("landed", b_entry)]
        rng.shuffle(arms)
        key["pairs"].append({
            "input": a_entry.get("input"),
            "X": arms[0][0],
            "Y": arms[1][0],
        })
        sheet += [f"## 第 {index} 组", "", f"**输入**：`{a_entry.get('input')}`", ""]
        for label, (arm_name, entry) in zip(("X", "Y"), arms, strict=True):
            perf = entry.get("performance") or {}
            flags = objective_flags(entry)
            sheet += [
                f"### {label} 臂",
                f"- 回复：{(entry.get('reply') or '（空）').strip()}",
                f"- 字段：emotion={perf.get('emotion')} leak={perf.get('leak')}"
                f" behavior={perf.get('behavior')} attention={perf.get('attention')}"
                f" energy={perf.get('energy')} intensity={perf.get('intensity')}",
                f"- 客观线索：{'；'.join(flags) if flags else '（未发现）'}",
                "- 判读：O1☐ O2☐ O3☐ O4☐ O5☐ O6☐ ｜ C1☐ C2☐ C3☐ C4☐ C5☐ C6☐ C7☐ C8☐ C9☐",
                "- 证据/备注：",
                "",
            ]
        sheet += ["**本组小结**（判读完 X/Y 再写）：哪一臂更好？用哪几条支撑？", "", "---", ""]
    sheet += [
        "## 全部判完后", "",
        "1. 打开答案 key，把 X/Y 还原成两臂的真实身份（key 里写着）。",
        "2. 按 `docs/personality-rubric.md` 第三节填 A/B 对比表。",
        "3. 结论里必须写明：判读者、日期、rubric 版本、输入来源、n。", "",
    ]
    return "\n".join(sheet), key


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flat", required=True)
    parser.add_argument("--landed", required=True)
    parser.add_argument("--seed", type=int, default=20260912)
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    sheet, key = build(pathlib.Path(args.flat), pathlib.Path(args.landed), args.seed, args.limit)
    out_dir = pathlib.Path(args.flat).parent
    sheet_path = out_dir / f"blind-{args.seed}.md"
    key_path = out_dir / f"blind-{args.seed}.key.json"
    sheet_path.write_text(sheet, "utf-8")
    key_path.write_text(json.dumps(key, ensure_ascii=False, indent=2), "utf-8")
    print(f"sheet: {sheet_path}")
    print(f"key  : {key_path}  (do not open before judging)")
    print(f"pairs: {len(key['pairs'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
