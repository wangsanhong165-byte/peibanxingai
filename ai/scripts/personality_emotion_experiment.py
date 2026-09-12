"""The big field-content experiment: 32 labelled inputs x 2 arms (PROMOTED 2026-09-13).

Result: **the emotional range is robust to prompt wording — two attempts, both worse.**
  1. adding two "follow the moment" examples (calm-leaning) collapsed the range from
     4 distinct emotions to 2 and lost the correct joyful/sad answers;
  2. this arm — swapping the ORDER inside rule 6 so "what does this moment mean?" is
     asked before "is this 口是心非?" — moved pout from 66% to 75% and distinct emotions
     from 7 to 5, and turned the good-news inputs (joyful/surprised/happy in the control)
     into pout.

What the same runs DID establish (the useful part):
  * field CONTENT is apt: 90.6% of 128 graded items were "ideal", 0-1 "wrong"
    (scripts/personality_field_quality.py; the single "wrong" was my own band being too
     strict about energy during "我不想理你了");
  * the fields that carry NO content are elsewhere: `durationMs` is empty in 270/270
    production turns, `contextTags` in 172/270 — the frontend's variety knobs are starved,
    which is a far better explanation for "看起来机械" than the emotion label.

Frozen inputs: tests/fixtures/personality/emotion-inputs.json (32 labelled turns).

Arm A (control) = the shipped protocol.
Arm B = ONE variable changed: rule 6's order. It currently opens by asking "is this
口是心非?" — which primes the tsundere answer — and only then asks what the moment
means. Arm B asks what the moment means FIRST and makes the 口是心非 test second,
keeping the wording of both halves intact.

Measured before: pout is 54% of current-era production turns and top-4 emotions cover
97.7%, while the model offers 11. An earlier attempt (adding calm-leaning examples) made
it worse, so this experiment changes ordering only.

Run:
    python .tmp/emotion-experiment.py --arm control
    python .tmp/emotion-experiment.py --arm moment-first
"""
from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import personality_ab  # noqa: E402
import personality_field_quality as quality  # noqa: E402

INPUTS = json.loads((ROOT / ".tmp" / "emotion-inputs.json").read_text("utf-8"))

SHIPPED_OPEN = (
    'FIRST decide: is this 口是心非 (words contradict her true feeling — tsundere denial, '
    'forced indifference, hiding delight)? If YES, "emotion" MUST be the compound '
    '"surface>truth" — e.g. a flustered denial after praise is "pout>happy", NOT plain '
    'neutral. If sincere, "emotion" is the emotion alone. Then judge what the moment '
    'MEANS to the character:'
)
MOMENT_FIRST_OPEN = (
    'FIRST judge what the moment MEANS to the character — what is she actually feeling '
    'right now, given the situation rather than her habits? THEN ask whether she is hiding '
    'it: is this 口是心非 (words contradict her true feeling — tsundere denial, forced '
    'indifference, hiding delight)? If YES, "emotion" MUST be the compound "surface>truth" '
    '— e.g. a flustered denial after praise is "pout>happy", NOT plain neutral. If sincere, '
    '"emotion" is the emotion alone:'
)


def install_moment_first() -> None:
    """Swap the ORDER of the two questions inside rule 6 — nothing else."""
    from app.runtime.prompt_compiler import PromptCompiler

    original = PromptCompiler._output_protocol

    def transformed(language: str, emotions: str, behaviors: str) -> str:
        text = original(language, emotions, behaviors)
        assert SHIPPED_OPEN in text, "rule 6 changed; update this arm"
        return text.replace(SHIPPED_OPEN, MOMENT_FIRST_OPEN, 1)

    PromptCompiler._output_protocol = staticmethod(transformed)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--arm", choices=("control", "moment-first"), required=True)
    args = parser.parse_args()

    personality_ab.redirect_live_data(f"emotion-{args.arm}")
    from app.runtime.character_turn import TurnInput
    from app.runtime.runtime import CharacterRuntime

    personality_ab.pin_compiled_memory(pathlib.Path(f".tmp/ab-offline-emotion-{args.arm}"))
    if args.arm == "moment-first":
        install_moment_first()
    runtime = CharacterRuntime()

    rows = []
    for index, item in enumerate(INPUTS, start=1):
        entry = {"index": index, "user": item["user"], "polarity": item["polarity"],
                 "performance": {}, "reply": "", "segments": [], "error": ""}
        try:
            turn = await runtime.handle_turn(TurnInput(text=item["user"]))
            perf = turn.output.performance
            entry["reply"] = (turn.reply_text or "").strip()
            entry["performance"] = {
                "emotion": perf.emotion, "leak": perf.leak, "behavior": perf.behavior,
                "energy": perf.energy, "intensity": perf.intensity,
                "attention": perf.attention, "contextTags": list(perf.context_tags or ()),
                "durationMs": perf.duration_ms, "naturalVAD": perf.natural_vad,
            }
            entry["segments"] = [{"emotion": s.get("emotion"), "leak": s.get("leak")}
                                 for s in (turn.segments or []) if isinstance(s, dict)]
            entry["warnings"] = list(turn.warnings or [])
        except Exception as exc:  # noqa: BLE001
            entry["error"] = f"{type(exc).__name__}: {exc}"
        rows.append(entry)
        print(f"  [{index}/{len(INPUTS)}] {item['polarity']:13s} -> {entry['performance'].get('emotion')}"
              f"{' / ' + str(entry['performance'].get('behavior')) if entry['performance'] else ''}"
              f"{'  !! ' + entry['error'][:40] if entry['error'] else ''}")

    summary = quality.summarise(rows)
    out = ROOT / ".tmp" / f"emotion-{args.arm}.json"
    out.write_text(json.dumps({"rows": rows, "summary": summary}, ensure_ascii=False, indent=2), "utf-8")
    print(f"\n{args.arm}: ideal {summary['idealPct']}%  ok {summary['ok']}  wrong {summary['wrong']}"
          f"  （{summary['graded']} 项评分）")
    if summary["wrongExamples"]:
        print("  不该出现的例子:")
        for line in summary["wrongExamples"][:5]:
            print("   ", line)
    print(f"  空字段: {summary['emptyFields']}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
