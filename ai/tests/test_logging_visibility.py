"""The runtime chain must stay visible in production logs.

Regression origin (measured 2026-09-11, docs/memory-personality-audit-2026-09-10.md
§18): root sat at WARNING and only `bridge*` / `memory*` were routed explicitly, so
the whole runtime chain was invisible in production. That is why a mechanism which
HAD run (or had never run) looked identical — the emotion tier-3 fallback was
"unreachable AND indistinguishable from not wired" (§17.1).

The fix routes at the ROOT logger (`app/bridge/server.py:331`) so that a NEW
module cannot go dark just by being named something nobody thought to enumerate.
These tests hold that property in place: a module which raises its own level above
INFO, or switches propagation off, re-creates the blind spot.
"""
from __future__ import annotations

import logging
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP = ROOT / "app"

# Only the bridge owns a stream and may therefore opt out of propagation; it
# routes every other logger through the root handler on purpose.
PROPAGATION_ALLOWED = {"app/bridge/server.py"}

_LEVELS_ABOVE_INFO = {"WARNING", "ERROR", "CRITICAL", "WARN", "FATAL", "30", "40", "50"}


def _project_sources() -> list[pathlib.Path]:
    return sorted(path for path in APP.rglob("*.py") if "__pycache__" not in path.parts)


class TestLoggingVisibility(unittest.TestCase):
    def test_bridge_routes_the_root_logger_at_info(self) -> None:
        source = (ROOT / "app" / "bridge" / "server.py").read_text("utf-8")
        self.assertIn(
            "logging.getLogger().setLevel(logging.INFO)", source,
            "the root-INFO routing is what makes new modules visible; without it "
            "every logger outside bridge*/memory* is silently dropped",
        )
        self.assertIn("logging.getLogger().addHandler(_ch)", source)

    def test_no_project_module_silences_itself(self) -> None:
        offenders: list[str] = []

        def _lines(text: str):
            """Yield (line_number, line_text) for every line of a source file."""
            for index, line in enumerate(text.splitlines(), start=1):
                yield index, line

        for path in _project_sources():
            relative = path.relative_to(ROOT).as_posix()
            text = path.read_text("utf-8")
            for number, line in _lines(text):
                # The bridge deliberately quiets THIRD-PARTY chatter
                # (`for _noisy in (...)`: httpx/torch/…). That is the design, not
                # a blind spot — only project loggers must stay reachable.
                if "_noisy" in line:
                    continue
                for argument in re.findall(r"\.setLevel\(\s*([^)]*)\)", line):
                    # Match the level by NAME or NUMBER, whatever the receiver is
                    # called (verified against an aliased probe:
                    # `_l.setLevel(_l.WARNING)` used to slip through a regex that
                    # demanded the literal `logging.` prefix).
                    if any(
                        re.search(rf"\b{name}\b", argument) for name in _LEVELS_ABOVE_INFO
                    ):
                        offenders.append(
                            f"{relative}:{number} raises a level to {argument.strip()}"
                        )
                if re.search(r"logging\.disable\(", line):
                    offenders.append(f"{relative}:{number} logging.disable()")
                if re.search(r"\.propagate\s*=\s*False", line) and relative not in PROPAGATION_ALLOWED:
                    offenders.append(f"{relative}:{number} turns propagation off")
        self.assertEqual(
            offenders, [],
            "these would make a subsystem invisible in production logs again: "
            + "; ".join(offenders),
        )

    def test_deep_project_loggers_inherit_info_from_root(self) -> None:
        """Root at INFO is enough — children are NOTSET and inherit."""
        root = logging.getLogger()
        previous = root.level
        self.addCleanup(root.setLevel, previous)
        root.setLevel(logging.INFO)
        for name in (
            "app.runtime.steps.decision_step",
            "app.runtime.steps.emotion_step",
            "app.runtime.response_interpreter",
            "runtime.presentation",
            "memory.emotion_step",
        ):
            self.assertLessEqual(
                logging.getLogger(name).getEffectiveLevel(), logging.INFO,
                f"{name} would not reach the bridge stream at INFO",
            )


if __name__ == "__main__":
    unittest.main()
