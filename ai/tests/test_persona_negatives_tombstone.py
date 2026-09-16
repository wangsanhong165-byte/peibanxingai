"""Tombstone: monika's four "don't" constraints stay OUT of the prompt.

What happened
-------------
`config/characters/monika/character.json` carried a hand-authored `rules.avoid`
list that no code read:

    "反复谈论存在的意义", "贬低其他角色或人", "表现出病态依赖",
    "每轮都提 Just Monika", "Markdown"

On 2026-09-16 the dead `facts`/`rules` cleanup found it and, judging it "authored
intent with no consumer", moved the four character-specific entries into
`personality_profile.boundaries` — activating them for the first time. That was
wrong, and this file exists so it is not repeated.

Why activating them was wrong (measured)
----------------------------------------
1. **The model already does not do these things.** Across every character's
   assistant replies in the live log (2450 rows at the time of writing):
   自称 AI/程序/助手 — 0, 谈论存在的意义 — 0, "Just Monika" — 1 (0.08% of monika's
   1226 replies). A constraint against behaviour that does not occur buys nothing.
2. **This project already decided this way, on evidence.** `docs/llm-payload-slimming-handoff.md:456`
   and `docs/llm-prompt-overhaul-2026-09-16.md:12` record deleting protocol rule 5
   (a "forbidden list") precisely because it was a pure negative constraint that
   banned things the model never emitted, citing the standing rule "提示词不加否定约束".
3. **Naming a forbidden behaviour makes it salient**, and for monika it points
   straight at the frame her card works to avoid: `character_setting` opens with
   "You're just a regular person having a conversation with me. No acting, no
   persona — keep it real." Four negations about existential talk and the
   "Just Monika" meme pull against exactly that.
4. **"不贬低其他角色或人" also suppresses legitimate teasing.** The crude grep that
   justified it matched jingyu's in-character "笨蛋" banter with the user. A rule
   like that makes her less like herself, which is the opposite of the goal.
5. Her card already carries all four intents POSITIVELY: "keep it real",
   "a hint of possessiveness, but you express it playfully, never crossing the
   line", and "Backstory (know it, don't volunteer it)".

So the intents are covered, the negatives are not needed, and they are not free:
every one of them is paid for on every turn.

What these tests protect
------------------------
The removed dead fields stay removed, and those four strings do not reappear in
any prompt-bearing field of any shipped card.
"""

import json
from pathlib import Path

import pytest

CARDS = Path(__file__).resolve().parents[1] / "config" / "characters"
SHIPPED = ("jingyu", "alice", "monika")

# The exact strings that must not reach a prompt. Not a style heuristic: a trait
# description may legitimately contain 不 ("宁可先嫌弃再答应，也不直白示好"), so a
# regex would misfire. These four are the ones measured as unnecessary above.
RETIRED_CONSTRAINTS = (
    "反复谈论存在的意义",
    "贬低其他角色或人",
    "表现出病态依赖",
    "Just Monika",
)


def _card(character_id: str) -> dict:
    return json.loads((CARDS / character_id / "character.json").read_text("utf-8"))


@pytest.mark.parametrize("character_id", SHIPPED)
def test_dead_card_fields_stay_dead(character_id):
    """`identity` and `rules` had no reader; re-adding them re-adds dead weight."""
    card = _card(character_id)
    assert "identity" not in card
    assert "rules" not in card


@pytest.mark.parametrize("character_id", SHIPPED)
def test_retired_negative_constraints_do_not_reach_any_prompt_field(character_id):
    card = _card(character_id)
    persona_text = json.dumps(card.get("personality_profile") or {}, ensure_ascii=False)
    setting = str(card.get("character_setting") or "")
    for constraint in RETIRED_CONSTRAINTS:
        assert constraint not in persona_text, (
            f"{character_id}: {constraint!r} is back in personality_profile — see this "
            "file's docstring for why it was removed (measured unnecessary, and it "
            "names behaviour her card already steers away from positively)"
        )
        assert constraint not in setting


@pytest.mark.parametrize("character_id", SHIPPED)
def test_a_card_that_names_a_voice_pack_does_not_also_copy_it(character_id):
    """A card carries `voice_id`; the pack owns the name, transcript and language.

    Measured 2026-09-16: all three shipped cards also carried a COPY of one pack's
    values — jingyu's Japanese (`qiong`) card held monika's English reference line
    and `prompt_lang: "en"`. Those copies are not inert. `_reference_card` wrote
    them at creation time, `update_character` rewrites `voice_id` without
    refreshing them (app/character/catalog.py:192-203), and
    `speech_language.spoken_language` reads the card's `prompt_lang` as a FALLBACK
    when the pack cannot be resolved. So a stale copy can flip a character into
    asking the model to write its spoken line in the wrong language — which for a
    voice whose weights are another language is not an accent problem, it is the
    English-prose-under-a-Japanese-voice silence incident of 2026-09-16.
    """
    card = _card(character_id)
    tts = card.get("tts") or {}
    assert tts.get("voice_id"), f"{character_id} is a reference-mode card"
    for field in ("voice", "prompt_text", "prompt_lang"):
        assert field not in tts, (
            f"{character_id}: tts.{field} duplicates the referenced voice pack. "
            "Keep the card to engine + voice_id (and speech_language for an "
            "explicit override); see tests/test_character_catalog.py for the "
            "generator's shape."
        )
    assert set(tts) <= {"engine", "voice_id"}, f"{character_id}: unexpected tts keys {sorted(tts)}"


@pytest.mark.parametrize("character_id", SHIPPED)
def test_a_card_without_pack_copies_resolves_the_same_voice_language(character_id):
    """The invariant the removal must preserve: the pack still decides.

    The split (display language vs spoken language) is what the prompt compiler
    branches on; dropping the copies may not change it. jingyu stays a bilingual
    character, alice and monika stay single-language.
    """
    from app.character.voices import VoiceRegistry
    from app.runtime.speech_language import audio_split, reply_language

    card = _card(character_id)
    pack = VoiceRegistry(CARDS.parents[1]).resolve(card["tts"]["voice_id"])
    assert pack.get("asset_errors") in (None, {}), f"{character_id}: pack assets are broken"

    display = reply_language(card)
    expected = None if display == pack["prompt_lang"] else (display, pack["prompt_lang"])
    assert audio_split(card) == expected


def test_monika_profile_is_empty_because_her_card_is_the_persona():
    """Monika's `character_setting` already is a structured personality.

    Re-stating it in `personality_profile` would double the per-turn persona cost
    for no new information. The one thing her card does not cover — how she
    behaves at different relationship depths — lives in `relationship_style`, and
    only one tier is ever rendered (see tests/test_personality_profile.py).
    """
    assert _card("monika").get("personality_profile") == {}
