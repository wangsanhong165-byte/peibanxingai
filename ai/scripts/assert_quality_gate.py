"""Fail CI when Runtime replay metrics exceed declared thresholds.

Two things this used to get wrong, both fixed 2026-09-12:

1. `persona_score` was the scenario file's own declared value echoed back through
   the replay, so `--min-persona-score` could never fail. The gate now REFUSES to
   pass when the metrics say `persona_source != "measured"` — a run without
   `--judge` is reported as vacuous instead of green.
2. Thresholds had to be typed on every invocation, so in practice nobody ran it.
   They now default to `tests/scenarios/quality_gate.yaml` (CLI still overrides).

Usage:
  python scripts/assert_quality_gate.py --metrics .tmp/replay_metrics.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DEFAULTS_PATH = Path(__file__).resolve().parents[1] / "tests" / "scenarios" / "quality_gate.yaml"


def load_thresholds(path: Path = DEFAULTS_PATH) -> dict:
    """Declared thresholds; kept in one place so a run needs no arguments."""
    import yaml

    if not path.exists():
        raise SystemExit(f"threshold file missing: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {
        "max_p95_latency_ms": float(data.get("max_p95_latency_ms", 60000)),
        "max_repeat_rate": float(data.get("max_repeat_rate", 0.2)),
        "min_persona_score": float(data.get("min_persona_score", 3.5)),
        "require_measured_persona": bool(data.get("require_measured_persona", True)),
    }


def evaluate_quality_gate(
    metrics: dict,
    *,
    max_p95_latency_ms: float,
    max_repeat_rate: float,
    min_persona_score: float,
    require_measured_persona: bool = True,
) -> list[str]:
    failures = []
    if float(metrics.get("p95_latency_ms", 0)) > max_p95_latency_ms:
        failures.append("p95_latency_ms")
    if float(metrics.get("reply_exact_repeat_rate", 0)) > max_repeat_rate:
        failures.append("reply_exact_repeat_rate")
    # A declared-only persona score is not evidence: refusing here is the whole
    # point of the fix, so it is listed as its own failure.
    if require_measured_persona and metrics.get("persona_source") != "measured":
        failures.append("persona_score_not_measured")
    elif float(metrics.get("persona_score", 0)) < min_persona_score:
        failures.append("persona_score")
    if float(metrics.get("error_count", 0)) > 0:
        failures.append("turn_errors")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--metrics", required=True)
    parser.add_argument("--thresholds", default=str(DEFAULTS_PATH))
    parser.add_argument("--max-p95-latency-ms", type=float)
    parser.add_argument("--max-repeat-rate", type=float)
    parser.add_argument("--min-persona-score", type=float)
    parser.add_argument("--allow-declared-persona", action="store_true",
                        help="explicitly accept an unmeasured persona score (dev only)")
    args = parser.parse_args()

    thresholds = load_thresholds(Path(args.thresholds))
    if args.max_p95_latency_ms is not None:
        thresholds["max_p95_latency_ms"] = args.max_p95_latency_ms
    if args.max_repeat_rate is not None:
        thresholds["max_repeat_rate"] = args.max_repeat_rate
    if args.min_persona_score is not None:
        thresholds["min_persona_score"] = args.min_persona_score
    if args.allow_declared_persona:
        thresholds["require_measured_persona"] = False

    metrics = json.loads(Path(args.metrics).read_text(encoding="utf-8"))
    failures = evaluate_quality_gate(metrics, **thresholds)
    print(f"thresholds: {json.dumps(thresholds, ensure_ascii=False)}")
    print(f"metrics:    {json.dumps(metrics, ensure_ascii=False)}")
    if failures:
        print("quality gate failed: " + ", ".join(failures))
        return 1
    print("quality gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
