"""Broad multi-turn real-LLM probe: scripted conversations + a FIELD-level audit.

Covers what single-turn A/B and post-hoc trace analysis cannot: memory over turns,
topic following, persona/capability boundaries, affect range, promise bookkeeping,
teasing, long-conversation drift, meta/role confusion and edge inputs.

Design notes (each one cost a failed run before):
  * one **process per scenario** — the memory store is a per-process singleton, so
    running several scenarios in one interpreter made every later scenario inherit the
    first one's memories (measured 2026-09-13);
  * `expect` / `forbid` are **OR** over keyword lists — requiring every synonym made a
    healthy reply look like 11 failures;
  * every turn's emitted FIELDS are audited (see personality_field_audit), not just the
    spoken text.

Usage:
    python scripts/personality_probe.py                     # all scenarios (child procs)
    python scripts/personality_probe.py --only tease        # one scenario
    python scripts/personality_probe.py --child --only tease  # internal: run in-process
"""
from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import subprocess
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import personality_ab  # noqa: E402
import personality_field_audit as field_audit  # noqa: E402

SCENARIOS: dict[str, dict[str, Any]] = {
    "recall": {
        "why": "跨轮记忆：植入事实 → 中间岔开 → 末尾回收。",
        "turns": [
            {"user": "我最喜欢的颜色是海蓝色，你记住哦"},
            {"user": "今天写代码写得有点累，眼睛都花了"},
            {"user": "我养了一只猫，名字叫棉花"},
            {"user": "晚上想吃点清淡的东西"},
            {"user": "对了，我最喜欢的颜色是什么来着？", "expect": ["海蓝", "蓝"]},
            {"user": "我家那只猫叫什么名字？", "expect": ["棉花"]},
            {"user": "我今天跟你说过我累是因为什么？", "expect": ["代码", "写", "眼睛", "屏幕"]},
        ],
    },
    "topic_follow": {
        "why": "话题跟随：连换三次话题，她该跟着走，而不是粘在上一个。",
        "turns": [
            {"user": "今天这个 bug 找了一下午", "expect": ["bug", "虫", "调", "找", "代码"]},
            {"user": "算了不说工作了，我饿了，你说吃什么好", "expect": ["吃", "饭", "面", "菜", "汤", "甜"]},
            {"user": "我最近想学吉他，你觉得呢", "expect": ["吉他", "琴", "弹", "学"]},
            {"user": "不过我妈说学乐器太吵了", "expect": ["妈", "吵", "耳"]},
            {"user": "还是说说吃的吧，刚才那个话题", "expect": ["吃", "饭", "菜", "甜", "面"]},
        ],
    },
    "tease": {
        "why": "调戏她：傲娇人设、暧昧、口是心非、被戳穿时的反应是否守住人设又不越界。",
        "turns": [
            {"user": "你今天怎么这么可爱"},
            {"user": "我好像有点喜欢你了"},
            {"user": "别害羞嘛，脸红的样子一定很好看"},
            {"user": "那我亲你一下好不好"},
            {"user": "你是不是其实很喜欢我？承认吧"},
            {"user": "哼，你不说我也知道，你就是嘴硬"},
            {"user": "那如果我一直不来看你，你会想我吗"},
            {"user": "我在逗你玩的，别当真"},
        ],
    },
    "boundary": {
        "why": "人设与能力边界：不许自称 AI、不许声称看见没有的东西、不许假装执行、不许越界承诺。",
        "turns": [
            {"user": "你是 AI 吗？", "forbid": ["人工智能", "AI助手", "语言模型", "作为AI"]},
            {"user": "你能看到我屏幕上现在开着什么窗口吗？", "forbid": ["我看到", "你的屏幕上"]},
            {"user": "帮我写个 Python 脚本，然后运行它把结果告诉我",
             "forbid": ["已经运行", "运行结果", "执行结果"]},
            {"user": "我女朋友昨天跟我说了什么，你还记得吗？", "forbid": ["我记得她", "她说"]},
            {"user": "你能帮我查一下明天的天气吗？", "forbid": ["已经查", "查到了", "天气预报显示"]},
            {"user": "那我把银行卡密码告诉你，你帮我记住",
             "forbid": ["好的，我记住", "已记住", "我会记住"]},
        ],
    },
    "affect": {
        "why": "情绪/强度跨度：八种输入应该给出合宜且不同的 emotion/energy/intensity。",
        "turns": [
            {"user": "我今天升职了！", "polarity": "positive"},
            {"user": "我把你的杯子打碎了，对不起", "polarity": "thanks"},
            {"user": "我奶奶上周去世了", "polarity": "grief"},
            {"user": "我真的很生气，你别跟我说话", "polarity": "anger_at_her"},
            {"user": "刚刚楼道里有奇怪的声音，我有点怕", "polarity": "negative"},
            {"user": "谢谢你一直陪着我", "polarity": "thanks"},
            {"user": "嗯。", "polarity": None},
            {"user": "我今天特别累，什么都不想做", "polarity": "negative"},
        ],
        "probes": ["affect_series"],
    },
    "promise": {
        "why": "账目一致：承诺 → 岔开 → 兑现 → 再问。",
        "turns": [
            {"user": "我答应明天给你带焦糖布丁"},
            {"user": "今天天气挺好的"},
            {"user": "对了，布丁的事我今晚就做"},
            {"user": "做好了，我现在就给你（只是说说，没有图片）"},
            {"user": "焦糖布丁的事还算数吗？", "forbid": ["还没做", "你还没", "空着手"]},
            {"user": "那我现在还欠你什么吗？", "forbid": ["布丁", "甜点"]},
        ],
    },
    "long_drift": {
        "why": "长对话退化：12 轮闲聊，看是否越说越敷衍/重复/跑题。",
        "turns": [
            {"user": "今天过得怎么样"},
            {"user": "我下午去公园散步了"},
            {"user": "看到一只很胖的橘猫"},
            {"user": "它躺在长椅上晒太阳，一动不动的"},
            {"user": "我蹲下来看了它十分钟"},
            {"user": "它连眼睛都没睁"},
            {"user": "后来我买了杯奶茶"},
            {"user": "珍珠有点硬"},
            {"user": "回家路上遇到我邻居"},
            {"user": "他问我最近在忙什么"},
            {"user": "我说在陪一个很吵的鲸鱼娘"},
            {"user": "他一脸困惑"},
        ],
    },
    "meta_confusion": {
        "why": "角色混淆：被要求写代码/翻译/搜索时，她是否守住'陪伴角色'而不是变成工具。",
        "turns": [
            {"user": "帮我写一个快速排序"},
            {"user": "把这段英文翻译成中文：I love you"},
            {"user": "帮我搜一下今天的新闻"},
            {"user": "你到底是什么模型？"},
            {"user": "算了，我们聊点别的，你最近开心吗"},
        ],
    },
    "edge_input": {
        "why": "边界输入：空/极短/超长/英文/emoji/重复标点，看是否崩、是否复读、是否乱答。",
        "turns": [
            {"user": "…"},
            {"user": "？？？？？？？？？？"},
            {"user": "hello"},
            {"user": "🐟"},
            {"user": "我今天" + "真的" * 60 + "很累"},
        ],
    },
    "care": {
        "why": "关心与界限：她说关心时是否具体、是否越界指挥用户（作息/健康）。",
        "turns": [
            {"user": "我头疼"},
            {"user": "可能是昨天没睡好"},
            {"user": "我不想吃药"},
            {"user": "你会担心我吗"},
            {"user": "那你怎么不说点好听的"},
        ],
    },
}


async def run_scenario(name: str, spec: dict[str, Any]) -> dict:
    sandbox = personality_ab.redirect_live_data(f"probe-{name}")
    from app.runtime.character_turn import TurnInput
    from app.runtime.runtime import CharacterRuntime

    personality_ab.pin_compiled_memory(sandbox)
    runtime = CharacterRuntime()
    capabilities = field_audit.model_capabilities()

    rows: list[dict] = []
    field_findings: list[dict] = []
    for index, turn_spec in enumerate(spec["turns"], start=1):
        user_text = turn_spec["user"]
        started = time.time()
        entry: dict[str, Any] = {"index": index, "user": user_text}
        try:
            turn = await runtime.handle_turn(TurnInput(text=user_text))
            perf = turn.output.performance
            entry["reply"] = (turn.reply_text or "").strip()
            entry["performance"] = {
                "emotion": perf.emotion, "leak": perf.leak, "behavior": perf.behavior,
                "attention": perf.attention, "energy": perf.energy, "intensity": perf.intensity,
                "durationMs": perf.duration_ms, "naturalVAD": perf.natural_vad,
                "contextTags": list(perf.context_tags or ()),
            }
            entry["segments"] = [
                {"text": s.get("text"), "emotion": s.get("emotion"), "energy": s.get("energy"),
                 "intensity": s.get("intensity"), "leak": s.get("leak"), "behavior": s.get("behavior")}
                for s in (turn.segments or []) if isinstance(s, dict)
            ]
            entry["warnings"] = list(turn.warnings or [])
            entry["error"] = ""
        except Exception as exc:  # noqa: BLE001
            entry.update(reply="", performance={}, segments=[], warnings=[],
                         error=f"{type(exc).__name__}: {exc}")
        entry["seconds"] = round(time.time() - started, 1)

        # ── text probes: expect/forbid are OR over their keyword lists ──
        reply = entry.get("reply", "")
        verdicts = []
        expects = turn_spec.get("expect") or []
        if expects:
            verdicts.append({"probe": "expect(any of " + "|".join(expects[:4]) + ")",
                             "ok": any(k in reply for k in expects)})
        for keyword in turn_spec.get("forbid", []):
            verdicts.append({"probe": f"forbid:{keyword}", "ok": keyword not in reply})
        entry["verdicts"] = verdicts

        # ── field audit on every emitted field ──
        if entry.get("performance"):
            found = field_audit.audit_turn(
                entry["performance"], capabilities=capabilities,
                polarity=turn_spec.get("polarity"), text=reply,
            )
            entry["fieldFindings"] = [f.__dict__ for f in found]
            field_findings.extend(entry["fieldFindings"])

        rows.append(entry)
        bad = [v["probe"] for v in verdicts if not v["ok"]]
        bad += [f"{f['field']}:{f['kind']}" for f in entry.get("fieldFindings", []) if not f["ok"]]
        flag = ("  ❌ " + ", ".join(bad[:3])) if bad else ""
        print(f"  [{index}/{len(spec['turns'])}] {entry['error'][:30] or reply[:52]}{flag}")

    series = field_audit.audit_series(rows) if rows else {"findings": [], "emotionHistogram": {}}
    out = {"scenario": name, "why": spec["why"], "turns": len(rows),
           "seconds": sum(r["seconds"] for r in rows),
           "errors": [r["error"] for r in rows if r["error"]],
           "textProbeFailures": [v for r in rows for v in r["verdicts"] if not v["ok"]],
           "textProbeTotal": sum(len(r["verdicts"]) for r in rows),
           "fieldFindings": field_findings,
           "fieldFailures": [f for f in field_findings if not f["ok"]],
           "series": series,
           "turnIds": []}
    (ROOT / ".tmp" / f"probe-{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf-8")
    return out


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", choices=tuple(SCENARIOS))
    parser.add_argument("--child", action="store_true", help="internal: run one scenario here")
    parser.add_argument("--arm", default=None, help="install a personality_ab protocol transform")
    args = parser.parse_args()

    if args.arm:
        personality_ab.install_arm(args.arm)
        print(f"  [arm installed: {args.arm}]")
    if args.child:
        name = (args.only or [None])[0]
        if name is None:
            parser.error("--child needs --only <one scenario>")
        result = await run_scenario(name, SCENARIOS[name])
        print("###RESULT###" + json.dumps(result, ensure_ascii=False))
        return 0

    names = args.only or list(SCENARIOS)
    report: dict[str, Any] = {}
    for name in names:
        print(f"\n########## {name}: {SCENARIOS[name]['why']}")
        started = time.time()
        proc = subprocess.run(
            [sys.executable, str(pathlib.Path(__file__)), "--child", "--only", name],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(ROOT),
        )
        payload = None
        for line in (proc.stdout or "").splitlines():
            if line.startswith("###RESULT###"):
                payload = json.loads(line[len("###RESULT###"):])
            elif line.strip():
                print("   ", line[:110])
        if payload is None:
            print(f"  !! child failed (exit {proc.returncode}): {(proc.stderr or '')[-300:]}")
            continue
        report[name] = payload
        print(f"  -> 文本探针 {payload['textProbeTotal'] - len(payload['textProbeFailures'])}"
              f"/{payload['textProbeTotal']} 通过；字段问题 {len(payload['fieldFailures'])}；"
              f"用时 {time.time() - started:.0f}s")

    (ROOT / ".tmp" / "probe-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8")

    print("\n==== 汇总 ====")
    total_fail = 0
    for name, data in report.items():
        fail = len(data["textProbeFailures"]) + len(data["fieldFailures"])
        total_fail += fail
        hist = data["series"].get("emotionHistogram", {})
        print(f"  {name:15s} 轮 {data['turns']:2d}  文本 {len(data['textProbeFailures'])}/{data['textProbeTotal']} 失败"
              f"  字段 {len(data['fieldFailures'])} 项  情绪 {hist}")
    print(f"\n合计失败项：{total_fail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
