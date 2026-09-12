"""Machine-enforce "one variable per arm".

The A/B harness is only interpretable if each arm changes EXACTLY one thing, and a
transform that silently does nothing (or something extra) produces a null result
that looks like a finding. Both failure modes happened on 2026-09-12:

  * `_INTENSITY_EXAMPLE_MAP` used a regex with no capture group, so `match.group(1)`
    raised IndexError inside prompt compilation — and the harness's per-turn
    try/except turned all six turns into instant "neutral" rows. Six wasted LLM
    calls and a garbage dataset that looked like an answer.
  * A "flat" arm that no longer matches its anchor would silently be a copy of the
    control.

These tests apply every arm to the REAL protocol with no LLM involved and assert
exactly which regions each arm is allowed to touch.
"""
from __future__ import annotations

import importlib.util
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load():
    sys.path.insert(0, str(ROOT / "scripts"))
    path = ROOT / "scripts" / "personality_ab.py"
    spec = importlib.util.spec_from_file_location("personality_ab", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["personality_ab"] = module
    spec.loader.exec_module(module)
    return module


BASE_ARM = "landed"


def _regions(module, text: str) -> dict:
    """The parts of the protocol an arm is allowed to differ in."""
    rules, _, examples = text.partition("10. Examples")
    band = re.search(r"Intensity anchors:[^\n]*", rules)
    return {
        "band": band.group(0) if band else "",
        "energyExamples": tuple(re.findall(r'"energy":([0-9.]+)', examples)),
        "intensityExamples": tuple(re.findall(r'"intensity":([0-9.]+)', examples)),
        "template": module._TEMPLATE_SHIPPED in rules,
    }


# arm -> the regions it is ALLOWED to change (everything else must be identical)
ALLOWED: dict[str, set[str]] = {
    "landed": set(),
    "flat": {"energyExamples"},
    "flat-intensity": {"intensityExamples"},
    "intensity-bands": {"band"},
    "template-intensity": {"template"},
    "intensity-spread-examples": {"intensityExamples"},
    "intensity-no-bands": {"band"},
    "intensity-relative": {"band"},
}


class TestArms(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = _load()
        from app.runtime.prompt_compiler import PromptCompiler

        cls.base = PromptCompiler._output_protocol("Chinese", "happy, sad", "speak")
        cls.base_regions = _regions(cls.module, cls.base)

    def test_every_arm_has_a_declared_scope(self) -> None:
        self.assertEqual(
            set(self.module.ARMS), set(ALLOWED),
            "a new arm was added without declaring which regions it may change",
        )

    def test_each_arm_changes_only_its_declared_regions(self) -> None:
        for arm, (_desc, transform) in self.module.ARMS.items():
            with self.subTest(arm=arm):
                out = transform(self.base)  # must not raise (the IndexError bug)
                regions = _regions(self.module, out)
                changed = {key for key in regions if regions[key] != self.base_regions[key]}
                self.assertEqual(
                    changed, ALLOWED[arm],
                    f"{arm} changed {sorted(changed)}, declared {sorted(ALLOWED[arm])}",
                )

    def test_landed_is_byte_identical(self) -> None:
        _desc, transform = self.module.ARMS[BASE_ARM]
        self.assertEqual(transform(self.base), self.base)

    def test_landed_examples_are_pinned_by_the_vocabulary_test(self) -> None:
        """The intensity spread shipped 2026-09-12 belongs to production now.

        Its arm was retired (applied to the landed prompt it is the identity
        transform, which the scope guard rejects as "changed nothing"); the shipped
        values are pinned in `test_personality_vocabulary.py` instead. This test
        records the hand-off so the retirement is a decision, not an omission.
        """
        self.assertNotIn("intensity-spread-plausible", self.module.ARMS)
        self.assertNotIn("intensity-fix", self.module.ARMS)


if __name__ == "__main__":
    unittest.main()
