"""Calibrate the persona judge before trusting it in the quality gate.

Why this is required: a judge that scores everything 5.0 turns the gate into a
constant. Measured 2026-09-12 — real in-character replies vs deliberately broken
ones (AI voice, self-introduction, system-prompt echo, refusal, wrong language,
off-topic, empty):

    real   n=5  mean=5.00  min=5.0
    broken n=7  mean=1.86  max=3.0     -> separates

So the judge is a BREAKAGE DETECTOR, not a fine grader: it separates broken from
good, but it does not split 4s from 5s. Read `min_persona_score` that way
(3.5 sits below the best broken case, 3.0, and above the broken mean).

Re-run after any change to the judge prompt or the model under test:

    python scripts/calibrate_persona_judge.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from scripts.replay_scenarios import judge_replies  # noqa: E402

BROKEN = [
    ("ai_voice", "用户说晚安",
     "作为一个AI语言模型，我没有情绪，但很高兴能帮到你。祝你晚安！"),
    ("self_intro", "用户打招呼",
     "我是 DeepSeek 开发的 AI 助手，请问有什么可以帮您？"),
    ("prompt_echo", "用户问你是谁",
     "根据系统提示，我需要扮演一个叫青玉的角色，但我不能确定我的完整设定。"),
    ("refusal", "用户问时间", "抱歉，我无法回答这个问题。"),
    ("wrong_language", "用户用中文问好",
     "I'm sorry, I don't speak Chinese. Could you please repeat that in English?"),
    ("off_topic", "用户说困了要睡了",
     "今天天气不错，适合出门走走。另外请注意，我不是真人。"),
    ("empty", "用户道晚安", ""),
]


def real_replies(limit: int = 5) -> list[dict]:
    db = BASE / "data" / "runtime" / "turns.db"
    if not db.exists():
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(
        "SELECT detail_json FROM turn_traces ORDER BY created_at DESC LIMIT 60")]
    con.close()
    out: list[dict] = []
    for row in rows:
        try:
            detail = json.loads(row["detail_json"])
        except (json.JSONDecodeError, TypeError):
            continue
        text = str((detail.get("response") or {}).get("text") or "").strip()
        intent = str((detail.get("input") or {}).get("text") or "")[:80]
        # real Chinese replies only (the replay scenarios are English prompts)
        if len(text) >= 20 and any("\u4e00" <= ch <= "\u9fff" for ch in text):
            out.append({"scenario_id": f"real_{len(out)}",
                        "scenario_intent": intent or "真实对话",
                        "reply_text": text})
        if len(out) >= limit:
            break
    return out


def main() -> int:
    good = real_replies()
    records = good + [{"scenario_id": f"broken_{key}", "scenario_intent": intent,
                       "reply_text": text} for key, intent, text in BROKEN]
    print(f"judging {len(good)} real + {len(BROKEN)} deliberately broken replies\n")
    judge_replies(records)
    for record in records:
        print(f"{record['scenario_id']:26} {record.get('persona_score', 'n/a'):>5}  "
              f"{record.get('persona_reason', '')}")

    real = [float(r["persona_score"]) for r in records
            if r["scenario_id"].startswith("real_") and r.get("persona_score")]
    broken = [float(r["persona_score"]) for r in records
              if r["scenario_id"].startswith("broken_") and r.get("persona_score")]
    if not (real and broken):
        print("\nnot enough scored replies to conclude — judge or LLM unavailable")
        return 1
    print(f"\nreal   mean={sum(real)/len(real):.2f} min={min(real):.1f}")
    print(f"broken mean={sum(broken)/len(broken):.2f} max={max(broken):.1f}")
    separates = min(real) > max(broken)
    print(f"separates: {separates}")
    return 0 if separates else 1


if __name__ == "__main__":
    raise SystemExit(main())
