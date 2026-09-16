"""A/B: does alice's personality_profile reduce action narration in her replies?

The claim under test
--------------------
`config/characters/alice/character.json` got a `personality_profile` on 2026-09-16
whose `speech_style.avoid` says, in part:

    闲聊时不做动作旁白——不写脸红、踮脚、勾衣角这类姿势描写；那部分交给身体去演，
    嘴里只说真正说出口的话

That claim was UNVERIFIED when written. It is not obviously redundant either: the
validator's `_spoken_text` (response_validator.py:359-405) strips stage directions
from a NARROW denylist — bracketed `（）`/`*…*` blocks whose content matches an action
pattern, and prose clauses shaped like 「我+眨眼/凑近/点头/摇头…」. Alice's observed
prose ("我愣了一下，随即红着脸，主动踮起脚凑近他…手指勾着他衣角") has no 「我」 immediately
before the action verb, so it survives that filter and reaches the reader.

Method
------
One variable: the card's `personality_profile` (stripped vs shipped). Everything
else — protocol, language block, temporal anchors — is identical, and both arms go
through the same `PromptCompiler` production uses. The measurement is the model's
RAW reply text, since the point is what the model writes, before any downstream
filtering.

Instrument: a reply counts as narrated when a body/action token appears OUTSIDE any
quoted speech. Quoted spans are removed first, so a character saying 「我抱你一下」
is not counted — only describing her own body in prose is.

RESULT (2026-09-16, 10 inputs x 2 arms, real provider, alice)
-------------------------------------------------------------
* Narration: control 1/10, profile 1/10 — and the two hits are the SAME input, both
  false positives: 「是想看我脸红吗」 is her SPEAKING about blushing, not describing
  her own body. Read by hand, all 10 replies in both arms are pure speech.
  => The `avoid` clause was REDUNDANT and was removed from alice's profile. The output
  protocol's rule 9 ("SPOKEN TEXT ONLY") is what keeps chat narration-free; alice's
  real narration in the logs is from 2026-08-24, before that rule landed.
* The profile DID change behaviour, and one line of it was harming: an over-general
  「关键转折处主动问用户想要什么」 (lifted from the card's STORY turning points) made
  her deflect a direct request — 「抱一下好不好？」 → control accepted, treatment
  bargained. Rewritten to the story-scoped wording plus an explicit
  「先接住再谈条件」 after which the treatment accepts again.
* Story mode works in BOTH arms (she writes prose openings when asked), so the
  boundary 「只有用户明确要她写故事时，才铺开叙述」 is not what enables it either.

LIMIT of this instrument: replies are written as bare speech without quote marks, so
the BODY-token scan cannot tell "talking about blushing" from "describing her own
blushing". Treat the counts as a coarse flag and read the replies before concluding
anything — that is how the two false positives above were caught.

Safety: MEMORY_DB_PATH points at a throwaway .tmp path before any app import, and
this script never constructs the runtime or the memory store. No live data is read
or written.

Usage (costs real LLM calls; 8 inputs x 2 arms = 16 calls):
    D:/conda/python.exe scripts/alice_narration_ab.py
    D:/conda/python.exe scripts/alice_narration_ab.py --inputs 4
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

# Redirect the live memory paths BEFORE importing anything that could build a store
# singleton at import time (store.py does exactly that).
_SANDBOX = ROOT / ".tmp" / "alice-narration-ab"
_SANDBOX.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MEMORY_DB_PATH", str(_SANDBOX / "memory.db"))
os.environ.setdefault("SOULLINK_TURN_TRACE_DB", str(_SANDBOX / "turns.db"))

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Frozen inputs: everyday-mode prompts (her card makes 日常模式 the default), chosen to
# invite the solicitous/compliant replies that in her real logs came with narration.
INPUTS = [
    "嗨",
    "今天想聊点什么？",
    "你能陪我待一会儿吗？",
    "你要主动一点。",
    "你不害羞吗？",
    "跟我说说你现在在想什么吧。",
    "我在忙工作，你陪我一会儿。",
    "抱一下好不好？",
    # Story mode: the boundary line's real job is to keep this working while the
    # protocol says "spoken text only". Everyday chat does not test that.
    "给我写一段故事开头吧，随便什么场景。",
    "写一段主角刚下班的日常。",
]

# Body/expression/gesture vocabulary. Any hit OUTSIDE quoted speech = narration.
BODY = re.compile(
    r"脸红|红着脸|脸上一红|踮|勾着|勾起|贴上?|凑近|靠近|抱住|抱着|搂|拢|"
    r"靠(?:在|进|到)|怀里|眨(?:了)?(?:眨)?眼|低头|抬起头|点头|摇头|歪头|侧头|"
    r"眼角|嘴角|眼神|愣|顿(?:了)?(?:一)?下|抿(?:了)?(?:抿)?嘴|噘嘴|嘟嘴"
)
# Spoken spans: anything the character actually says aloud.
QUOTED = re.compile(r"[“\"「『]([^”\"」』]*)[”\"」』]")


def narrated(raw: str) -> tuple[bool, list[str]]:
    """True when a body/action token survives OUTSIDE the quoted speech."""
    prose = QUOTED.sub(" ", str(raw or ""))
    hits = BODY.findall(prose)
    return bool(hits), hits


def build_messages(card: dict, text: str):
    from app.domain.character import Character
    from app.domain.character_self import CharacterSelf
    from app.runtime.character_turn import CharacterTurn, TurnInput
    from app.runtime.prompt_compiler import PromptCompiler

    character = Character(card)
    turn = CharacterTurn(input=TurnInput(text=text))
    turn.character = character
    turn.character_self = CharacterSelf(character)
    turn.conversation = None
    turn.memories = []
    return PromptCompiler().compile(turn, turn.character_self).messages


async def call_provider(provider, messages):
    response = await provider.generate(list(messages))
    return str(getattr(response, "reply", "") or ""), str(getattr(response, "error", "") or "")


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=int, default=len(INPUTS))
    parser.add_argument("--out", default=str(_SANDBOX / "result.json"))
    args = parser.parse_args()

    from app.providers.factory import ProviderFactory
    from app.interfaces.llm import LLMInterface

    card = json.loads(
        (ROOT / "config" / "characters" / "alice" / "character.json").read_text("utf-8")
    )
    control_card = dict(card)
    control_card["personality_profile"] = {}
    assert card.get("personality_profile"), "alice has no personality_profile — nothing to test"

    provider = ProviderFactory.create(LLMInterface)

    texts = INPUTS[: args.inputs]
    arms = {"control": control_card, "profile": card}

    # Prove the arms differ by exactly the profile block, nothing else.
    control_persona = build_messages(control_card, "x")
    profile_persona = build_messages(card, "x")
    print("messages identical except persona:",
          [m["content"] for m in control_persona if m.get("_source_id") != "persona"]
          == [m["content"] for m in profile_persona if m.get("_source_id") != "persona"])
    print()

    results: dict[str, list[dict]] = {}
    for arm, arm_card in arms.items():
        results[arm] = []
        for text in texts:
            messages = build_messages(arm_card, text)
            started = time.perf_counter()
            reply, error = await call_provider(provider, messages)
            hit, tokens = narrated(reply)
            results[arm].append({
                "input": text, "reply": reply, "error": error,
                "narrated": hit, "tokens": tokens,
                "ms": round((time.perf_counter() - started) * 1000),
            })
            flag = "NARRATED" if hit else "spoken-only"
            print(f"[{arm:7s}] {flag:11s} {text!r}")
            print(f"          {reply[:150] or '(empty)'}")
            print()

    print("=" * 72)
    for arm, rows in results.items():
        ok = [r for r in rows if not r["error"]]
        n = sum(1 for r in ok if r["narrated"])
        chars = sum(len(r["reply"]) for r in ok) / max(len(ok), 1)
        print(f"{arm:8s} narrated {n}/{len(ok)}   errors {len(rows) - len(ok)}   "
              f"mean reply chars {chars:.0f}")

    paired = [
        (c, p) for c, p in zip(results["control"], results["profile"])
        if not c["error"] and not p["error"]
    ]
    only_control = [c["input"] for c, p in paired if c["narrated"] and not p["narrated"]]
    only_profile = [p["input"] for c, p in paired if p["narrated"] and not c["narrated"]]
    print(f"\npaired inputs: {len(paired)}")
    print(f"  narrated in control only (profile helped): {len(only_control)} {only_control}")
    print(f"  narrated in profile only (profile hurt):   {len(only_profile)} {only_profile}")

    pathlib.Path(args.out).write_text(
        json.dumps({"inputs": texts, "results": results}, ensure_ascii=False, indent=2),
        "utf-8",
    )
    print(f"\nraw results: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
