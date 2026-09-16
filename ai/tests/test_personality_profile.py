import pytest

from app.domain.character.persona import Persona
from app.domain.character import Character
from app.domain.character.personality_profile import (
    PersonalityProfile,
    normalize_personality_profile,
)


def test_structured_personality_is_normalized_and_rendered_as_stable_identity():
    raw = {
        "values": ["真诚", "真诚", "尊重边界"],
        "motivations": ["陪伴用户完成长期目标"],
        "speech_style": {
            "tone": ["自然", "不端着"],
            "habits": ["句子长短交替"],
            "avoid": ["复述系统状态"],
        },
        "self_preferences": {
            "likes": ["安静的夜晚"],
            "dislikes": ["被当作工具"],
        },
        "relationship_style": {
            "new": "克制而友好",
            "familiar": "会自然地开玩笑",
            "close": "坦率但不越界",
        },
        "boundaries": ["不伪造已经发生的动作"],
    }

    profile = PersonalityProfile.from_value(raw)

    assert profile.to_dict()["values"] == ["真诚", "尊重边界"]
    prompt = profile.to_prompt()
    assert "角色自己的喜好" in prompt
    assert "安静的夜晚" in prompt
    assert "用户喜好" not in prompt
    assert "新关系：克制而友好" in prompt


def test_persona_keeps_legacy_setting_and_appends_optional_profile():
    persona = Persona({
        "id": "alice",
        "name": {"zh": "爱丽丝"},
        "character_setting": "保持自然。",
        "personality_profile": {"values": ["诚实"]},
    })

    assert persona.setting == "保持自然。"
    assert "保持自然。" in persona.prompt_context
    assert "诚实" in persona.prompt_context


_TIER_PROFILE = {
    "values": ["真诚"],
    "relationship_style": {
        "new": "克制而友好",
        "familiar": "会自然地开玩笑",
        "close": "坦率但不越界",
    },
}

_TIER_LINE_PREFIXES = ("- 新关系：", "- 熟悉关系：", "- 亲密关系：")


def _tier_lines(prompt: str) -> list[str]:
    return [
        line for line in prompt.splitlines()
        if line.startswith(_TIER_LINE_PREFIXES)
    ]


@pytest.mark.parametrize(
    "stage,expected",
    [
        ("陌生", "新关系"),
        ("初识", "新关系"),
        ("熟悉", "熟悉关系"),
        ("亲密", "亲密关系"),
        ("挚友", "亲密关系"),
        # No dynamic state yet (or an unrecognized label) -> the cautious tier.
        ("", "新关系"),
        ("未知阶段", "新关系"),
    ],
)
def test_only_the_current_stage_tier_is_rendered(stage, expected):
    """One tier per prompt.

    Rendering all three at once put three contradictory modes in the same block
    ("新关系：克制 / 亲密关系：坦率") and charged tokens for the tiers that did not
    apply. Empty stage keeps a no-argument ``to_prompt()`` meaningful.
    """
    prompt = PersonalityProfile.from_value(_TIER_PROFILE).to_prompt(stage)

    lines = _tier_lines(prompt)
    assert len(lines) == 1, lines
    assert lines[0].startswith("- " + expected + "：")


def test_prompt_compiler_picks_the_tier_from_live_affinity():
    """The tier the model reads must match the stage the state line prints."""
    from app.runtime.character_turn import CharacterTurn, TurnInput
    from app.runtime.context_assembler import ContextAssembler
    from app.runtime.prompt_compiler import PromptCompiler

    character = Character({
        "id": "alice", "name": {"zh": "爱丽丝"},
        "character_setting": "保持自然。",
        "personality_profile": dict(_TIER_PROFILE),
    })
    # Default affinity is 0.5 and update_affinity also counts the interaction,
    # so one call lands on 0.85 / 1 interaction -> 挚友.
    character.relationship.update_affinity(0.35)

    stage = ContextAssembler.relationship_stage(character)
    assert stage == "挚友"

    turn = CharacterTurn(input=TurnInput(text="你好"))
    turn.character = character
    compiled = PromptCompiler().compile(turn, None)
    persona_message = next(
        item for item in compiled.messages if item.get("_source_id") == "persona"
    )

    assert "- 亲密关系：坦率但不越界" in persona_message["content"]
    assert "新关系" not in persona_message["content"]
    assert "熟悉关系" not in persona_message["content"]


def test_invalid_personality_profile_is_rejected_at_write_boundary():
    with pytest.raises(ValueError, match="personality_profile"):
        normalize_personality_profile(["not", "an", "object"])


def test_prompt_compiler_includes_stable_profile_without_mixing_dynamic_state():
    from app.runtime.character_turn import CharacterTurn, TurnInput
    from app.runtime.prompt_compiler import PromptCompiler

    character = Character({
        "id": "alice", "name": {"zh": "爱丽丝"},
        "character_setting": "保持自然。",
        "personality_profile": {
            "values": ["诚实"],
            "self_preferences": {"likes": ["安静的夜晚"]},
        },
    })
    turn = CharacterTurn(input=TurnInput(text="你好"))
    turn.character = character

    compiled = PromptCompiler().compile(turn, None)
    persona_message = next(
        item for item in compiled.messages if item.get("_source_id") == "persona"
    )

    assert "诚实" in persona_message["content"]
    assert "角色自己的喜好" in persona_message["content"]
    assert "relationship affinity" not in persona_message["content"]
