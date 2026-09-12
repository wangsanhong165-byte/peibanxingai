"""Compare A/B arms produced by `personality_ab.py`.

Prints the target field's distribution per arm plus the fields that were NOT
touched, because an arm is only interpretable if the controls stayed put: in the
2026-09-12 energy experiment intensity (untouched) moved 62%->65%, which is how we
knew the effect was attributable.

Usage:
    python scripts/personality_ab_compare.py --arms landed intensity-bands template-intensity
    python scripts/personality_ab_compare.py --arms flat landed --json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import statistics
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_FIELDS = ("intensity", "energy", "attention", "leak")


def load(arm: str) -> list[dict]:
    path = ROOT / ".tmp" / f"ab-offline-{arm}.json"
    if not path.exists():
        raise SystemExit(f"missing {path} — run: python scripts/personality_ab.py --arm {arm}")
    return json.loads(path.read_text("utf-8"))


def segment_field(rows: list[dict], field: str, *, raw: bool = False) -> list:
    key = "raw_model_segments" if raw else "segments"
    return [
        s.get(field)
        for row in rows
        for s in row.get(key) or []
        if isinstance(s, dict) and s.get(field) is not None
    ]


def numeric(values: list) -> list[float]:
    return [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]


def summarize(rows: list[dict]) -> dict:
    out: dict = {"turns": len(rows), "failed": sum(1 for r in rows if r.get("error"))}
    for field in ("intensity", "energy"):
        for label, raw in (("post", False), ("raw", True)):
            values = numeric(segment_field(rows, field, raw=raw))
            if not values:
                continue
            pinned = sum(1 for v in values if abs(v - 0.5) < 1e-9)
            out[f"{field}.{label}"] = {
                "n": len(values),
                "pinned05": pinned,
                "pinnedPct": round(100 * pinned / len(values), 1),
                "distinct": len(set(values)),
                "min": min(values),
                "max": max(values),
                "mean": round(statistics.mean(values), 3),
            }
    attention = segment_field(rows, "attention")
    if attention:
        out["attention"] = dict(Counter(str(a) for a in attention))
    per_turn_energy = [
        (r.get("performance") or {}).get("energy") for r in rows if r.get("performance")
    ]
    per_turn_intensity = [
        (r.get("performance") or {}).get("intensity") for r in rows if r.get("performance")
    ]
    for label, values in (("perTurnEnergy", per_turn_energy), ("perTurnIntensity", per_turn_intensity)):
        nums = numeric([v for v in values if v is not None])
        if nums:
            pinned = sum(1 for v in nums if abs(v - 0.5) < 1e-9)
            out[label] = {"n": len(nums), "pinned05": pinned,
                          "pinnedPct": round(100 * pinned / len(nums), 1),
                          "distinct": len(set(nums))}
    emotions = Counter(str((r.get("performance") or {}).get("emotion")) for r in rows if r.get("performance"))
    if emotions:
        out["emotions"] = dict(emotions.most_common())
    leaks = sum(1 for r in rows if (r.get("performance") or {}).get("leak"))
    out["leakTurns"] = leaks
    raw_compounds = sum(
        1 for row in rows for s in row.get("raw_model_segments") or []
        if ">" in str((s or {}).get("emotion") or "")
    )
    post_compounds = sum(
        1 for row in rows for s in row.get("segments") or []
        if ">" in str((s or {}).get("emotion") or "")
    )
    out["compoundRaw"] = raw_compounds
    out["compoundPost"] = post_compounds
    warns: Counter = Counter()
    for row in rows:
        for item in row.get("warnings") or []:
            warns[str(item).split(":")[0]] += 1
    out["warnings"] = dict(warns.most_common(6))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", nargs="+", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    summaries = {arm: summarize(load(arm)) for arm in args.arms}
    if args.json:
        print(json.dumps(summaries, ensure_ascii=False, indent=2))
        return 0

    print(f"{'arm':20s} {'turns':>5s} {'inten.pin':>10s} {'inten.raw':>10s} "
          f"{'ener.pin':>9s} {'distinct(i)':>11s} {'attention':>18s} {'leak':>5s}")
    for arm, s in summaries.items():
        def pinned(key: str) -> str:
            block = s.get(key)
            return f"{block['pinnedPct']:.0f}%({block['n']})" if block else "n/a"
        distinct = s.get("intensity.post", {}).get("distinct", "-")
        attention = s.get("attention") or {}
        print(f"{arm:20s} {s['turns']:5d} {pinned('perTurnIntensity'):>10s} "
              f"{pinned('intensity.raw'):>10s} {pinned('perTurnEnergy'):>9s} "
              f"{str(distinct):>11s} {str(attention):>18s} {s['leakTurns']:5d}")
    print()
    for arm, s in summaries.items():
        detail = {k: v for k, v in s.items() if k.startswith(("intensity.", "energy."))}
        print(f"{arm}:")
        for key, block in detail.items():
            print(f"  {key:14s} n={block['n']:3d} pinned={block['pinnedPct']:5.1f}% "
                  f"distinct={block['distinct']:2d} range={block['min']:.2f}-{block['max']:.2f} "
                  f"mean={block['mean']}")
        if s.get("warnings"):
            print(f"  warnings: {s['warnings']}")
        print(f"  compound raw/post: {s['compoundRaw']}/{s['compoundPost']}　"
              f"（raw>0 而 post=0 是设计：复合情绪被拆成 surface+leak）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
