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
    print(f"  segment-level hits: {total_hits}   distinct tags: {len(hits)}")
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


def build_payload(model: str, stats: dict) -> dict:
    """Machine-readable view of the same aggregates `render` prints.

    Kept as a function so the tests exercise it: the `--json` path used to read
    a key that had been renamed, and nothing caught it.
    """
    return {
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
    args = parser.parse_args()

    rows = _rows(pathlib.Path(args.db), max(1, args.limit))
    if not rows:
        print("no turns in the trace database")
        return 1
    stats = collect(rows)
    model = args.model or _active_model()
    if args.json:
        print(json.dumps(build_payload(model, stats), ensure_ascii=False, indent=2))
        return 0
    render(model, rows, stats)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
