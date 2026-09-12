"""Production-faithful OFFLINE A/B: full pipeline, real LLM, frozen inputs.

PROMOTED from `.tmp/ab-offline.py` on 2026-09-12 — the same trap as
`.tmp/audit_pytest_plugin.py`: the most useful instrument of the round was sitting
in a gitignored scratch directory with no reference anywhere.

Why this exists: the earlier pilot sent only persona + protocol to the provider, so
it could not answer "does this happen under the REAL compiled prompt?" (which also
carries pinned/compiled memory, character state, emotion continuity, temporal
anchors and history). This harness drives `CharacterRuntime.handle_turn` — the same
entry point production uses — so the whole chain runs for real:
PromptCompiler -> provider -> ResponseValidator -> ResponseInterpreter ->
EmotionStep -> TurnRecorder.

Safety (mirrors tests/conftest.py:13-57 — a test suite once emptied the LIVE
compiled memory, see docs/personality-layer-handoff.md §5.3):
  * MEMORY_DB_PATH / SOULLINK_TURN_TRACE_DB are redirected into .tmp BEFORE any
    app import, because store.py builds its singleton at import time;
  * compiler._BASE_DIR and emotion_prototypes._CACHE_DIR are re-pinned the same
    way conftest does;
  * every arm runs in its OWN process with its OWN data dir, so memory / emotion /
    history state cannot bleed between arms;
  * LLM_PROVIDERS_PATH is deliberately NOT touched, so the REAL provider is used.

Arms:
  flat   = example `energy` values forced to 0.5 everywhere (the pre-2026-09-12
           shipped prompt) — the control.
  landed = the shipped prompt as it now stands.

`--legacy-validator` additionally restores the pre-2026-09-12 `_emotion_supported`
(plain `emotion in accepted_emotions`), which rewrote the protocol-required
compound `surface>truth` to `neutral` before the interpreter could split it. That
switch is how the 1:1:1 causal proof was obtained (raw compound -> post-pipeline
`neutral` -> `emotion_coerced:1`).

Usage (costs real LLM calls; 8 inputs ≈ 2-4 min):
    python scripts/personality_ab.py --arm flat   --inputs 8
    python scripts/personality_ab.py --arm landed --inputs 8
    python scripts/personality_ab.py --arm landed --legacy-validator --inputs 8

Results land in `.tmp/ab-offline-<arm>[-legacy].json`; compare them with
`.tmp/ab-raw-model.py` (raw model fields vs post-pipeline fields).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
FROZEN = ROOT / ".tmp" / "ab-frozen-inputs.json"


def redirect_live_data(arm: str) -> pathlib.Path:
    """Must run BEFORE importing app modules (store builds its singleton on import)."""
    sandbox = ROOT / ".tmp" / f"ab-offline-{arm}"
    (sandbox / "memory").mkdir(parents=True, exist_ok=True)
    os.environ["MEMORY_DB_PATH"] = str(sandbox / "memory" / "memory.db")
    os.environ["SOULLINK_TURN_TRACE_DB"] = str(sandbox / "turns.db")
    return sandbox


_EXAMPLE_ENERGY = re.compile(r'"energy":([0-9.]+)')
_EXAMPLE_INTENSITY = re.compile(r'"intensity":([0-9.]+)')

# The shipped intensity anchor bands — the middle band STARTS at 0.5, which is one
# candidate explanation for intensity landing on exactly 0.5 in 66% of 487
# production turns (energy had no such rule and was pinned at 74% until its
# EXAMPLES were varied; see §10.4).
_INTENSITY_RULE_SHIPPED = (
    "Intensity anchors: 0.2-0.3 faint/background mood; 0.5-0.6 clearly felt but "
    "controlled; 0.8-0.9 overwhelmed or bursting."
)
_INTENSITY_RULE_SHIFTED = (
    "Intensity anchors: 0.15-0.35 faint/background mood; 0.55-0.7 clearly felt but "
    "controlled; 0.85-1.0 overwhelmed or bursting."
)
# The schema template inside rule 3 is itself a worked example, and it hardcodes
# the value — a second, independent candidate explanation.
_TEMPLATE_SHIPPED = '"energy":0.5,"intensity":0.5,"contextTags":[]}],"tool_'
_TEMPLATE_SHIFTED = '"energy":0.5,"intensity":0.6,"contextTags":[]}],"tool_'


def _arm_landed(text: str) -> str:
    """Control: the shipped prompt, unchanged."""
    return text


def _arm_flat_energy(text: str) -> str:
    """Pre-2026-09-12 shipped state: every example energy back to 0.5."""
    assert _EXAMPLE_ENERGY.search(text), "no example energy literals found"
    return _EXAMPLE_ENERGY.sub('"energy":0.5', text)


def _arm_flat_intensity(text: str) -> str:
    """Null test: do the example intensity values matter at all for this field?"""
    assert _EXAMPLE_INTENSITY.search(text), "no example intensity literals found"
    return _EXAMPLE_INTENSITY.sub('"intensity":0.5', text)


# ── round-2 intensity experiments (2026-09-12) ──────────────────────────────
# The diagnosis showed the model hugs BAND BOUNDARIES and that the examples are
# load-bearing, yet the shipped range stays narrow (0.35-0.55) even after moving
# the magnet. These three arms isolate WHAT caps the range.
_INTENSITY_BULLET_SHIPPED = (
    "   - Intensity anchors: 0.2-0.3 faint/background mood; 0.5-0.6 clearly felt but "
    "controlled; 0.8-0.9 overwhelmed or bursting. Pick the anchor before writing the "
    "number; do not default to the same value every turn."
)
_INTENSITY_BULLET_NO_BANDS = (
    "   - Intensity: choose a level that matches how strongly the moment lands, then "
    "write the number; do not default to the same value every turn."
)
_INTENSITY_BULLET_RELATIVE = (
    "   - Intensity: most ordinary moments are mild; reserve the top of the range for "
    "genuine bursts and the bottom for moments that barely register. Pick the level "
    "before writing the number; do not default to the same value every turn."
)
# Spread examples, all INSIDE the shipped bands: this isolates "do the examples
# show the full range?" from "where are the band boundaries?".
_SPREAD_VALUES = ["0.85", "0.2", "0.55", "0.9", "0.25", "0.3"]
# Same experiment, but with values each example's own text actually justifies
# (flustered denial / soft follow-up / ordinary neutral / firm protest / relenting
# / warm comfort) — the 0.85/0.9 version above teaches "a mild protest is bursting",
# which is worse prompt content even if it measures better.
_SPREAD_VALUES_PLAUSIBLE = ["0.65", "0.25", "0.45", "0.7", "0.35", "0.6"]


def _replace_example_intensities(text: str, values: list[str]) -> str:
    rules, separator, examples = text.partition("10. Examples")
    assert separator, "the examples block moved; update this arm"
    counter = iter(values)

    def _next(match: re.Match) -> str:
        return f'"intensity":{next(counter, match.group(1))}'

    return rules + separator + _EXAMPLE_INTENSITY.sub(_next, examples)


def _arm_intensity_spread_examples(text: str) -> str:
    """Spread ONLY the example values (bands untouched)."""
    assert _EXAMPLE_INTENSITY.search(text), "no example intensity literals found"
    return _replace_example_intensities(text, _SPREAD_VALUES)


def _arm_intensity_no_bands(text: str) -> str:
    """Delete the numeric bands, keep the behavioural instruction."""
    assert _INTENSITY_BULLET_SHIPPED in text, "intensity bullet changed; update this arm"
    return text.replace(_INTENSITY_BULLET_SHIPPED, _INTENSITY_BULLET_NO_BANDS, 1)


def _arm_intensity_relative(text: str) -> str:
    """Replace the numeric bands with relative language (an alternative design)."""
    assert _INTENSITY_BULLET_SHIPPED in text, "intensity bullet changed; update this arm"
    return text.replace(_INTENSITY_BULLET_SHIPPED, _INTENSITY_BULLET_RELATIVE, 1)


def _arm_intensity_bands(text: str) -> str:
    """Move the bands so 0.5 is no longer a boundary (hypothesis 1)."""
    assert _INTENSITY_RULE_SHIPPED in text, "intensity anchor sentence changed; update this arm"
    return text.replace(_INTENSITY_RULE_SHIPPED, _INTENSITY_RULE_SHIFTED, 1)


def _arm_template_intensity(text: str) -> str:
    """Change ONLY the schema template's intensity literal (hypothesis 2)."""
    assert _TEMPLATE_SHIPPED in text, "schema template changed; update this arm"
    return text.replace(_TEMPLATE_SHIPPED, _TEMPLATE_SHIFTED, 1)


# Candidate FIX (two things at once on purpose — it cannot attribute, it only tests
# whether the goal "loosen the pinning" is reachable): move the example values into
# the shifted bands as well. Single pass with a mapping, so 0.5->0.6 cannot cascade
# into 0.6->0.65.
_INTENSITY_EXAMPLE_MAP = {"0.4": "0.3", "0.5": "0.6", "0.6": "0.65"}


def _arm_intensity_fix(text: str) -> str:
    """RETIRED 2026-09-12: its example mapping was authored against the PRE-landing
    values, so it no longer means what its name says.

    Superseded on purpose: the two components of that candidate were each measured
    ALONE (`intensity-bands` = 33% pinned, `intensity-spread-examples` = 20%), and
    the change that actually shipped is the spread. A stale arm that silently means
    something else is worse than no arm.
    """
    rules, separator, examples = text.partition("10. Examples")
    assert _INTENSITY_RULE_SHIPPED in rules, "intensity anchor sentence changed; update this arm"
    rules = rules.replace(_INTENSITY_RULE_SHIPPED, _INTENSITY_RULE_SHIFTED, 1)

    def _bump(match: re.Match) -> str:
        value = match.group(1)
        return f'"intensity":{_INTENSITY_EXAMPLE_MAP.get(value, value)}'

    return rules + separator + _EXAMPLE_INTENSITY.sub(_bump, examples)


def _arm_intensity_spread_plausible(text: str) -> str:
    """RETIRED 2026-09-12: its values are now the SHIPPED ones.

    Kept as documentation of what was measured, not as an arm: applied to the
    current prompt it is the identity transform, which the scope guard (rightly)
    rejects as "changed nothing". The shipped values are pinned instead by
    `tests/test_personality_vocabulary.py::TestExampleValuesAreTheRealAnchor`.
    """
    assert _EXAMPLE_INTENSITY.search(text), "no example intensity literals found"
    return _replace_example_intensities(text, _SPREAD_VALUES_PLAUSIBLE)



# REFUTED 2026-09-13: an arm that appended two calm-leaning examples to make the
# emotion follow the moment. A/B on 8 real inputs: control used 4 distinct emotions
# (joyful for good news, sad for a bereavement) while the treatment collapsed to 2
# (pout/calm) and LOST both correct cases. Removed rather than kept as dead weight;
# the evidence lives in docs/personality-live-probe-findings.md §1.6.

ARMS: dict[str, tuple[str, "Callable[[str], str]"]] = {
    "landed": ("shipped prompt (control)", _arm_landed),
    "flat": ("example energy -> 0.5", _arm_flat_energy),
    "flat-intensity": ("example intensity -> 0.5", _arm_flat_intensity),
    "intensity-bands": ("intensity anchor bands shifted off 0.5", _arm_intensity_bands),
    "template-intensity": ("schema template intensity 0.5 -> 0.6", _arm_template_intensity),
    "intensity-spread-examples": ("example intensity spread across the bands only", _arm_intensity_spread_examples),
    "intensity-no-bands": ("numeric intensity bands deleted", _arm_intensity_no_bands),
    "intensity-relative": ("numeric bands -> relative language", _arm_intensity_relative),
}


def install_arm(arm: str, legacy_validator: bool = False) -> None:
    """Apply ONE protocol transform, so an arm can only differ by that variable."""
    if legacy_validator:
        from app.runtime.response_validator import ResponseValidator

        ResponseValidator._emotion_supported = staticmethod(
            lambda emotion, accepted_emotions: emotion in accepted_emotions
        )
    if arm not in ARMS:
        raise SystemExit(f"unknown arm {arm!r}; known: {', '.join(ARMS)}")
    _description, transform = ARMS[arm]
    if transform is _arm_landed:
        return
    from app.runtime.prompt_compiler import PromptCompiler

    original = PromptCompiler._output_protocol  # staticmethod -> plain function

    def transformed(language: str, emotions: str, behaviors: str) -> str:
        return transform(original(language, emotions, behaviors))

    PromptCompiler._output_protocol = staticmethod(transformed)


def pin_compiled_memory(sandbox: pathlib.Path) -> None:
    from app.memory import compiler as memory_compiler
    from app.memory import emotion_prototypes

    memory_compiler._BASE_DIR = sandbox
    emotion_prototypes._CACHE_DIR = sandbox / "memory"


def frozen_inputs(limit: int) -> list[str]:
    if not FROZEN.exists():
        raise SystemExit(
            f"no frozen inputs at {FROZEN} — freeze a set first (they must be the SAME "
            "list for every arm, or the comparison is meaningless)"
        )
    return json.loads(FROZEN.read_text("utf-8"))[:limit]


def initiative_variants() -> dict[str, "Callable[[str], str]"]:
    """Arms for the initiative prompt, built FROM the shipped wording.

    The strings injected here are read out of `build_initiative_prompt(..., continue_thread=True)`
    at call time, so an arm can never drift from what the code actually ships.
    """
    from app.runtime.prompts import build_initiative_prompt

    rendered = build_initiative_prompt(
        "follow_up", "N", recent_conversation="H", language="zh", continue_thread=True
    ).splitlines()
    label = next(line for line in rendered if line.startswith("为什么会想说"))
    bridge_rules = [line for line in rendered
                    if line.strip().startswith("- 先接住") or line.strip().startswith("- 上面那句")]
    assert label and len(bridge_rules) == 2, "could not read the shipped continue_thread wording"

    def legacy(payload: str) -> str:
        """Verbatim replay of what production sent before the fix (the control)."""
        return payload

    def bridge(payload: str) -> str:
        """The shipped fix: the note becomes a reason, plus two bridging rules."""
        out: list[str] = []
        for line in payload.splitlines():
            if line.startswith("要提及的话题:"):
                note = line.split(":", 1)[1].strip()
                out.append(label.replace("N", note) if "N" in label else f"{label.split(':')[0]}: {note}")
            elif line.strip() == "- 自然说话，像你自己想说的那样":
                out.extend(bridge_rules)
                out.append(line)
            else:
                out.append(line)
        return "\n".join(out)

    def thread_only(payload: str) -> str:
        """The stronger fix under test: drop the note entirely and just continue."""
        return "\n".join(
            line for line in bridge(payload).splitlines()
            if not line.startswith("为什么会想说")
        )

    return {"legacy": legacy, "bridge": bridge, "thread-only": thread_only}


async def run_initiative(args) -> int:
    """Replay frozen REAL initiative payloads through the production entry point."""
    sandbox = redirect_live_data(args.initiative_arm)
    from app.runtime.character_turn import TurnInput, TurnOrigin
    from app.runtime.runtime import CharacterRuntime

    pin_compiled_memory(sandbox)
    payloads = json.loads(pathlib.Path(args.initiative_inputs).read_text("utf-8"))
    variants = initiative_variants()
    if args.initiative_arm not in variants:
        raise SystemExit(f"unknown initiative arm {args.initiative_arm!r}")
    transform = variants[args.initiative_arm]

    runtime = CharacterRuntime()
    results = []
    for index, item in enumerate(payloads, start=1):
        payload = transform(item["payload"])
        entry = {
            "initiativeArm": args.initiative_arm,
            "reference": item["reference"],
            "note": item["note"],
            "payload": payload,
            "error": "",
            "warnings": [],
        }
        try:
            turn = await runtime.handle_turn(TurnInput(text=payload, origin=TurnOrigin.INITIATIVE))
            entry["reply"] = (turn.reply_text or "")[:600]
            entry["response"] = {"text": turn.reply_text or ""}
            entry["segments"] = [
                {"emotion": s.get("emotion"), "energy": s.get("energy"),
                 "intensity": s.get("intensity")}
                for s in (turn.segments or []) if isinstance(s, dict)
            ]
            entry["performance"] = {
                "emotion": turn.output.performance.emotion,
                "energy": turn.output.performance.energy,
                "intensity": turn.output.performance.intensity,
            }
            entry["warnings"] = list(turn.warnings or [])
        except Exception as exc:  # noqa: BLE001
            entry["error"] = f"{type(exc).__name__}: {exc}"
        results.append(entry)
        print(f"  [{index}/{len(payloads)}] {entry['error'][:60] or entry.get('reply', '')[:60]}")

    out = ROOT / ".tmp" / f"ab-initiative-{args.initiative_arm}.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf-8")
    print(f"wrote {out}")
    return 0


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=tuple(ARMS), required=False,
                        help=" | ".join(f"{name}: {desc}" for name, (desc, _t) in ARMS.items()))
    parser.add_argument("--initiative-arm", choices=("legacy", "bridge", "thread-only"),
                        help="A/B the INITIATIVE prompt on frozen real payloads "
                             "(legacy = verbatim pre-fix replay)")
    parser.add_argument("--initiative-inputs",
                        default=str(ROOT / ".tmp" / "initiative-ab-inputs.json"))
    parser.add_argument("--legacy-validator", action="store_true")
    parser.add_argument("--inputs", type=int, default=8)
    args = parser.parse_args()

    if args.initiative_arm:
        return await run_initiative(args)
    if not args.arm:
        parser.error("either --arm or --initiative-arm is required")

    sandbox = redirect_live_data(args.arm + ("-legacy" if args.legacy_validator else ""))

    from app.runtime.character_turn import TurnInput
    from app.runtime.runtime import CharacterRuntime

    pin_compiled_memory(sandbox)
    install_arm(args.arm, args.legacy_validator)

    inputs = frozen_inputs(args.inputs)
    runtime = CharacterRuntime()

    # Spy on the provider so we can see the MODEL's raw segments — the pipeline
    # deliberately normalises them (validator then interpreter), and post-pipeline
    # values cannot tell "the model never sent a compound emotion" apart from
    # "it sent one and something ate it". That distinction is the whole question.
    raw_per_call: list[list[dict]] = []
    llm = runtime.providers.get("llm")
    if llm is not None:
        original_generate = llm.generate

        async def spy(messages, **kwargs):
            response = await original_generate(messages, **kwargs)
            raw_per_call.append([dict(s) for s in (response.segments or []) if isinstance(s, dict)])
            return response

        llm.generate = spy
    print(f"arm={args.arm} sandbox={sandbox} inputs={len(inputs)} raw_spy={llm is not None}")

    results = []
    for index, text in enumerate(inputs, start=1):
        started = time.time()
        before = len(raw_per_call)
        entry = {"arm": args.arm, "input": text, "error": "", "segments": [], "warnings": []}
        try:
            turn = await runtime.handle_turn(TurnInput(text=text))
            entry["reply"] = (turn.reply_text or "")[:500]
            entry["performance"] = {
                "emotion": turn.output.performance.emotion,
                "leak": turn.output.performance.leak,
                "behavior": turn.output.performance.behavior,
                "attention": turn.output.performance.attention,
                "energy": turn.output.performance.energy,
                "intensity": turn.output.performance.intensity,
                "contextTags": list(turn.output.performance.context_tags or ()),
            }
            entry["segments"] = [
                {"emotion": s.get("emotion"), "energy": s.get("energy"),
                 "intensity": s.get("intensity"), "leak": s.get("leak"),
                 "attention": s.get("attention")}
                for s in (turn.segments or []) if isinstance(s, dict)
            ]
            entry["warnings"] = list(turn.warnings or [])
        except Exception as exc:  # noqa: BLE001 — report the arm's failure, don't hide it
            entry["error"] = f"{type(exc).__name__}: {exc}"
        entry["seconds"] = round(time.time() - started, 2)
        entry["raw_model_segments"] = [
            {"emotion": s.get("emotion"), "energy": s.get("energy"),
             "intensity": s.get("intensity"), "attention": s.get("attention")}
            for call in raw_per_call[before:] for s in call
        ]
        results.append(entry)
        print(f"  [{index}/{len(inputs)}] {entry['error'][:70] or entry.get('performance', {}).get('emotion')} "
              f"({entry['seconds']}s)")

    # Output name MUST carry the legacy flag: the first version wrote both runs to
    # the same file and silently destroyed the clean arm's raw capture.
    suffix = "-legacy" if args.legacy_validator else ""
    out = ROOT / ".tmp" / f"ab-offline-{args.arm}{suffix}.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
