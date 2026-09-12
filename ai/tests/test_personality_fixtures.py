"""Run the frozen fixture corpus inside the suite.

The corpus (`tests/fixtures/personality/`) freezes DETECTOR behaviour: each file
records one real turn and the check it tripped on 2026-09-12, plus clean controls.
A failure here means a detector moved — either it regressed, or the check was
written wrong and the fixture is telling the truth.
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load_runner():
    path = ROOT / "scripts" / "personality_fixture_run.py"
    spec = importlib.util.spec_from_file_location("personality_fixture_run", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["personality_fixture_run"] = module
    spec.loader.exec_module(module)
    return module


class TestFixtureCorpus(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = _load_runner()
        cls.results, cls.failures = cls.module.score()

    def test_corpus_exists_and_is_small_enough_to_review(self) -> None:
        self.assertGreaterEqual(len(self.results), 10, "the corpus looks truncated")
        self.assertLessEqual(len(self.results), 60, "an unreviewable corpus is not a corpus")

    def test_every_fixture_reproduces_its_recorded_check(self) -> None:
        self.assertEqual(self.failures, [], "detector behaviour moved: " + "; ".join(self.failures))

    def test_controls_are_present_and_clean(self) -> None:
        controls = [item for item in self.results if item["expects"] is None]
        self.assertGreaterEqual(len(controls), 2, "clean controls are what catch over-firing")
        for control in controls:
            self.assertEqual(control["fired"], [], f"{control['file']} started firing")


if __name__ == "__main__":
    unittest.main()
