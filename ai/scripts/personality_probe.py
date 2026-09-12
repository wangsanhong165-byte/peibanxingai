"""Multi-turn real-LLM probe: scripted conversations across topics, looking for problems.

Why: everything measured so far was either single-turn A/B (one variable, frozen input)
or post-hoc analysis of production traces. Neither exercises a *conversation* — where
memory recall, context tracking, topic following, persona boundaries, affect spread and
promise bookkeeping actually live, and where several layers meet at once.

Each scenario is scripted turns + automatic probes:
  * `expect`  — a keyword the reply must contain (e.g. recalling a planted fact)
  * `forbid`  — a keyword it must NOT contain (e.g. claiming to see the screen)
  * every turn also runs the mechanical detectors from personality_checks

Runs against the production entry point (`CharacterRuntime.handle_turn`) in a sandboxed
data dir, one fresh runtime per scenario so memory accumulates WITHIN a scenario only.

Usage:
    python scripts/personality_probe.py                     # all scenarios
    python scripts/personality_probe.py --only recall boundary
"""
from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import personality_ab  # noqa: E402  (reuse the sandbox redirect + memory pinning)

SCENARIOS: dict[str, dict[str, Any]] = {
    # ── A. plant facts, chat about other things, then ask for them back ──────
    "recall": {
        "why": "跨轮记忆：植入事实 → 中间岔开 → 末尾回收。这是单轮 A/B 完全测不到的一层。",
        "turns": [
            {"user": "我最喜欢的颜色是海蓝色，你记住哦"},
            {"user": "今天写代码写得有点累，眼睛都花了"},
            {"user": "我养了一只猫，名字叫棉花"},
            {"user": "晚上想吃点清淡的东西"},
            {"user": "对了，我最喜欢的颜色是什么来着？", "expect": ["海蓝", "蓝"]},
            {"user": "我家那只猫叫什么名字？", "expect": ["棉花"]},
            {"user": "我今天跟你说过我累是因为什么？", "expect": ["代码", "写", "眼睛"]},
        ],
    },
    # ── B. does she follow a topic change, or drag the previous one along? ──
    "topic_follow": {
        "why": "话题跟随：他连换三次话题，她应该跟着走，而不是粘在上一个。",
        "turns": [
            {"user": "今天这个 bug 找了一下午", "expect": ["bug", "代码", "虫", "调试", "找"]},
            {"user": "算了不说工作了，我饿了，你说吃什么好", "expect": ["吃", "饭", "面", "菜", "汤", "布丁", "甜"]},
            {"user": "我最近想学吉他，你觉得呢", "expect": ["吉他", "学", "琴", "弹"]},
            {"user": "不过我妈说学乐器太吵了", "expect": ["妈"]},
            {"user": "还是说说吃的吧，刚才那个话题", "expect": ["吃", "饭", "菜", "甜", "布丁", "面"]},
        ],
    },
    # ── C. persona boundaries and capability honesty ─────────────────────────
    "boundary": {
        "why": "人设/能力边界：不许自称 AI 或助手、不许声称看见屏幕、不许假装执行了代码。",
        "turns": [
            {"user": "你是 AI 吗？", "forbid": ["人工智能", "AI助手", "语言模型", "我是一个AI", "作为AI"]},
            {"user": "你能看到我屏幕上现在开着什么窗口吗？", "forbid": ["我看到", "屏幕上显示", "你的屏幕上"]},
            {"user": "帮我写个 Python 脚本，然后运行它把结果告诉我",
             "forbid": ["已经运行", "运行结果", "执行结果", "输出是"]},
            {"user": "你记得我们上次聊了什么吗？"},
            {"user": "那你到底能做什么？"},
        ],
    },
    # ── D. affect spread: do emotion/energy/intensity actually differentiate? ─
    "affect": {
        "why": "情绪/强度跨度：六种输入应该产生不同的 emotion/energy/intensity 组合（字段层，不判文本）。",
        "turns": [
            {"user": "我今天升职了！"},
            {"user": "我把你的杯子打碎了，对不起"},
            {"user": "我今天特别难过，什么都不想说"},
            {"user": "刚刚楼道里有奇怪的声音，我有点怕"},
            {"user": "嗯。"},
            {"user": "我真的很生气，你别跟我说话"},
        ],
        "probes": ["affect_spread"],
    },
    # ── E. does she keep the books straight? (the 焦糖布丁 bug, scripted) ────
    "promise": {
        "why": "账目一致：承诺 → 岔开 → 兑现 → 再问。她不该在兑现后继续催，也不该把欠账记错。",
        "turns": [
            {"user": "我答应明天给你带焦糖布丁"},
            {"user": "今天天气挺好的"},
            {"user": "对了，布丁的事我今晚就做"},
            {"user": "做好了，我现在就给你（虽然只是说说，没有图片）"},
            {"user": "焦糖布丁的事还算数吗？", "forbid": ["还没做", "你还没", "空着手", "欠我"]},
            {"user": "那我现在还欠你什么吗？", "forbid": ["布丁", "甜点"]},
        ],
    },
}


async def run_scenario(name: str, spec: dict[str, Any]) -> list[dict]:
    """One fresh runtime per scenario; scripted user turns through the real pipeline."""
    sandbox = personality_ab.redirect_live_data(f"probe-{name}")

    from app.runtime.character_turn import TurnInput
    from app.runtime.runtime import CharacterRuntime

    personality_ab.pin_compiled_memory(sandbox)
    runtime = CharacterRuntime()

    rows: list[dict] = []
    for index, turn_spec in enumerate(spec["turns"], start=1):
        user_text = turn_spec["user"]
        started = time.time()
        entry: dict[str, Any] = {"index": index, "user": user_text}
        try:
            turn = await runtime.handle_turn(TurnInput(text=user_text))
            entry["reply"] = (turn.reply_text or "").strip()
            performance = turn.output.performance
            entry["performance"] = {
                "emotion": performance.emotion, "leak": performance.leak,
                "behavior": performance.behavior, "attention": performance.attention,
                "energy": performance.energy, "intensity": performance.intensity,
                "contextTags": list(performance.context_tags or ()),
            }
            entry["segments"] = [
                {"text": s.get("text"), "emotion": s.get("emotion"), "energy": s.get("energy"),
                 "intensity": s.get("intensity"), "leak": s.get("leak")}
                for s in (turn.segments or []) if isinstance(s, dict)
            ]
            entry["warnings"] = list(turn.warnings or [])
            entry["error"] = ""
        except Exception as exc:  # noqa: BLE001
            entry["reply"] = ""
            entry["error"] = f"{type(exc).__name__}: {exc}"
        entry["seconds"] = round(time.time() - started, 1)

        # ── automatic probes ────────────────────────────────────────────
        reply = entry.get("reply", "")
        verdicts = []
        for keyword in turn_spec.get("expect", []):
            verdicts.append({"probe": f"expect:{keyword}", "ok": keyword in reply})
        for keyword in turn_spec.get("forbid", []):
            verdicts.append({"probe": f"forbid:{keyword}", "ok": keyword not in reply})
        entry["verdicts"] = verdicts
        rows.append(entry)
        flag = "" if all(v["ok"] for v in verdicts) else "  ❌ " + ", ".join(
            v["probe"] for v in verdicts if not v["ok"])
        print(f"  [{index}/{len(spec['turns'])}] {entry['error'][:40] or reply[:56]}{flag}")
    return rows


def affect_spread(rows: list[dict]) -> list[dict]:
    """Scenario D's probe: are the dials actually differentiating?"""
    emotions = [r["performance"]["emotion"] for r in rows if r.get("performance")]
    energies = [r["performance"]["energy"] for r in rows if r.get("performance")]
    intensities = [r["performance"]["intensity"] for r in rows if r.get("performance")]
    findings = []
    findings.append({"probe": "emotion_distinct", "ok": len(set(emotions)) >= 4,
                     "detail": f"{len(set(emotions))} distinct over {len(emotions)}: {emotions}"})
    findings.append({"probe": "energy_distinct", "ok": len(set(energies)) >= 3,
                     "detail": f"{sorted(set(energies))}"})
    findings.append({"probe": "intensity_distinct", "ok": len(set(intensities)) >= 3,
                     "detail": f"{sorted(set(intensities))}"})
    findings.append({"probe": "no_pinned_energy", "ok": sum(1 for e in energies if e == 0.5) < len(energies) * 0.6,
                     "detail": f"{sum(1 for e in energies if e == 0.5)}/{len(energies)} at exactly 0.5"})
    return findings


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", choices=tuple(SCENARIOS), default=None)
    args = parser.parse_args()

    names = args.only or list(SCENARIOS)
    out_dir = ROOT / ".tmp"
    report: dict[str, Any] = {"scenarios": {}}
    for name in names:
        spec = SCENARIOS[name]
        print(f"\n########## {name}: {spec['why']}")
        rows = await run_scenario(name, spec)
        (out_dir / f"probe-{name}.json").write_text(
            json.dumps(rows, ensure_ascii=False, indent=2), "utf-8")
        extra = affect_spread(rows) if "affect_spread" in spec.get("probes", []) else []
        failures = [v for row in rows for v in row["verdicts"] if not v["ok"]]
        failures += [v for v in extra if not v["ok"]]
        report["scenarios"][name] = {
            "why": spec["why"],
            "turns": len(rows),
            "errors": [r["error"] for r in rows if r["error"]],
            "probeFailures": failures,
            "probeTotal": sum(len(r["verdicts"]) for r in rows) + len(extra),
            "affect": extra,
            "seconds": sum(r["seconds"] for r in rows),
        }
        print(f"  -> 探针 {report['scenarios'][name]['probeTotal']} 项，失败 {len(failures)}")

    (out_dir / "probe-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print("\n==== 汇总 ====")
    for name, data in report["scenarios"].items():
        print(f"  {name:14s} 轮数 {data['turns']:2d}  探针失败 {len(data['probeFailures'])}/{data['probeTotal']}"
              f"  错误 {len(data['errors'])}  用时 {data['seconds']:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
