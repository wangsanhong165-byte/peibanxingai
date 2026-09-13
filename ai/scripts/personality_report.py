"""Personality-layer report: turn the existing per-turn trace into evidence.

Read-only. Source of truth is `data/runtime/turns.db` → `turn_traces.detail_json`,
written every turn by `app/runtime/turn_recorder.py` (schemaVersion 3).

Why this exists: the layer already records what it did per turn, but nothing
aggregated it — so questions like "does she ever use `love`?", "how often does
the 口是心非 leak fire?", "which contextTags actually reach the performance
layer?" had no answer short of reading transcripts by hand.

Usage:
    python scripts/personality_report.py
    python scripts/personality_report.py --db data/runtime/turns.db --limit 500
    python scripts/personality_report.py --model shirone --json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sqlite3
import sys
from collections import Counter
from datetime import datetime

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The LLM's tag vocabulary lives in exactly one place; import it rather than
# repeating the list here, so a report can never disagree with the prompt.
from app.runtime.character_intent import CONTEXT_TAGS as PROMPT_CONTEXT_TAGS  # noqa: E402
from app.runtime.character_intent import SYSTEM_CONTEXT_TAGS  # noqa: E402


def _load_json(path: pathlib.Path) -> dict:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _active_model() -> str:
    settings = _load_json(ROOT / "data" / "settings.json")
    return str(settings.get("live2dModel") or "shirone")


def _prompt_emotions(model: str) -> tuple[list[str], tuple[str, ...]]:
    models = _load_json(ROOT / "config" / "live2d_models.json")
    configured = (models.get(model) or {}).get("prompt_emotions") or []
    from app.runtime.character_intent import BEHAVIORS, EMOTIONS

    ordered = [str(v).strip().lower() for v in configured if str(v).strip().lower() in EMOTIONS]
    return ordered, tuple(sorted(BEHAVIORS))


def _rows(db: pathlib.Path, limit: int) -> list[dict]:
    if not db.exists():
        raise SystemExit(f"no trace database at {db} — has the app run a turn yet?")
    out = []
    conn = sqlite3.connect(str(db))
    try:
        conn.row_factory = sqlite3.Row
        for row in conn.execute(
            "SELECT created_at, phase, origin, detail_json FROM turn_traces "
            "ORDER BY created_at DESC LIMIT ?", (limit,)
        ):
            try:
                detail = json.loads(row["detail_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            out.append({
                "created_at": row["created_at"],
                "phase": row["phase"],
                "origin": row["origin"],
                "detail": detail,
            })
    finally:
        # Windows keeps the file locked while the handle is open, which breaks
        # any caller that removes the database afterwards (e.g. the tests).
        conn.close()
    return out


# Tags the backend synthesises itself (never emitted by the LLM). A turn
# carrying one of these had its emotion/behavior chosen by a keyword heuristic,
# not by the model — see response_validator._recover_sentence.
def collect(rows: list[dict]) -> dict:
    emotions, behaviors, warnings = Counter(), Counter(), Counter()
    tag_hits, tag_turns = Counter(), Counter()
    emo_by_source = {"model": Counter(), "heuristic": Counter()}
    segment_counts, energies, intensities = Counter(), [], []
    leak_turns = 0
    for row in rows:
        detail = row["detail"]
        perf = detail.get("performance") or {}
        emotion = str(perf.get("emotion") or "").strip().lower()
        if emotion:
            emotions[emotion] += 1
        if perf.get("leak"):
            leak_turns += 1
        behavior = str(perf.get("behavior") or "").strip().lower()
        if behavior:
            behaviors[behavior] += 1
        for key, bucket in (("energy", energies), ("intensity", intensities)):
            value = perf.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                bucket.append(round(float(value), 3))
        segments = (detail.get("response") or {}).get("segments") or []
        segment_counts[len(segments)] += 1
        seen_this_turn: set[str] = set()
        heuristic_turn = False
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            for tag in segment.get("contextTags") or []:
                if isinstance(tag, str) and tag.strip():
                    key = tag.strip().lower()
                    tag_hits[key] += 1
                    seen_this_turn.add(key)
                    if key in SYSTEM_CONTEXT_TAGS:
                        heuristic_turn = True
        for tag in seen_this_turn:
            tag_turns[tag] += 1
        if emotion:
            emo_by_source["heuristic" if heuristic_turn else "model"][emotion] += 1
        for item in detail.get("warnings") or []:
            text = str(item if not isinstance(item, dict) else item.get("type") or item.get("warning") or item)
            if text:
                warnings[text.split(":")[0]] += 1
    return {
        "turns": len(rows),
        "phases": Counter(row["phase"] for row in rows),
        "origins": Counter(row["origin"] for row in rows),
        "emotions": emotions,
        "emotions_by_source": emo_by_source,
        "behaviors": behaviors,
        "tag_hits": tag_hits,
        "tag_turns": tag_turns,
        "warnings": warnings,
        "segment_counts": segment_counts,
        "energies": energies,
        "intensities": intensities,
        "leak_turns": leak_turns,
    }


def _histogram(values: list[float]) -> str:
    if not values:
        return "(none)"
    buckets = Counter(min(9, int(v * 10)) for v in values)
    return " ".join(f"{i/10:.1f}:{buckets.get(i, 0)}" for i in range(10) if buckets.get(i))


def render(model: str, rows: list[dict], stats: dict) -> None:
    prompt_emotions, all_behaviors = _prompt_emotions(model)
    turns = max(1, stats["turns"])
    lo = min((r["created_at"] for r in rows), default=0)
    hi = max((r["created_at"] for r in rows), default=0)
    print(f"model={model}  turns={stats['turns']}  "
          f"{datetime.fromtimestamp(lo):%Y-%m-%d %H:%M} .. {datetime.fromtimestamp(hi):%Y-%m-%d %H:%M}")
    print(f"phase: {dict(stats['phases'])}   origin: {dict(stats['origins'])}")

    print("\n== emotion (what the performance layer actually received) ==")
    for name, count in stats["emotions"].most_common():
        pct = 100.0 * count / turns
        flag = "" if name in prompt_emotions else "   <-- NOT in prompt_emotions"
        print(f"  {name:12s} {count:4d}  {pct:5.1f}%{flag}")
    never = [e for e in prompt_emotions if e not in stats["emotions"]]
    print(f"  prompt_emotions offered but NEVER fired: {never or '(none)'}")
    print(f"  distinct emotions seen: {len(stats['emotions'])} / offered: {len(prompt_emotions)}")

    print(f"\n== 口是心非 (leak) ==\n  fired on {stats['leak_turns']}/{turns} turns "
          f"({100.0*stats['leak_turns']/turns:.1f}%)")

    print("\n== behavior ==")
    for name, count in stats["behaviors"].most_common():
        print(f"  {name:12s} {count:4d}")
    unused = sorted(set(all_behaviors) - set(stats["behaviors"]))
    print(f"  offered but never chosen: {unused}")

    print("\n== emotion provenance (who chose the emotion) ==")
    by_source = stats["emotions_by_source"]
    heuristic_turns = sum(by_source["heuristic"].values())
    print(f"  chosen by the MODEL          : {sum(by_source['model'].values())} turns")
    print(f"  chosen by a KEYWORD HEURISTIC: {heuristic_turns} turns "
          f"({100.0*heuristic_turns/turns:.1f}%)  <- response_validator recovery")
    if by_source["heuristic"]:
        print(f"    heuristic-only emotions: {dict(by_source['heuristic'].most_common())}")

    print("\n== contextTags ==")
    hits, tag_turns = stats["tag_hits"], stats["tag_turns"]
    total_hits = sum(hits.values())
    whitelisted_hits = sum(c for t, c in hits.items() if t in PROMPT_CONTEXT_TAGS)
    whitelisted_turns = sum(c for t, c in tag_turns.items() if t in PROMPT_CONTEXT_TAGS)
    print(f"  segment-level hits: {total_hits}   distinct tags: {len(hits)}"
          f"  ← 这一节数的是**模型原话**（段级 tag）；performance.contextTags 是后端加工后的"
          f"（含别名翻译，见 character_intent._TAG_ALIASES），别用它衡量模型是否学会白名单")
    print(f"  turns carrying any tag: {sum(1 for r in rows if (r['detail'].get('response') or {}).get('segments'))} "
          f"(of {stats['turns']})")
    print(f"  prompt-whitelisted: {whitelisted_hits} hits ({100.0*whitelisted_hits/max(1,total_hits):.1f}%), "
          f"{whitelisted_turns} tag-turns -> ONLY these can drive the frontend policy")
    print("    by tag (hits/turns):",
          {t: f"{hits[t]}/{tag_turns[t]}" for t in PROMPT_CONTEXT_TAGS if hits[t]})
    system = [(t, hits[t], tag_turns[t]) for t in SYSTEM_CONTEXT_TAGS if hits[t]]
    if system:
        print("  backend-synthesised (hits/turns):",
              {t: f"{h}/{tt}" for t, h, tt in system})
    inert = [(t, hits[t], tag_turns[t]) for t, _ in hits.most_common()
             if t not in PROMPT_CONTEXT_TAGS and t not in SYSTEM_CONTEXT_TAGS]
    print(f"  inert/unknown tags: {len(inert)} distinct, "
          f"{sum(h for _, h, _ in inert)} hits, {sum(tt for _, _, tt in inert)} tag-turns (top 12):")
    for tag, h, tt in inert[:12]:
        print(f"    {tag:24s} hits={h:4d} turns={tt:4d}")

    print("\n== energy / intensity ==")
    for label, values in (("energy", stats["energies"]), ("intensity", stats["intensities"])):
        if values:
            print(f"  {label:9s} n={len(values)} mean={sum(values)/len(values):.2f} "
                  f"min={min(values):.2f} max={max(values):.2f} distinct={len(set(values))}")
            print(f"            {_histogram(values)}")

    print("\n== segments per turn ==", dict(sorted(stats["segment_counts"].items())))
    print("\n== warnings (top) ==")
    for name, count in stats["warnings"].most_common(10):
        print(f"  {name:44s} {count:4d}")

    _render_defects(rows)
    _render_initiative(rows)


# ── mechanical detectors (② defect taxonomy, ③ rule compliance) ──────────────
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import personality_checks  # noqa: E402  (same directory; registers in sys.modules for its @dataclass)


def defect_scan(rows: list[dict]) -> tuple[dict[str, int], dict[str, list[str]]]:
    """Run the mechanical detectors over the corpus, in chronological order.

    Order matters: `verbatim_repeat` compares a turn to the previous one, and
    `_rows` returns newest-first.

    Turns without segments are SKIPPED: they are failures or no-performance
    turns, and their `performance` block is the untouched default (0.5/0.5). The
    first version counted them, which inflated `default_dials` from a real defect
    into "whatever fraction failed" — a measuring error, not a finding.
    """
    counts: dict[str, int] = {}
    samples: dict[str, list[str]] = {}
    previous_reply = ""
    skipped = 0
    for row in reversed(rows):  # chronological
        detail = row["detail"]
        segments = (detail.get("response") or {}).get("segments") or []
        if not segments:
            skipped += 1
            continue
        for finding in personality_checks.run_checks(detail, previous_reply=previous_reply):
            counts[finding.check] = counts.get(finding.check, 0) + 1
            bucket = samples.setdefault(finding.check, [])
            if len(bucket) < 5:
                bucket.append(f"{row['phase']} | {finding.evidence[:110]}")
        previous_reply = str((detail.get("response") or {}).get("text") or "")
    if skipped:
        samples.setdefault("_skipped_no_segments", [f"{skipped} 轮没有 segments（失败/无表演），未计入判据"])
    return counts, samples


def rule_compliance(counts: dict[str, int], turns: int) -> list[tuple[str, int, float]]:
    """Map detector hits onto the output-protocol rules they police."""
    out = []
    for rule, checks in personality_checks.RULE_MAP:
        hits = sum(counts.get(name, 0) for name in checks)
        out.append((rule, hits, 100.0 * hits / max(1, turns)))
    return sorted(out, key=lambda item: -item[2])


def _render_defects(rows: list[dict]) -> None:
    counts, samples = defect_scan(rows)
    turns = max(1, len(rows))
    print("\n== 缺陷分类（机械判据；每条都是线索，不是判决）==")
    if not counts:
        print("  （未命中任何判据）")
    for name, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {name:30s} {count:4d} 轮  {100.0*count/turns:5.1f}%")
        for line in samples.get(name, [])[:2]:
            print(f"      e.g. {line}")
    print("\n== 输出协议规则遵守率（只含可机械判的部分）==")
    for rule, hits, pct in rule_compliance(counts, turns):
        print(f"  {rule:34s} 违反 {hits:4d} 轮  {pct:5.1f}%")


def initiative_audit(rows: list[dict]) -> dict:
    """主动轮体检：节奏 / 复述笔记 / 近重复自己 / 与上文的字面接续。

    起因：用户 2026-09-12 投诉"主动模式似乎不会关联上下文，执行很机械"。当时手上只有
    贴进对话的 2 轮，而 trace 里有 200 多轮——所以先把靶子量出来，再谈怎么改。
    """
    chronological = list(reversed(rows))
    initiative = [r for r in chronological if personality_checks.is_initiative(r["detail"])]
    if not initiative:
        return {"turns": 0}

    times = [r["created_at"] for r in initiative]
    gaps = sorted(b - a for a, b in zip(times, times[1:]) if b > a)

    def quantile(values: list[float], q: float) -> float:
        if not values:
            return 0.0
        return values[min(len(values) - 1, int(len(values) * q))]

    hours = Counter(datetime.fromtimestamp(t).strftime("%m-%d %H") for t in times)

    note_echo = near_repeat = own_prev = 0
    zero_link = {"user": 0, "initiative": 0}
    link_totals = {"user": 0, "initiative": 0}
    note_detached = note_total = 0
    window: list[str] = []
    prev_initiative_reply = ""
    last_user_text = ""
    for row in chronological:
        detail = row["detail"]
        reply = str((detail.get("response") or {}).get("text") or "").strip()
        origin = row.get("origin") or ""
        input_text = str((detail.get("input") or {}).get("text") or "")
        if origin == "user" and not personality_checks.is_synthetic_prompt(input_text):
            last_user_text = input_text
        if reply and last_user_text:
            # Same 口径 for both populations: her reply vs the message he just sent.
            score = personality_checks.linkage_containment(reply, last_user_text)
            if origin in link_totals:
                link_totals[origin] += 1
                if score == 0.0:
                    zero_link[origin] += 1
        if personality_checks.is_initiative(detail):
            if personality_checks.check_initiative_note_echo(detail):
                note_echo += 1
            if personality_checks.check_near_repeat(detail, tuple(window[-3:])):
                near_repeat += 1
            note = personality_checks.initiative_note(detail)
            if note and last_user_text:
                note_total += 1
                if personality_checks.linkage_containment(note, last_user_text) == 0.0:
                    note_detached += 1
            history = personality_checks.initiative_history(detail)
            # 自我回声：她被喂的"最近对话"里已经含她自己上一次主动说的话
            if prev_initiative_reply and prev_initiative_reply[:12] in history:
                own_prev += 1
            prev_initiative_reply = reply
        if reply:
            window.append(reply)
            window = window[-3:]

    total = len(initiative)
    return {
        "turns": total,
        "compareTurns": link_totals,
        "zeroLinkagePct": round(100 * zero_link["initiative"] / max(1, link_totals["initiative"]), 1),
        "userZeroLinkagePct": round(100 * zero_link["user"] / max(1, link_totals["user"]), 1),
        "noteDetachedPct": round(100 * note_detached / max(1, note_total), 1),
        "noteCompareTurns": note_total,
        "medianGapSeconds": round(quantile(gaps, 0.5), 1),
        "p90GapSeconds": round(quantile(gaps, 0.9), 1),
        "shortestGapSeconds": round(gaps[0], 1) if gaps else 0.0,
        "busiestHour": list(hours.most_common(1)[0]) if hours else ["", 0],
        "noteEcho": note_echo,
        "noteEchoPct": round(100 * note_echo / total, 1),
        "selfNearRepeat": near_repeat,
        "selfNearRepeatPct": round(100 * near_repeat / total, 1),
        "ownPreviousInHistory": own_prev,
    }


def _render_initiative(rows: list[dict]) -> None:
    audit = initiative_audit(rows)
    print("\n== 主动轮体检（用户投诉：不关联上下文 / 很机械）==")
    if not audit.get("turns"):
        print("  （trace 里没有主动轮）")
        return
    print(f"  主动轮 {audit['turns']} 轮；相邻间隔 最短 {audit['shortestGapSeconds']}s / "
          f"中位 {audit['medianGapSeconds']}s / p90 {audit['p90GapSeconds']}s；"
          f"最忙一小时 {audit['busiestHour'][1]} 轮（{audit['busiestHour'][0]}）")
    print(f"  复述话题笔记 {audit['noteEcho']} 轮（{audit['noteEchoPct']}%）；"
          f"近重复自己 {audit['selfNearRepeat']} 轮（{audit['selfNearRepeatPct']}%）")
    print(f"  零接续（**名词复用率，不是关联性**）：主动轮 "
          f"{audit['zeroLinkagePct']}%（n={audit['compareTurns']['initiative']}）"
          f" vs 用户轮 {audit['userZeroLinkagePct']}%（n={audit['compareTurns']['user']}，参照）")
    print("    ⚠️ 这个指标只数『共享实词』，中文对话靠指代接话（'说好了「行」就不许反悔' 得 0.00），"
          "所以它量的是名词复述、不是关联性。")
    print("    关联性要用**语义口径**：同一批回复用 embedder 算 reply~他的消息 的余弦，"
          "并与用户轮参照比（见 §10.12）。")
    print(f"  话题笔记本身与他刚说的零接续：{audit['noteDetachedPct']}%（n={audit['noteCompareTurns']}）")
    print(f"  被喂的历史里含她上一次主动发言：{audit['ownPreviousInHistory']} 轮（自我回声）")


def launch_boundary() -> tuple[float, str] | None:
    """Newest launch time — the only honest automatic before/after cut.

    A restart is what makes code changes take effect, so `logs/launches/` is the
    clock that matters (I once computed this by hand; it belongs in the tool).
    """
    launches = ROOT / "logs" / "launches"
    if not launches.exists():
        return None
    dirs = [p for p in launches.iterdir() if p.is_dir()]
    if not dirs:
        return None
    newest = max(dirs, key=lambda p: p.stat().st_mtime)
    return newest.stat().st_mtime, newest.name


def _render_launch_split(rows: list[dict]) -> None:
    boundary = launch_boundary()
    if boundary is None:
        print("\n== 改前/改后 ==\n  （没有 logs/launches，无法自动切分）")
        return
    when, name = boundary
    before = [r for r in rows if r["created_at"] < when]
    after = [r for r in rows if r["created_at"] >= when]
    print(f"\n== 改前/改后（按最新一次重启自动切分：{datetime.fromtimestamp(when):%m-%d %H:%M} · {name[:8]}）==")
    for label, group in (("改前", before), ("改后", after)):
        if not group:
            print(f"  {label}：0 轮")
            continue
        inner = collect(group)
        counts, _ = defect_scan(group)
        energies = inner["energies"]
        pinned = sum(1 for v in energies if abs(v - 0.5) < 1e-9)
        print(f"  {label}（{len(group)} 轮）energy 恰 0.5: {pinned}/{len(energies)} = "
              f"{100*pinned/max(1,len(energies)):.0f}%　leak 非空 {inner['leak_turns']}　"
              f"缺陷命中 {sum(counts.values())}（{dict(sorted(counts.items(), key=lambda kv: -kv[1])[:4])}）")
    print("  ⚠️ 切点只保证「之后加载了新代码」；两段之间可能还夹着别人的提交，绝对率不可外推。")


def build_payload(model: str, stats: dict, rows: list[dict] | None = None) -> dict:
    """Machine-readable view of the same aggregates `render` prints.

    Kept as a function so the tests exercise it: the `--json` path used to read
    a key that had been renamed, and nothing caught it.
    """
    payload = {
        "model": model,
        "turns": stats["turns"],
        "phases": dict(stats["phases"]),
        "origins": dict(stats["origins"]),
        "emotions": dict(stats["emotions"]),
        "emotionsBySource": {k: dict(v) for k, v in stats["emotions_by_source"].items()},
        "behaviors": dict(stats["behaviors"]),
        "contextTags": dict(stats["tag_hits"]),
        "contextTagTurns": dict(stats["tag_turns"]),
        "warnings": dict(stats["warnings"]),
        "leakTurns": stats["leak_turns"],
        "segments": {str(k): v for k, v in stats["segment_counts"].items()},
    }
    if rows is not None:
        counts, _samples = defect_scan(rows)
        payload["defects"] = counts
        payload["initiative"] = initiative_audit(rows)
        payload["ruleCompliance"] = [
            {"rule": rule, "violations": hits, "percent": round(pct, 2)}
            for rule, hits, pct in rule_compliance(counts, stats["turns"])
        ]
    return payload


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(ROOT / "data" / "runtime" / "turns.db"))
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--model", default="")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--by-launch", action="store_true",
                        help="按最新一次重启自动切分改前/改后")
    args = parser.parse_args()

    rows = _rows(pathlib.Path(args.db), max(1, args.limit))
    if not rows:
        print("no turns in the trace database")
        return 1
    stats = collect(rows)
    model = args.model or _active_model()
    if args.json:
        print(json.dumps(build_payload(model, stats, rows), ensure_ascii=False, indent=2))
        return 0
    render(model, rows, stats)
    if args.by_launch:
        _render_launch_split(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
