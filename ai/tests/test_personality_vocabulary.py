"""Vocabulary contract for the personality layer.

The LLM is offered a closed vocabulary (emotions / behaviors / contextTags).
Before this file existed there was NO cross-layer lock on it, and the costs were
real, measured on 500 production turns (2026-09-11, `scripts/personality_report.py`):

  * 97 distinct contextTags arrived; only the 7 in `CONTEXT_TAGS` are actionable
    by the frontend policy — 89 were silently inert, including Chinese words the
    prompt explicitly says are ignored;
  * nothing counted that waste, so it went unnoticed for months.

The rules asserted here:
  1. the tag whitelist has exactly one source of truth and the prompt renders it;
  2. tags outside the vocabulary are COUNTED (one aggregated warning per turn),
     so the waste is queryable instead of invisible;
  3. backend-synthesised tags are never reported as model output;
  4. every model's configured `prompt_emotions` actually exists in EMOTIONS —
     `presentation_capabilities._snapshot_locked` drops unknown values SILENTLY,
     so a config typo would otherwise shrink her palette with no error.
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import sqlite3
import tempfile
import unittest

from app.interfaces.llm import LLMResponse
from app.runtime.character_intent import ATTENTIONS, CONTEXT_TAGS, EMOTIONS, SYSTEM_CONTEXT_TAGS
from app.runtime.character_turn import CharacterTurn, TurnInput
from app.runtime.prompt_compiler import PromptCompiler
from app.runtime.response_interpreter import ResponseInterpreter
from app.runtime.response_validator import ResponseValidator

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load_report_module():
    path = ROOT / "scripts" / "personality_report.py"
    spec = importlib.util.spec_from_file_location("personality_report", path)
    assert spec and spec.loader, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _segment(text: str, **overrides) -> dict:
    segment = {"text": text, "emotion": "neutral", "behavior": "speak"}
    segment.update(overrides)
    return segment


class TestContextTagVocabulary(unittest.TestCase):
    def test_output_protocol_renders_the_single_source_of_truth(self) -> None:
        protocol = PromptCompiler._output_protocol("Chinese", "happy, sad", "speak")
        expected = (
            "only lowercase English tags from {%s} are recognized directly" % ", ".join(CONTEXT_TAGS)
        )
        self.assertIn(expected, protocol)
        # The backend translates a few of the model's own mood words (see
        # character_intent._TAG_ALIASES), so the prompt must not claim that anything else
        # is ignored outright — that sentence would contradict the shipped behaviour.
        self.assertNotIn("anything else (including Chinese words) is ignored", protocol)

    def test_context_tags_are_lowercase_unique_and_hyphen_safe(self) -> None:
        self.assertTrue(CONTEXT_TAGS, "the whitelist must not be empty")
        self.assertEqual(len(set(CONTEXT_TAGS)), len(CONTEXT_TAGS), "duplicate tag")
        for tag in CONTEXT_TAGS:
            self.assertEqual(tag, tag.strip().lower(), f"{tag!r} must be lowercase/trimmed")
            self.assertNotIn("{", tag)

    def test_whitelisted_tags_do_not_warn(self) -> None:
        turn = CharacterTurn(input=TurnInput(text="你好"))
        response = LLMResponse(
            reply="嗯。",
            segments=[_segment("嗯。", emotion="happy", contextTags=list(CONTEXT_TAGS))],
        )
        interpreted = ResponseInterpreter().interpret(response, turn)
        self.assertEqual(
            [w for w in interpreted.warnings if w.startswith("context_tags_unrecognized")],
            [],
        )

    def test_unrecognized_tags_warn_once_per_turn(self) -> None:
        turn = CharacterTurn(input=TurnInput(text="你好"))
        response = LLMResponse(
            reply="嗯。好。",
            segments=[
                _segment("嗯。", emotion="happy", contextTags=["深夜", "praise", "whisper"]),
                _segment("好。", emotion="calm", contextTags=["深夜", "tsundere"]),
            ],
        )
        interpreted = ResponseInterpreter().interpret(response, turn)
        counted = [
            w for w in interpreted.warnings if w.startswith("context_tags_unrecognized")
        ]
        # 深夜 / praise / tsundere are unrecognized; whisper is whitelisted.
        # Aggregated to ONE warning: the flight recorder keeps only the first 20.
        self.assertEqual(counted, ["context_tags_unrecognized:3"])

    def test_backend_system_tags_are_not_reported_as_unrecognized(self) -> None:
        turn = CharacterTurn(input=TurnInput(text="你好"))
        response = LLMResponse(
            reply="嗯。",
            segments=[_segment("嗯。", contextTags=list(SYSTEM_CONTEXT_TAGS))],
        )
        interpreted = ResponseInterpreter().interpret(response, turn)
        self.assertEqual(
            [w for w in interpreted.warnings if w.startswith("context_tags_unrecognized")],
            [],
        )

    def test_recovery_path_only_emits_declared_system_tags(self) -> None:
        result = ResponseValidator().validate(
            "我今天真的很开心哦，谢谢你陪我聊这么久。",
            [],
            allowed_emotions=None,
            semantic_context="谢谢你",
        )
        tags = {
            str(tag).strip().lower()
            for segment in result.segments
            for tag in segment.get("contextTags") or []
        }
        self.assertTrue(tags, "recovery must tag its synthesised segments")
        self.assertLessEqual(
            tags, set(SYSTEM_CONTEXT_TAGS),
            "response_validator synthesised a tag that persona/report code does not know about",
        )

    def test_every_configured_prompt_emotion_exists(self) -> None:
        models = json.loads((ROOT / "config" / "live2d_models.json").read_text("utf-8"))
        self.assertTrue(models, "live2d_models.json is empty")
        for model, config in models.items():
            for emotion in (config or {}).get("prompt_emotions") or []:
                self.assertIn(
                    str(emotion).strip().lower(), EMOTIONS,
                    f"{model}: prompt_emotions contains {emotion!r}, which is not in EMOTIONS "
                    f"and would be dropped silently",
                )

    def test_emotions_match_the_canonical_vocabulary_file(self) -> None:
        """`config/emotion_vocabulary.json` is the single truth for the emotion SET.

        The frontend side asserts the same file, so its per-emotion tables cannot
        grow a key the backend cannot name. The VAD CALIBRATION is deliberately
        NOT unified: the backend table and the frontend copy differ in 63 of 69
        cells, so they are two independent calibrations and picking one would be
        inventing a truth — recorded as an open decision in the handoff doc §10.1.
        """
        payload = json.loads((ROOT / "config" / "emotion_vocabulary.json").read_text("utf-8"))
        canonical = payload["emotions"]
        self.assertEqual(len(canonical), len(set(canonical)), "duplicate entry")
        self.assertEqual(
            set(canonical), set(EMOTIONS),
            "EMOTIONS and config/emotion_vocabulary.json disagree — regenerate the file "
            "from EMOTIONS instead of editing either by hand",
        )


class TestSilentNormalisationIsCounted(unittest.TestCase):
    """③: coercions must be countable, not invisible.

    `ValidatedResponse.valid` says nothing about them and the turn trace stores
    only the RESULT, so a behavior the model actually emitted (`idle`) looked
    exactly like one it never sent. Measured 2026-09-11: attention was `user` on
    500/500 turns — without a counter there is no way to tell "the model always
    says user" from "the model's choice was thrown away".
    """

    def test_validator_counts_unknown_and_idle_behavior(self) -> None:
        result = ResponseValidator().validate(
            "好。嗯。",
            [
                {"text": "好。", "emotion": "happy", "behavior": "idle"},
                {"text": "嗯。", "emotion": "happy", "behavior": "wink"},
            ],
            allowed_emotions=None,
            semantic_context="",
        )
        self.assertIn("behavior_coerced:2", result.warnings)
        self.assertEqual([item["behavior"] for item in result.segments], ["speak", "speak"])

    def test_validator_counts_unknown_emotion(self) -> None:
        result = ResponseValidator().validate(
            "好。",
            [{"text": "好。", "emotion": "furious", "behavior": "speak"}],
            allowed_emotions=None,
            semantic_context="",
        )
        self.assertIn("emotion_coerced:1", result.warnings)
        self.assertEqual(result.segments[0]["emotion"], "neutral")

    def test_valid_intent_is_not_reported_as_coerced(self) -> None:
        result = ResponseValidator().validate(
            "好。",
            [{"text": "好。", "emotion": "happy", "behavior": "speak"}],
            allowed_emotions=None,
            semantic_context="",
        )
        self.assertEqual(result.warnings, [])

    def test_interpreter_counts_unknown_attention(self) -> None:
        turn = CharacterTurn(input=TurnInput(text="你好"))
        response = LLMResponse(
            reply="嗯。",
            segments=[
                {"text": "嗯。", "emotion": "happy", "behavior": "speak", "attention": "window"}
            ],
        )
        interpreted = ResponseInterpreter().interpret(response, turn)
        self.assertIn("attention_coerced:1", interpreted.warnings)
        self.assertEqual(interpreted.performance.attention, "user")

    def test_valid_attention_is_not_reported_as_coerced(self) -> None:
        turn = CharacterTurn(input=TurnInput(text="你好"))
        response = LLMResponse(
            reply="嗯。",
            segments=[
                {"text": "嗯。", "emotion": "happy", "behavior": "speak", "attention": "screen"}
            ],
        )
        interpreted = ResponseInterpreter().interpret(response, turn)
        self.assertNotIn("attention_coerced:1", interpreted.warnings)
        self.assertEqual(interpreted.performance.attention, "screen")


class TestCompoundEmotionPath(unittest.TestCase):
    """口是心非 rides the compound `surface>truth` form the protocol REQUIRES.

    Regression origin (measured 2026-09-12): `responses`/`performance` in 257
    completed turns contained **0** compound emotions, even though 70 turns of
    dialogue were plainly 口是心非 and the prompt spends a rule, a bullet and two
    of its four examples on demanding the compound form. Two layers destroyed it:

      1. `ResponseValidator` treated `pout>happy` as an unknown emotion and
         rewrote it to `neutral` BEFORE the interpreter could split it;
      2. `ResponseInterpreter` wrote back only `.emotion` from the parse,
         dropping the truth half.

    NOTE (do not over-read this fix): the earlier round already established that
    this model does not self-report the form in any prompt shape of three tried
    (see `_derive_tsundere_surface_and_leak`'s docstring), so this repairs a
    LATENT channel — it does not, by itself, make leaks fire. Leak firing still
    depends on the model complying, and on the deliberate precedence at
    `response_interpreter.py:83` for marker-carrying segments.
    """

    TEXT = "说、说一遍就够了啦，还故意再说一次……"  # no tsundere marker: the model's own leak must survive

    def _through_pipeline(self, emotion: str, allowed=None, text: str | None = None):
        text = text or self.TEXT
        validated = ResponseValidator().validate(
            text,
            [{"text": text, "emotion": emotion, "behavior": "speak",
              "attention": "user", "energy": 0.5, "intensity": 0.6}],
            allowed_emotions=allowed,
            semantic_context="",
        )
        interpreted = ResponseInterpreter().interpret(
            LLMResponse(reply=text, segments=validated.segments),
            CharacterTurn(input=TurnInput(text="你真可爱")),
        )
        return validated, interpreted

    def test_valid_compound_reaches_the_frontend_as_emotion_plus_leak(self) -> None:
        validated, interpreted = self._through_pipeline("pout>happy")
        self.assertEqual(validated.segments[0]["emotion"], "pout>happy")
        self.assertEqual(validated.warnings, [], "a valid protocol form is not a coercion")
        self.assertEqual(interpreted.performance.emotion, "pout")
        self.assertEqual(interpreted.performance.leak, "happy")

    def test_half_invalid_compound_is_still_rejected_and_counted(self) -> None:
        for bad in ("pout>nonexistent", "nonexistent>happy", "pout>", ">happy"):
            with self.subTest(emotion=bad):
                validated, interpreted = self._through_pipeline(bad)
                self.assertEqual(interpreted.performance.emotion, "neutral")
                self.assertIsNone(interpreted.performance.leak)
                self.assertEqual(validated.warnings, ["emotion_coerced:1"])

    def test_compound_outside_the_model_palette_is_dropped(self) -> None:
        # Only neutral/happy renderable: the truth half cannot be shown either.
        validated, interpreted = self._through_pipeline(
            "pout>happy", allowed=("neutral", "happy")
        )
        self.assertEqual(interpreted.performance.emotion, "neutral")
        self.assertIsNone(interpreted.performance.leak)
        self.assertEqual(validated.warnings, ["emotion_coerced:1"])

    def test_no_spurious_emotion_not_supported_warning_for_a_compound(self) -> None:
        _validated, interpreted = self._through_pipeline("pout>happy")
        self.assertEqual(
            [w for w in interpreted.warnings if w.startswith("emotion_not_supported")], []
        )

    def test_marker_segment_prefers_the_local_derivation_over_the_model(self) -> None:
        """CHARACTERIZATION of a deliberate precedence, not a bug.

        `response_interpreter.py:83` CLEARS the leak on any marker-carrying
        surface segment (neutral/pout/angry + 哼/才没有/笨蛋/…) and re-derives it
        only from a LATER positive segment. That is the 2026-09-05 "root cure":
        the model's own labels were found untrustworthy across three prompt
        variants. Consequence worth knowing: even now that a valid compound
        survives the validator, the model's truth half is DISCARDED on exactly
        the marker-carrying turns that are the most 口是心非 — the local marker
        set has the final say there.
        """
        lone = "哼，谁要谢谢你了。"
        validated, interpreted = self._through_pipeline("pout>happy", text=lone)
        self.assertEqual(validated.segments[0]["emotion"], "pout>happy")  # survived the validator
        self.assertEqual(interpreted.performance.emotion, "pout")  # surface kept
        self.assertIsNone(interpreted.performance.leak)  # model's truth half discarded
        # The warning fires even though nothing was derived from a later segment.
        self.assertIn("tsundere_leak_derived", interpreted.warnings)

    def test_marker_segment_re_derives_from_the_following_warm_segment(self) -> None:
        cold = "哼，谁要谢谢你了。"
        warm = "……不过，这次就勉强原谅你啦。"
        validated = ResponseValidator().validate(
            cold + warm,
            [
                {"text": cold, "emotion": "pout>happy", "behavior": "speak"},
                {"text": warm, "emotion": "happy", "behavior": "speak"},
            ],
            allowed_emotions=None,
            semantic_context="",
        )
        interpreted = ResponseInterpreter().interpret(
            LLMResponse(reply=cold + warm, segments=validated.segments),
            CharacterTurn(input=TurnInput(text="谢谢你")),
        )
        # Re-derived from the later segment, not taken from `pout>happy` — same
        # value here, but the provenance is the heuristics, not the model.
        self.assertEqual(interpreted.performance.leak, "happy")
        self.assertIn("tsundere_leak_derived", interpreted.warnings)


class TestExampleValuesAreTheRealAnchor(unittest.TestCase):
    """The worked examples, not the prose rules, are what the model copies.

    Evidence (2026-09-12, frozen-input A/B — 10 real user messages × 2 arms, same
    provider/persona/temperature; `.tmp/ab-example-energy.py`):
      * every example at `"energy":0.5` → replies landed on EXACTLY 0.5 in
        **62%** of segments, 3 distinct values (0.40–0.60);
      * examples varied to match each example's own mood → **29%**, 6 distinct
        values (0.35–0.70), mean unchanged (0.49 → 0.51);
      * control fields that were NOT touched stayed flat (intensity 62%→65%,
        attention 16/16 → 17/17 "user"), so the effect is attributable.
    """

    def _examples(self) -> str:
        return PromptCompiler._output_protocol("Chinese", "happy, sad", "speak").split(
            "10. Examples", 1
        )[1]

    def test_examples_demonstrate_a_range_of_energy(self) -> None:
        energies = re.findall(r'"energy":([0-9.]+)', self._examples())
        self.assertGreaterEqual(len(energies), 5, "the examples must keep carrying energy")
        self.assertGreaterEqual(
            len(set(energies)), 3,
            f"example energy values collapsed back to a constant: {energies} — "
            "that re-pins her energy (62% at exactly 0.5); see the A/B in the docstring",
        )

    def test_examples_demonstrate_a_range_of_intensity(self) -> None:
        """Landed 2026-09-12 from a measured arm (`intensity-spread-plausible`).

        Evidence (5-arm offline A/B, 6 inputs each, real LLM): the shipped flat-ish
        example set `0.6/0.4/0.5/0.6/0.4/0.4` left intensity pinned at exactly 0.5
        in **63.6%** of model segments (3 distinct values, range 0.40-0.50); this
        spread — each value justified by its own example's text — measured **16.7%**
        at 0.5 with **6** distinct values over **0.30-0.60**. Deleting the numeric
        anchor bands did NOT help (50%) and replacing them with relative language
        made it worse (54.5%), so the examples are the lever, not the prose.
        """
        values = re.findall(r'"intensity":([0-9.]+)', self._examples())
        self.assertEqual(len(values), 6, f"expected 6 example intensities, got {values}")
        self.assertGreaterEqual(
            len(set(values)), 5,
            f"example intensity values collapsed back to a near-constant: {values} — "
            "that re-pins her intensity (63.6% at exactly 0.5)",
        )
        self.assertLessEqual(
            values.count("0.5"), 1,
            f"at most one example may sit on 0.5 (it was the pinning magnet): {values}",
        )

    def test_attention_is_no_longer_asked_for(self) -> None:
        """`attention` left the protocol on 2026-09-16.

        It carried no rule of its own, appeared only inside the example literals,
        and measured `user` on 466/466 production segments — a control field with
        one observable value, paid for in output tokens on every single turn.
        The backend still defaults it to `user` for the gaze target the frontend
        reads, so what is worth locking now is the absence itself: if the field
        reappears in the protocol, something started asking for it again.
        """
        self.assertEqual(re.findall(r'"attention"', self._examples()), [])
        self.assertIn("user", ATTENTIONS)


class TestPersonalityReportAggregation(unittest.TestCase):
    """The report is the instrument used to judge the layer — lock its 口径.

    Both bugs found while building it were口径 bugs (segment-level tag hits
    reported as if they were turns; the model/heuristic split missing), so the
    aggregation itself needs a regression test.
    """

    def _write_db(self, path: pathlib.Path) -> None:
        conn = sqlite3.connect(str(path))
        conn.execute(
            "CREATE TABLE turn_traces (turn_id TEXT PRIMARY KEY, created_at REAL NOT NULL, "
            "phase TEXT NOT NULL, origin TEXT NOT NULL, summary TEXT NOT NULL, "
            "detail_json TEXT NOT NULL)"
        )
        rows = [
            (
                "turn-model", 100.0, "completed", "user", "hi",
                {
                    "performance": {"emotion": "happy", "leak": None, "behavior": "speak",
                                    "energy": 0.6, "intensity": 0.6},
                    "response": {"segments": [_segment("嗨", contextTags=["whisper"])]},
                    "warnings": [],
                },
            ),
            (
                "turn-heuristic", 200.0, "completed", "user", "hi",
                {
                    "performance": {"emotion": "neutral", "leak": "happy", "behavior": "speak",
                                    "energy": 0.5, "intensity": 0.5},
                    "response": {"segments": [_segment("嗯", contextTags=["semantic_recovery", "深夜"])]},
                    "warnings": ["assistant_reply_semantic_recovered"],
                },
            ),
        ]
        for turn_id, created, phase, origin, summary, detail in rows:
            conn.execute(
                "INSERT INTO turn_traces VALUES (?,?,?,?,?,?)",
                (turn_id, created, phase, origin, summary, json.dumps(detail, ensure_ascii=False)),
            )
        conn.commit()
        conn.close()

    def test_aggregates_hits_turns_and_provenance(self) -> None:
        module = _load_report_module()
        tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = tmp / "turns.db"
        self._write_db(db)
        rows = module._rows(db, 10)
        self.assertEqual(len(rows), 2)
        stats = module.collect(rows)

        self.assertEqual(stats["emotions"], {"happy": 1, "neutral": 1})
        self.assertEqual(stats["leak_turns"], 1)
        # provenance: the turn carrying a backend tag is attributed to the heuristic
        self.assertEqual(dict(stats["emotions_by_source"]["model"]), {"happy": 1})
        self.assertEqual(dict(stats["emotions_by_source"]["heuristic"]), {"neutral": 1})
        # hits and turns are reported separately: one hit, one turn
        self.assertEqual(stats["tag_hits"]["whisper"], 1)
        self.assertEqual(stats["tag_turns"]["whisper"], 1)
        self.assertEqual(stats["tag_hits"]["深夜"], 1)
        self.assertEqual(stats["warnings"]["assistant_reply_semantic_recovered"], 1)
        self.assertEqual(stats["segment_counts"][1], 2)

    def test_report_uses_the_shared_tag_vocabulary(self) -> None:
        module = _load_report_module()
        self.assertEqual(tuple(module.PROMPT_CONTEXT_TAGS), tuple(CONTEXT_TAGS))
        self.assertEqual(tuple(module.SYSTEM_CONTEXT_TAGS), tuple(SYSTEM_CONTEXT_TAGS))

    def test_json_payload_is_buildable_from_the_same_aggregates(self) -> None:
        """The `--json` path silently read a renamed key once — exercise it."""
        module = _load_report_module()
        tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = tmp / "turns.db"
        self._write_db(db)
        stats = module.collect(module._rows(db, 10))
        payload = module.build_payload("shirone", stats)
        self.assertEqual(payload["turns"], 2)
        self.assertEqual(payload["emotions"], {"happy": 1, "neutral": 1})
        self.assertEqual(payload["contextTags"]["whisper"], 1)
        self.assertEqual(payload["contextTagTurns"]["whisper"], 1)
        self.assertEqual(payload["emotionsBySource"]["heuristic"], {"neutral": 1})
        self.assertEqual(payload["leakTurns"], 1)
        # Must survive a round trip through json (the CLI does exactly this).
        self.assertEqual(json.loads(json.dumps(payload))["turns"], 2)


if __name__ == "__main__":
    unittest.main()
