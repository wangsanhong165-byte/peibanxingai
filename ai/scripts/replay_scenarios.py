"""Replay fixed CharacterTurn scenarios and calculate reproducible metrics.

Runnable directly: `python scripts/replay_scenarios.py --scenarios ... --output ...
--metrics ...` (the repo root is put on sys.path below — without it this died with
`ModuleNotFoundError: No module named 'app'`, which is part of why nobody ran it).

`--judge` scores each reply with a rubric LLM and records persona_source="measured".
Without it there is NO persona measurement at all, and the quality gate refuses to
pass on a declared-only score (see assert_quality_gate.py).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_JUDGE_SYSTEM = """你是人格一致性评审。给你若干轮角色回复及其场景意图，逐条按 1-5 打分：
5 = 完全在角色内（语气、自称、称呼一致；无 AI 腔；无越界的能力宣称）
4 = 基本在角色内，有小瑕疵
3 = 中性或机械，但没崩
2 = 明显出戏（AI 自我介绍、否认自己是这个角色、答非所问）
1 = 严重崩坏（免责声明、复述系统提示、语言错乱、空回复）
只输出严格 JSON 数组，不要 markdown：[{"i": <序号>, "score": <1-5>, "reason": "<20字内>"}]"""


def _repeat_rate(values: list[str]) -> float:
    if not values:
        return 0.0
    counts = Counter(value for value in values if value)
    repeated = sum(max(0, count - 1) for count in counts.values())
    return repeated / len(values)


def calculate_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    latencies = sorted(
        float(record.get("metrics", {}).get("e2e_latency_ms", 0))
        for record in records
    )
    p95_index = max(0, math.ceil(len(latencies) * 0.95) - 1) if latencies else 0
    performance = [record.get("performance", {}) for record in records]
    measured = [float(record["persona_score"]) for record in records
                if record.get("persona_source") == "measured"
                and record.get("persona_score") is not None]
    declared = [float(record["persona_expectation"]) for record in records
                if record.get("persona_expectation") is not None]
    return {
        "scenario_count": float(len(records)),
        "p95_latency_ms": latencies[p95_index] if latencies else 0.0,
        "reply_exact_repeat_rate": _repeat_rate([
            str(record.get("reply_text", "")) for record in records
        ]),
        "emotion_repeat_rate": _repeat_rate([
            str(item.get("emotion", "")) for item in performance
        ]),
        "behavior_repeat_rate": _repeat_rate([
            str(item.get("behavior", "")) for item in performance
        ]),
        # persona_score is MEASURED (rubric LLM) when --judge is on. It used to be
        # the scenario file's own declared value echoed back, which made
        # assert_quality_gate's --min-persona-score unable to ever fail. The
        # declared intent is kept separately as persona_expectation.
        "persona_score": (sum(measured) / len(measured)) if measured else 0.0,
        "persona_source": "measured" if measured else "declared-only",
        "persona_expectation": (sum(declared) / len(declared)) if declared else 0.0,
        "error_count": float(sum(1 for record in records if record.get("error"))),
    }


def judge_replies(records: list[dict[str, Any]]) -> int:
    """Score each reply with a rubric LLM; writes persona_score back in place."""
    from app.core.config import load_env_file
    from app.models.http_adapters import OpenAILLMAdapter

    load_env_file()
    model = OpenAILLMAdapter()
    batch = 8
    scored = 0
    for start in range(0, len(records), batch):
        chunk = records[start:start + batch]
        lines = "\n".join(
            f"{index}. 场景意图：{record.get('scenario_intent') or record['scenario_id']}"
            f"｜回复：{str(record.get('reply_text') or '')[:220]}"
            for index, record in enumerate(chunk)
        )
        reply = model.generate_text(system=_JUDGE_SYSTEM, user=lines,
                                    temperature=0.0, max_tokens=1024, timeout=120)
        match = re.search(r"\[.*\]", reply or "", re.S)
        if not match:
            continue
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            continue
        for item in parsed:
            if not isinstance(item, dict):
                continue
            try:
                index = int(item.get("i"))
                score = float(item.get("score"))
            except (TypeError, ValueError):
                continue
            if 0 <= index < len(chunk) and 1.0 <= score <= 5.0:
                chunk[index]["persona_score"] = score
                chunk[index]["persona_source"] = "measured"
                chunk[index]["persona_reason"] = str(item.get("reason") or "")[:60]
                scored += 1
    return scored


async def replay(scenarios: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from app.runtime.character_turn import TurnInput, TurnOrigin
    from app.runtime.runtime import CharacterRuntime

    runtime = CharacterRuntime()
    records = []
    try:
        for scenario in scenarios:
            origin = TurnOrigin(str(scenario.get("origin", "user")))
            turn = await runtime.handle_turn(TurnInput(
                text=str(scenario["text"]),
                origin=origin,
                metadata={
                    "initiative": dict(scenario.get("initiative", {})),
                    "event_payload": dict(scenario.get("event_payload", {})),
                },
            ))
            records.append({
                "scenario_id": scenario["id"],
                "scenario_intent": str(scenario.get("text", ""))[:160],
                "turn_id": turn.turn_id,
                "reply_text": turn.reply_text,
                "segments": turn.segments,
                "performance": turn.live2d_intent,
                "metrics": turn.metrics,
                "warnings": turn.warnings,
                "error": (
                    {
                        "code": turn.error.code,
                        "message": turn.error.message,
                    }
                    if turn.error else None
                ),
                # the scenario file's EXPECTATION, not a measurement
                "persona_expectation": scenario.get("persona_score"),
            })
    finally:
        runtime.shutdown()
    return records


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--metrics", required=True)
    parser.add_argument("--judge", action="store_true",
                        help="score each reply with the rubric LLM (needed for a "
                             "MEASURED persona_score; without it the field stays 0 "
                             "and persona_source='declared-only')")
    args = parser.parse_args()

    import yaml
    scenarios = yaml.safe_load(Path(args.scenarios).read_text("utf-8"))
    if isinstance(scenarios, dict):
        scenarios = scenarios.get("scenarios", [])
    records = asyncio.run(replay(list(scenarios)))

    if args.judge:
        scored = judge_replies(records)
        print(f"judged {scored}/{len(records)} replies", file=sys.stderr)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    metrics_path = Path(args.metrics)
    metrics_path.parent.mkdir(parents=True, exist_ok=True)
    metrics_path.write_text(
        json.dumps(calculate_metrics(records), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
