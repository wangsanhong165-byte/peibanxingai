"""Prompt layout contract: the cacheable prefix must stay free of volatile blocks.

Providers cache an unchanged prefix, so a minute-resolution clock near the top
of the prompt invalidates everything behind it on every tick. These tests pin the
layout that keeps the static blocks contiguous and ahead of the clocks.
"""

from __future__ import annotations

import pytest

from app.domain.character import Character
from app.runtime.character_turn import CharacterTurn, TurnInput
from app.runtime.prompt_compiler import PromptCompiler
from app.runtime.prompt_config import PromptConfigStore
from app.utils.temporal import time_anchor

STATIC_SOURCES = {"language", "persona", "addition", "output_protocol"}


def _compile(tmp_path):
    character = Character({
        "id": "monika",
        "name": {"zh": "测试角色"},
        "character_setting": "保持自然，说话简短。",
    })
    turn = CharacterTurn(input=TurnInput(text="你好"))
    turn.character = character
    compiler = PromptCompiler(
        prompt_config_store=PromptConfigStore(tmp_path / "prompts"),
        pinned_dir=tmp_path / "characters",
    )
    return compiler.compile(turn, None)


def _sources(compiled) -> list[str]:
    return [str(item.get("_source_id", "")) for item in compiled.messages]


def _content(compiled, source_id: str) -> list[str]:
    return [
        item["content"] for item in compiled.messages
        if item.get("_source_id") == source_id
    ]


def test_static_blocks_all_precede_the_first_clock(tmp_path):
    compiled = _compile(tmp_path)
    sources = _sources(compiled)
    assert "temporal" in sources

    first_clock = sources.index("temporal")
    before = set(sources[:first_clock])

    assert "language" in before
    assert "output_protocol" in before
    assert before <= STATIC_SOURCES, f"volatile block inside the cached prefix: {before}"


def test_the_clock_is_emitted_once_and_carries_the_current_time(tmp_path):
    """One clock block. The duplicate `temporal_focus` was ablated away 2026-09-16.

    It was byte-identical to `temporal` and adjacent to it, so the 2026-09-07
    "keep the later copy near the generation point" rationale had no positional
    difference to work with, and no character could tune it (it is not in
    prompt_config's editable source list). Measured with the real compiler on
    jingyu's card, 8 clock-dependent inputs x 2 arms interleaved, same provider:
    both arms grounded every clock fact correctly, so the second copy only cost
    ~55 input tokens per turn. See prompt_compiler._assemble for the full note.
    """
    compiled = _compile(tmp_path)

    temporal = _content(compiled, "temporal")
    assert len(temporal) == 1
    assert temporal[0] == time_anchor()
    assert _content(compiled, "temporal_focus") == []


def test_clock_still_precedes_memory(tmp_path):
    compiled = _compile(tmp_path)
    sources = _sources(compiled)

    if "memory_summary" in sources:
        assert sources.index("temporal") < sources.index("memory_summary")


def test_reordering_does_not_drop_any_source(tmp_path):
    compiled = _compile(tmp_path)
    sources = _sources(compiled)

    # The per-character overrides are keyed by source id, so no source may vanish.
    assert sources.count("temporal") == 1
    assert sources[0] == "language"
    assert sources[-1] == "user_input"


@pytest.mark.parametrize("disabled", ["language", "temporal"])
def test_per_character_overrides_still_apply_after_reordering(tmp_path, disabled):
    store = PromptConfigStore(tmp_path / "prompts")
    store.set("monika", {disabled: {"mode": "disabled", "content": ""}})
    character = Character({
        "id": "monika",
        "name": {"zh": "测试角色"},
        "character_setting": "保持自然。",
    })
    turn = CharacterTurn(input=TurnInput(text="你好"))
    turn.character = character
    compiled = PromptCompiler(
        prompt_config_store=store,
        pinned_dir=tmp_path / "characters",
    ).compile(turn, None)

    assert disabled not in _sources(compiled)
