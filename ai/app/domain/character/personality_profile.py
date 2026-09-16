"""Stable, structured character personality kept separate from learned user state."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any


_LIST_LIMIT = 12
_ITEM_LIMIT = 240
_RELATIONSHIP_LIMIT = 600
_TOTAL_LIMIT = 6_000

# The three relationship tiers are rendered ONE AT A TIME, chosen by the
# character's current affinity stage (ContextAssembler.relationship_stage).
#
# Rendering all three at once was the original behaviour and it was wrong on both
# axes: the model read three contradictory modes in the same block ("新关系：克制 /
# 亲密关系：坦率"), and a character at 亲密 paid tokens every turn for the two tiers
# that did not apply. Emitting one tier also makes the unused tiers free, so a card
# can describe all three stages without costing anything per turn.
#
# An empty stage means the relationship is unknown (no dynamic state yet); the
# cautious "new" tier is the safe default and keeps a no-argument ``to_prompt()``
# meaningful.
_TIER_BY_STAGE = {
    "陌生": "new",
    "初识": "new",
    "熟悉": "familiar",
    "亲密": "close",
    "挚友": "close",
}
_TIER_LABELS = (("new", "新关系"), ("familiar", "熟悉关系"), ("close", "亲密关系"))


def _items(value: Any, field: str) -> list[str]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise ValueError(f"personality_profile.{field} must be an array")
    result: list[str] = []
    seen: set[str] = set()
    for raw in value:
        item = " ".join(str(raw or "").split())[:_ITEM_LIMIT]
        key = item.casefold()
        if not item or key in seen:
            continue
        seen.add(key)
        result.append(item)
        if len(result) >= _LIST_LIMIT:
            break
    return result


def _object(value: Any, field: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"personality_profile.{field} must be an object")
    return value


def normalize_personality_profile(value: Any) -> dict[str, Any]:
    """Validate and normalize the optional character-owned personality profile."""
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError("personality_profile must be an object")

    speech = _object(value.get("speech_style"), "speech_style")
    preferences = _object(value.get("self_preferences"), "self_preferences")
    relationship = _object(value.get("relationship_style"), "relationship_style")
    normalized = {
        "values": _items(value.get("values"), "values"),
        "motivations": _items(value.get("motivations"), "motivations"),
        "speech_style": {
            "tone": _items(speech.get("tone"), "speech_style.tone"),
            "habits": _items(speech.get("habits"), "speech_style.habits"),
            "avoid": _items(speech.get("avoid"), "speech_style.avoid"),
        },
        "self_preferences": {
            "likes": _items(preferences.get("likes"), "self_preferences.likes"),
            "dislikes": _items(preferences.get("dislikes"), "self_preferences.dislikes"),
        },
        "relationship_style": {
            key: " ".join(str(relationship.get(key, "")).split())[:_RELATIONSHIP_LIMIT]
            for key in ("new", "familiar", "close")
        },
        "boundaries": _items(value.get("boundaries"), "boundaries"),
    }
    if len(str(normalized)) > _TOTAL_LIMIT:
        raise ValueError("personality_profile exceeds the supported size")
    if not any((
        normalized["values"],
        normalized["motivations"],
        any(normalized["speech_style"].values()),
        any(normalized["self_preferences"].values()),
        any(normalized["relationship_style"].values()),
        normalized["boundaries"],
    )):
        return {}
    return normalized


@dataclass(frozen=True)
class PersonalityProfile:
    """A stable role-owned profile; learned facts about the user never enter here."""

    data: dict[str, Any]

    @classmethod
    def from_value(cls, value: Any) -> "PersonalityProfile":
        return cls(normalize_personality_profile(value))

    @classmethod
    def from_card(cls, card: dict[str, Any]) -> "PersonalityProfile":
        try:
            return cls.from_value(card.get("personality_profile"))
        except ValueError:
            # Older imported packs are read defensively; the catalog remains the
            # strict write boundary for all newly saved cards.
            return cls({})

    def to_dict(self) -> dict[str, Any]:
        return deepcopy(self.data)

    def to_prompt(self, stage: str = "") -> str:
        if not self.data:
            return ""
        lines = ["[结构化稳定人格]"]

        def append(label: str, values: list[str]) -> None:
            if values:
                lines.append(f"- {label}：" + "；".join(values))

        append("价值观", self.data["values"])
        append("长期动机", self.data["motivations"])
        speech = self.data["speech_style"]
        append("语言气质", speech["tone"])
        append("语言习惯", speech["habits"])
        append("表达时避免", speech["avoid"])
        preferences = self.data["self_preferences"]
        append("角色自己的喜好", preferences["likes"])
        append("角色自己的反感", preferences["dislikes"])
        # Exactly one tier, chosen by the current stage (see _TIER_BY_STAGE).
        relationship = self.data["relationship_style"]
        tier_key = _TIER_BY_STAGE.get(stage, "new")
        for key, label in _TIER_LABELS:
            if key == tier_key and relationship[key]:
                lines.append(f"- {label}：{relationship[key]}")
        append("行为边界", self.data["boundaries"])
        lines.append("- 这些是角色的稳定倾向；不要混入从交互学习到的用户状态，也不要逐条复述。")
        return "\n".join(lines)
