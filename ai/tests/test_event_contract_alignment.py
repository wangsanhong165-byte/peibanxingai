"""Every payload key the emitter sends must be declared in that event's contract.

Why this exists: the emitter began sending `speech_text`, `contracts/v3/events.py`
did not declare it, `PayloadModel` is `extra="forbid"`, and the ValidationError was
swallowed by TTSStep's broad `except` — the turn came back with no audio at all. The
pre-existing contract test only exercised `user.text` and a couple of hand-picked
payloads, so nothing compared what the emitter actually sends against what the
contract declares.

This is static (AST over the emitter source) on purpose: it covers every call site
rather than whichever paths a test happens to drive, and it fails at the moment
someone adds a key without declaring it — rather than in production, as silence.
"""

from __future__ import annotations

import ast
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from contracts.v3.events import EVENT_PAYLOAD_MODELS  # noqa: E402

EMITTER = pathlib.Path(__file__).resolve().parents[1] / "app" / "transport" / "emitter.py"

# Keys built programmatically before the model sees them under its own names.
IGNORED = {"sources"}


def _declared_fields(model) -> set[str]:
    fields: set[str] = set()
    for name, info in model.model_fields.items():
        fields.add(name)
        if info.alias:
            fields.add(str(info.alias))
    return fields


def _emitted_payloads() -> dict[str, set[str]]:
    tree = ast.parse(EMITTER.read_text(encoding="utf-8"))
    out: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) < 3:
            continue
        func = node.func
        if getattr(func, "attr", getattr(func, "id", "")) != "_event":
            continue
        event_arg, payload_arg = node.args[1], node.args[2]
        if not isinstance(event_arg, ast.Constant) or not isinstance(payload_arg, ast.Dict):
            continue
        keys = {
            str(key.value)
            for key in payload_arg.keys
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        }
        out.setdefault(str(event_arg.value), set()).update(keys)
    return out


def test_every_emitted_payload_key_is_declared() -> None:
    emitted = _emitted_payloads()
    assert emitted, "no _event(...) payload literals found — the parser or the emitter changed"

    problems: list[str] = []
    for event, keys in sorted(emitted.items()):
        model = EVENT_PAYLOAD_MODELS.get(event)
        if model is None:
            problems.append(f"{event}: no such event in the contract")
            continue
        extra = {k for k in keys if k not in _declared_fields(model) and k not in IGNORED}
        if extra:
            problems.append(
                f"{event}: emitter sends undeclared {sorted(extra)}; "
                f"contract declares {sorted(_declared_fields(model))}"
            )

    assert not problems, (
        "an undeclared payload key is rejected by PayloadModel(extra='forbid') at "
        "runtime, and the exception surfaces as a dead turn rather than a clear error:\n  "
        + "\n  ".join(problems)
    )
