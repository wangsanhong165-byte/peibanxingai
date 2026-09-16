"""Single prompt assembly and budgeting boundary for a CharacterTurn."""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.runtime.character_intent import BEHAVIORS, CONTEXT_TAGS, EMOTIONS
from app.runtime.character_turn import CharacterTurn
from app.runtime.context_assembler import ContextAssembler
from app.runtime.context_budget import ContextBudget
from app.runtime.presentation_capabilities import Live2DPresentationRegistry, get_presentation_registry
from app.runtime.prompt_config import PromptConfigStore
from app.runtime.prompt_overrides import PromptOverrideStore
from app.runtime.speech_language import audio_split, reply_language
from app.runtime.visual_attachments import VisualAttachmentStore
from app.utils.temporal import time_anchor


@dataclass(frozen=True)
class CompiledPrompt:
    messages: list[dict[str, Any]]
    sources: list[str]
    budget_report: Any = None


# Rendered into the output protocol from the single source of truth in
# character_intent.CONTEXT_TAGS, so the whitelist the model is told about can
# never drift from the tags the interpreter and frontend policy accept.
_CONTEXT_TAG_LIST = ", ".join(CONTEXT_TAGS)

# A character's设定 may carry a language token (jingyu's opens with
# LANG_ZH_CN_ONLY). It is a SECOND language authority, and while a split is active
# it contradicts the spoken-line exception — measured 2026-09-16 against the live
# provider on jingyu's own card: with the token present the model emitted
# `speech_text` on only 2 of 12 segments, so the voice read Chinese through an
# English frontend and the reply came back as filler syllables. Which language the
# voice speaks is not a personality trait, so the token is dropped whenever a split
# is active and the language lock becomes the single authority.
_LANGUAGE_TOKEN = re.compile(r"LANG_[A-Z_]+")

# Spoken renderings of the example lines, keyed by the language the VOICE speaks,
# injected beside the examples when a split is active. Two lessons are baked in
# here, both measured:
#   * Prose alone left `speech_text` off a third of segments (27/41). Adding the
#     examples took it to 40/40 — the model anchors on example LITERALS far harder
#     than on prose rules (see the evidence note under the examples).
#   * The first version of this table was English-only and applied to EVERY split,
#     so a Japanese voice was shown English examples while the lock demanded
#     Japanese. The model followed the examples, and the engine — told "ja" for
#     English text — dropped every word and produced no usable audio. The examples
#     must be in the language the character is actually configured to speak.
# A language with no entry here gets no examples: the prose rule still applies,
# and a wrong-language example is worse than none.
_EXAMPLE_SPEECH: dict[str, tuple[tuple[str, str], ...]] = {
    "English": (
        ("说、说一遍就够了啦，还故意再说一次……",
         "Once is enough, you know. And you went and said it again..."),
        ("……哼，不过你要是这么想听，再多夸几句也不是不可以哦。",
         "...Hmph. But if you really want to hear it, a few more would not hurt, I suppose."),
        ("今天 weather 不错，适合出门。", "Nice weather today. Good day to be out."),
        ("哼，谁要谢谢你了。", "Hmph. Who said I wanted your thanks?"),
        ("……不过，这次就勉强原谅你啦。", "...Fine. I will let it slide this time."),
        ("好啦好啦，别生气了嘛，我陪你聊。",
         "Alright, alright, do not be mad. I will stay and talk with you."),
    ),
    "Japanese": (
        ("说、说一遍就够了啦，还故意再说一次……",
         "一回言えば十分でしょ、わざわざもう一回言うなんて……"),
        ("……哼，不过你要是这么想听，再多夸几句也不是不可以哦。",
         "……ふん、でもそんなに聞きたいなら、もう少し褒めてあげてもいいけど。"),
        ("今天 weather 不错，适合出门。",
         "今日はいい天気だね、出かけるのにちょうどいい。"),
        ("哼，谁要谢谢你了。", "ふん、誰がお礼なんて言うもんですか。"),
        ("……不过，这次就勉强原谅你啦。", "……でも、今回だけは許してあげる。"),
        ("好啦好啦，别生气了嘛，我陪你聊。",
         "もう、怒らないでよ。話し相手になってあげるから。"),
    ),
    # Coverage matters as much as wording: a spoken language with no entry gets no
    # examples at all, and that is measurably weaker than examples in the right
    # language (8/12 vs 12/12 segments carrying the field, same 6 inputs). The four
    # languages a Chinese-subtitle character can be paired with are en / ja / ko /
    # yue, so all four are covered here.
    "Korean": (
        ("说、说一遍就够了啦，还故意再说一次……",
         "한 번 말하면 충분한데, 일부러 또 말하는 거야……"),
        ("……哼，不过你要是这么想听，再多夸几句也不是不可以哦。",
         "……흥, 그래도 그렇게 듣고 싶다면 몇 마디 더 칭찬해 줘도 나쁘지 않아."),
        ("今天 weather 不错，适合出门。", "오늘 날씨 좋네, 나가기 딱 좋아."),
        ("哼，谁要谢谢你了。", "흥, 누가 고맙다고 할 줄 알았어?"),
        ("……不过，这次就勉强原谅你啦。", "……그래도 이번만은 봐줄게."),
        ("好啦好啦，别生气了嘛，我陪你聊。",
         "알았어 알았어, 화내지 마. 내가 얘기 상대해 줄게."),
    ),
    "Cantonese Chinese": (
        ("说、说一遍就够了啦，还故意再说一次……",
         "講一次就夠啦，仲特登再講多次……"),
        ("……哼，不过你要是这么想听，再多夸几句也不是不可以哦。",
         "……哼，不过你真系咁想听，再赞多几句都唔系唔得嘅。"),
        ("今天 weather 不错，适合出门。", "今日天气唔错，啱晒出街。"),
        ("哼，谁要谢谢你了。", "哼，边个要你多谢啊。"),
        ("……不过，这次就勉强原谅你啦。", "……不过，今次就勉强原谅你啦。"),
        ("好啦好啦，别生气了嘛，我陪你聊。",
         "好啦好啦，唔好嬲啦，我陪你倾偈。"),
    ),
}


def _reply_language(card: object) -> str:
    """The character's reply language. Canonical rule lives in speech_language."""
    return reply_language(card)


class PromptCompiler:
    """Own stable identity, dynamic context, source policy, and budget fitting."""

    def __init__(
        self,
        planner: Any | None = None,
        *,
        prompt_store: PromptOverrideStore | None = None,
        prompt_config_store: PromptConfigStore | None = None,
        presentation_registry: Live2DPresentationRegistry | None = None,
        context_budget: ContextBudget | None = None,
        visual_attachment_store: VisualAttachmentStore | None = None,
        pinned_dir: Path | None = None,
    ) -> None:
        prompt_dir = Path(__file__).resolve().parents[2] / "data" / "prompts"
        self._legacy_planner = planner
        self._prompt_store = prompt_store or PromptOverrideStore(prompt_dir)
        self._prompt_config_store = prompt_config_store or PromptConfigStore(prompt_dir)
        self._presentation_registry = presentation_registry or get_presentation_registry()
        self._context_budget = context_budget or ContextBudget()
        self._visual_attachment_store = visual_attachment_store or VisualAttachmentStore()
        # Per-character pinned.md lives under config/characters/{id}/, the
        # same file the management layer's get/set_pinned API writes.
        self._pinned_dir = pinned_dir or (
            Path(__file__).resolve().parents[2] / "config" / "characters"
        )

    def _load_pinned(self, character_id: str) -> str:
        """Read the active character's pinned.md (user-pinned fixed memory)."""
        if not character_id or not re.fullmatch(r"[A-Za-z0-9_-]+", character_id):
            return ""
        try:
            path = self._pinned_dir / character_id / "pinned.md"
            if path.exists():
                return path.read_text("utf-8").strip()
        except OSError:
            return ""
        return ""

    @property
    def context_budget(self) -> ContextBudget:
        return self._context_budget

    def compile(self, turn: CharacterTurn, character_self: Any) -> CompiledPrompt:
        turn.character_self = character_self
        if self._legacy_planner is not None:
            plan = self._legacy_planner.plan(turn)
            messages = deepcopy(list(plan.messages))
            sources = list(getattr(plan, "sources", []))
        else:
            messages, sources = self._assemble(turn)
        if len(sources) < len(messages):
            sources.extend("" for _ in range(len(messages) - len(sources)))
        for message, source_id in zip(messages, sources):
            if source_id:
                message["_source_id"] = source_id
        fitted, budget_report = self._context_budget.fit_messages(messages)
        return CompiledPrompt(
            messages=fitted,
            sources=[str(message.get("_source_id", "")) for message in fitted],
            budget_report=budget_report,
        )

    def _assemble(self, ctx: CharacterTurn) -> tuple[list[dict[str, Any]], list[str]]:
        presentation = getattr(ctx, "presentation", None)
        if presentation is None:
            presentation = self._presentation_registry.snapshot()
            ctx.presentation = presentation
        messages: list[dict[str, Any]] = []
        sources: list[str] = []
        character = ctx.character
        character_id = str(getattr(character, "id", "")) if character is not None else ""

        def append_system(source_id: str, default_content: str) -> None:
            content: str | None = default_content
            if character_id:
                try:
                    content = self._prompt_config_store.resolve(character_id, source_id, default_content)
                except ValueError:
                    content = default_content
            if content and content.strip():
                messages.append({"role": "system", "content": content.strip()})
                sources.append(source_id)

        card = character.raw_card if character is not None and hasattr(character, "raw_card") else {}
        prompt_lang = _reply_language(card)
        native_map = {"en": "English", "ja": "Japanese", "zh": "Chinese", "ko": "Korean", "yue": "Cantonese Chinese"}
        native_override = {"en": "你只能用 English 输出", "ja": "日本語のみで出力してください", "zh": "请用中文输出", "ko": "한국어로만 출력하세요", "yue": "请只用粤语输出"}
        language = native_map.get(prompt_lang, "English")
        # A voice whose weights and reference were trained on another language
        # gets its own text (see app.runtime.speech_language). Only then does the
        # model have to write two languages, so only then is it told to — a
        # character whose voice already matches keeps the single-text protocol.
        split = audio_split(card)
        speech_language_name = native_map.get(split[1], split[1]) if split else ""
        if split:
            # Two co-equal requirements, not a rule plus an exception. The old
            # wording announced "reply in Chinese ONLY ... NON-NEGOTIABLE" and then
            # appended the spoken-line exception, and the exception lost: measured
            # 2026-09-16 on jingyu's own card, `speech_text` appeared on only 8/40
            # segments (20%). Naming the consequence is what makes omission read as
            # a failure instead of as the safe choice.
            language_block = (
                f"LANGUAGE — this reply is written in TWO languages and BOTH are required:\n"
                f"  • \"text\" is what the reader sees: {language}. Every field except "
                f"\"speech_text\" is also {language}.\n"
                f"  • \"speech_text\" is what the voice says out loud: {speech_language_name}. "
                f"The voice cannot speak {language}, so a segment whose \"speech_text\" is "
                f"missing or empty is UNREADABLE — treat it as a missing required field, "
                f"not as an optional extra.\n"
                f"Say the same thing in both, each written naturally rather than "
                f"word-for-word. Do not mirror the language the user writes in."
            )
        else:
            language_block = (
                f"LANGUAGE LOCK: Your native language is {language}. Even if the user writes in another language, you MUST reply in {language} ONLY. "
                f"{native_override.get(prompt_lang, f'You must output {language} only.')} This rule is NON-NEGOTIABLE — do not mirror the user's language."
            )
        # The language block must stay FIRST: tests/test_prompt_cache_layout.py locks
        # `sources[0] == "language"`, and a stable first block is what the provider's
        # prefix cache relies on. Authority over a character's own language line is
        # therefore asserted where the output contract is written instead — rule 1 of
        # the protocol, which is emitted after the persona.
        append_system("language", language_block)

        if character is not None:
            persona = getattr(character, "persona", None)
            # One relationship tier is rendered, picked by the live affinity stage.
            # `ContextAssembler.relationship_stage` is the same source the
            # character_state line below prints, so the two can never disagree.
            persona_context = (
                persona.prompt_context_for(
                    ContextAssembler.relationship_stage(character)
                )
                if persona is not None
                else ""
            )
            if persona_context:
                append_system(
                    "persona",
                    _LANGUAGE_TOKEN.sub("", persona_context) if split
                    else persona_context,
                )
            try:
                addition = self._prompt_store.get(character_id) if character_id else ""
            except ValueError:
                addition = ""
            if addition:
                messages.append({"role": "system", "content": "Additional project instructions for this character:\n" + addition})
                sources.append("addition")
        elif not messages:
            messages.append({"role": "system", "content": "You are a helpful assistant. Respond concisely."})
            sources.append("system")

        allowed_emotions = ", ".join(
            getattr(ctx, "allowed_emotions", presentation.allowed_emotions)
            or tuple(sorted(EMOTIONS))
        )
        # The avatar's own behaviour list, not the global vocabulary: the protocol
        # used to advertise `listen`, which shirone cannot perform, and the model
        # picked it on 4/40 measured segments. Falls back to the full set only when
        # the model config declares nothing.
        behaviors = ", ".join(sorted(
            presentation.allowed_behaviors or (BEHAVIORS - {"idle"})
        ))
        append_system(
            "output_protocol",
            self._output_protocol(
                language, allowed_emotions, behaviors, speech_language_name
            ),
        )
        # The clock is the only volatile system block (minute resolution), and
        # providers cache an unchanged prefix: with the anchor at message #2 every
        # tick invalidated the ~1.9k tokens behind it (measured against the live
        # provider: cached 2303 -> 0 across one minute, versus 2176 when the static
        # blocks come first). It is therefore emitted here, ahead of memory.
        #
        # ONE anchor, not two. A second identical block used to be emitted as
        # `temporal_focus` under the 2026-09-07 "salience" rationale, but the two
        # were byte-identical and ADJACENT, so there was no positional difference
        # for salience to act on — and nothing else referenced the source id (it
        # was not even in prompt_config's editable list, so no character could
        # tune it). Ablated 2026-09-16 with the real compiler on jingyu's card,
        # 8 clock-dependent inputs x 2 arms interleaved, same provider
        # (.tmp/temporal-focus-ablation/): both arms grounded every clock fact
        # correctly (hour, weekday, date, "hours left today"), so the duplicate
        # bought ~55 input tokens per turn and nothing measurable. The removal
        # moves the surviving anchor one message earlier, nothing else.
        append_system("temporal", time_anchor())

        # User-pinned fixed memory: injected ahead of compiled/rolling memory
        # so manually pinned content always reaches the LLM when not disabled
        # or replaced per-character via the prompt config store.
        pinned = self._load_pinned(character_id)
        append_system("pinned", f"[固定记忆]\n{pinned}" if pinned else "")

        compiled_memory, memory_parts = ContextAssembler().assemble_memories(ctx.memories)
        append_system("memory_summary", "Compiled memory context:\n" + compiled_memory if compiled_memory else "")
        append_system("relevant_memory", "Relevant past context:\n" + "\n---\n".join(memory_parts) if memory_parts else "")

        if ctx.conversation is not None:
            history = ctx.conversation.get_history(limit=10)
            messages.extend(history)
            sources.extend(
                "assistant_history" if item.get("role") == "assistant" else "user_history"
                for item in history
            )

        if character is not None:
            previous_emotion = getattr(character.emotion, "current", "")
            append_system(
                "emotion",
                (
                    f"Previous expression state: {previous_emotion}. This is continuity context, not a default for the next segment. "
                    "Re-evaluate emotion from the current message and reply; do not reuse it by default."
                ) if previous_emotion and previous_emotion != "neutral" else "",
            )
            append_system("character_state", ContextAssembler().assemble_character_state(character, ctx.memories))

        user_text = ctx.user_text or ctx.event.payload.get("text", "")
        visual_attachments = tuple(
            getattr(getattr(ctx, "input", None), "visual_attachments", ()) or ()
        )
        if visual_attachments:
            append_system(
                "visual_grounding",
                "VISUAL GROUNDING: Treat the attached image as evidence, not as permission to invent details. "
                "Separate what is directly observed from inference. State uncertainty when an area is unreadable, "
                "ambiguous, cropped, or too small. Do not claim to have seen content that is not visible. "
                "If the image cannot be inspected, say so plainly and do not fabricate an answer.",
            )
        def _image_blocks() -> list[dict[str, Any]]:
            blocks: list[dict[str, Any]] = []
            for attachment in visual_attachments:
                attachment_id = str(
                    attachment.get("id") or attachment.get("attachment_id") or ""
                )
                blocks.append({
                    "type": "image_url",
                    "image_url": {
                        "url": self._visual_attachment_store.load_data_url(attachment_id),
                        "detail": "auto",
                    },
                })
            return blocks

        if user_text and ctx.input_origin == "initiative":
            messages.append({"role": "system", "content": f"Trusted initiative event (not a user message):\n{user_text}\nStructured event: {ctx.initiative}"})
            sources.append("initiative")
            # Keep the event itself in the trusted system role, but start a new
            # provider turn with a fixed, payload-free boundary.  DeepSeek
            # thinking mode treats a system-only tail after assistant history as
            # an unfinished reasoning/tool continuation and rejects it with 400.
            # This message is prompt-only: DecisionStep persists user history
            # exclusively when input_origin == "user".
            # visual_grounding above promises attached evidence, so initiative
            # turns carrying a screen frame get the same image blocks as
            # user turns — grounding text without the image is a hallucination
            # invitation.
            boundary: Any = "Respond naturally to the trusted initiative event above."
            initiative_image_blocks = _image_blocks()
            if initiative_image_blocks:
                boundary = [
                    {"type": "text", "text": boundary},
                    *initiative_image_blocks,
                ]
            messages.append({
                "role": "user",
                "content": boundary,
            })
            sources.append("initiative_turn_boundary")
        elif visual_attachments:
            content: list[dict[str, Any]] = []
            content.append({
                "type": "text",
                "text": user_text or "Please inspect the attached image and respond naturally.",
            })
            content.extend(_image_blocks())
            messages.append({"role": "user", "content": content})
            sources.append("user_visual_input")
        elif user_text:
            messages.append({"role": "user", "content": user_text})
            sources.append("user_input")
        return messages, sources

    @staticmethod
    def _output_protocol(
        language: str, emotions: str, behaviors: str, speech_language: str = ""
    ) -> str:
        text = (
            "\n[Output Instructions]\n"
            "1. LANGUAGE: every JSON field value MUST be written in " + language + ".\n"
            "2. Keep the spoken response short: 1-2 sentences or one brief paragraph.\n"
            "3. Format — return ONLY valid JSON, English keys, exactly this shape:\n"
            "{\"segments\":[{\"text\":\"...\",\"emotion\":\"pout>happy\",\"behavior\":\"speak\",\"energy\":0.5,\"intensity\":0.5,\"contextTags\":[]}],\"tool_calls\":[],\"final_reply\":\"...\"}\n"
            "4. SEGMENTS: split the reply when the emotion actually shifts mid-reply — each segment is one emotional beat, spoken in order. Use 1 segment for a single steady mood; use 2-3 ONLY when the feeling genuinely turns (e.g. reluctant then softening, upset then reassured). Never split a flat reply into copies of the same mood; never merge a real mood turn into one segment.\n"
            # Rule 5 (the forbidden-output list) was removed on 2026-09-16, after an
            # ablation rather than on the earlier — and wrong — reasoning that "no code
            # consumes this list". The rule acts on the MODEL, so the deciding metric is
            # the rate at which forbidden fields are emitted (.tmp/qiong-verify/rule5_ablation.py):
            # 12 inputs x 2 arms, interleaved, protocol identical apart from this rule.
            # Result: 0/24 segments carried motionPlan / naturalVAD / out-of-contract keys
            # in BOTH arms — with the shape in rule 3 alone holding the line.
            #
            # What that does and does not settle. The suppression is real: turn_traces by
            # protocol era went 110/167 segments carrying a model-authored motionPlan
            # before 2026-09-05 to 2/300 after. The ablation shows the shape, not this
            # rule, is what provides it. n=24 is enough to exclude a return to the old
            # 66% (that would have shown ~16/24) but NOT enough to resolve a residual
            # rate of ~1% — so do not read the zeros as proof that nothing ever slipped
            # through. The residual risk is bounded and cheap: stray keys hit the emitter
            # and trace allowlists and are dropped, costing a few output tokens.
            #
            # Numbering keeps its gap deliberately: this text refers to "rule 4" and to
            # rule 9 by number, so renumbering would silently point them at wrong lines.
            f"6. Every final segment MUST set an \"emotion\" from: {emotions}. FIRST decide: is this 口是心非 (words contradict her true feeling — tsundere denial, forced indifference, hiding delight)? If YES, \"emotion\" MUST be the compound \"surface>truth\" — e.g. a flustered denial after praise is \"pout>happy\", NOT plain neutral. If sincere, \"emotion\" is the emotion alone. Then judge what the moment MEANS to the character:\n"
            "   - Default is neutral for ordinary statements, answers, narrations, and mild small talk — but NEVER default to neutral when there is a surface/true split or a genuine mood, and never copy the previous expression or choose by a habitual catchphrase. Emotion follows the moment: if the content genuinely feels happy, say happy; feel free to be expressive — this is a lively character, not a flat one.\n"
            "   - happy is for ordinary joy from a clear positive event or a joke landing; joyful for unmistakable high joy, celebration, or delighted excitement (do NOT downgrade real celebration to happy — joyful is the special-eye celebration face); playful only when actively teasing or joking right now (it has its own distinctive eye look — use it when you truly tease, not as a synonym for happy); shy only for explicit embarrassment or romantic bashfulness (including bashfulness after being praised).\n"
            f"   - Content that is a real explanation, tutorial, or technical walkthrough adds \"formal\" to contextTags and lowers energy to 0.3-0.4; heavy, somber, or reflective moments add \"somber\" with energy 0.2-0.3 and do NOT raise intensity — quiet weight, not dramatics. contextTags are machine-readable: only lowercase English tags from {{{_CONTEXT_TAG_LIST}}} are recognized directly. (A few common mood words of your own are translated by the backend, but the seven above are what actually changes how she moves, so prefer them and omit the field entirely when none apply.)\n"
            "   - A negated emotion word is NOT that emotion: if the reply comforts, appeases, or reassures (\"别生气/不要难过/don't be mad\"), the character's own emotion is calm or caring, not angry or sad. Label the character's actual state, never quoted or mentioned words.\n"
            "   - \"leak\" is how 口是心非 is performed: when her words contradict what she really feels, write \"emotion\" as a compound \"surface>truth\" (e.g. \"pout>happy\" for 傲娇 denial) — REQUIRED in that case. When the feeling is sincere, write the emotion alone.\n"
            "   - Mixed feelings are expressed by splitting segments (rule 4), not by averaging: reluctant-but-complying = segment 1 pout/displeasure + segment 2 the real warm feeling.\n"
            "   - Intensity anchors: 0.2-0.3 faint/background mood; 0.5-0.6 clearly felt but controlled; 0.8-0.9 overwhelmed or bursting. Pick the anchor before writing the number; do not default to the same value every turn.\n"
            f"7. Every spoken segment must choose behavior from: {behaviors}. Use greet, agree, disagree, think, and speak by communicative meaning; never idle for spoken text.\n"
            "8. Leave tool_calls empty when not needed.\n"
            "9. SPOKEN TEXT ONLY: final_reply and segment text contain only words the character actually says aloud and must never narrate or claim blinking, leaning, smiling, making a face, or other visible performance. Visible performance belongs only in emotion, behavior, and energy. If those fields cannot represent an action, do not claim that it happened. Always produce a non-empty natural spoken reply. Never return empty, blank, or whitespace-only content.\n"
            # Evidence (2026-09-12, frozen-input A/B: 10 real user messages × 2 arms,
            # same provider/persona/temperature, .tmp/ab-example-energy.py): with every
            # example at "energy":0.5 the reply landed on EXACTLY 0.5 in 62% of segments
            # (only 3 distinct values, 0.40-0.60); varying the examples' energy to match
            # each example's own mood dropped that to 29% with 6 distinct values
            # (0.35-0.70) and left the mean alone (0.49 -> 0.51). The control fields that
            # were NOT touched stayed flat (intensity 62%->65%, attention 16/16->17/17
            # "user"), so the effect is attributable to these numbers.
            # The model anchors on example LITERALS far harder than on prose rules —
            # `attention` used to appear 7 times here, all inside examples, and measured
            # "user" on 466/466 production segments (2026-09-15) while never carrying a
            # rule of its own. It was removed from the protocol on 2026-09-16: a field
            # with one observable value cost output tokens on every turn.
            # character_intent still defaults it to "user" for the gaze target the
            # frontend reads, so nothing downstream changed.
            # KEEP THESE VALUES DISTINCT, and if you change one, change it here in the
            # examples rather than adding another rule.
            # A test locks the "not all identical" property (tests/test_personality_vocabulary.py).
            "10. Examples (format and emotion-splitting only — never copy their content):\n"
            "    口是心非 leak 示范（surface>truth 复合情绪，矛盾时必用）: {\"segments\":[{\"text\":\"说、说一遍就够了啦，还故意再说一次……\",\"emotion\":\"pout>happy\",\"behavior\":\"speak\",\"energy\":0.7,\"intensity\":0.65},{\"text\":\"……哼，不过你要是这么想听，再多夸几句也不是不可以哦。\",\"emotion\":\"happy\",\"behavior\":\"speak\",\"energy\":0.35,\"intensity\":0.25}],\"tool_calls\":[],\"final_reply\":\"说、说一遍就够了啦，还故意再说一次……哼，不过你要是这么想听，再多夸几句也不是不可以哦。\"}\n"
            "    Single steady mood: {\"segments\":[{\"text\":\"今天 weather 不错，适合出门。\",\"emotion\":\"neutral\",\"behavior\":\"speak\",\"energy\":0.4,\"intensity\":0.45}],\"tool_calls\":[],\"final_reply\":\"今天 weather 不错，适合出门。\"}\n"
            "    Genuine mood turn across segments: {\"segments\":[{\"text\":\"哼，谁要谢谢你了。\",\"emotion\":\"pout\",\"behavior\":\"speak\",\"energy\":0.65,\"intensity\":0.7},{\"text\":\"……不过，这次就勉强原谅你啦。\",\"emotion\":\"happy\",\"behavior\":\"speak\",\"energy\":0.5,\"intensity\":0.35}],\"tool_calls\":[],\"final_reply\":\"哼，谁要谢谢你了。不过，这次就勉强原谅你啦。\"}\n"
            # ONE example carries a contextTag, and it is a whitelisted one. The other
            # four omit the key entirely, which is the normal case. Measured over 287
            # real turns (493 segments): 87 tag occurrences the policy can act on, and
            # 98 occurrences across 73 invented values it cannot — the model spends
            # tokens on tags nothing reads. Prose already says "omit the field entirely
            # when none apply" and it does not work (the note at :429 records an earlier
            # failed attempt); examples are the lever that measurably moves this model,
            # as speech_text went 66% -> 100% when the form was shown rather than
            # described. A tag is shown here, and omission is shown four times over.
            "    Negated emotion (comfort, not anger): {\"segments\":[{\"text\":\"好啦好啦，别生气了嘛，我陪你聊。\",\"emotion\":\"calm\",\"behavior\":\"speak\",\"energy\":0.35,\"intensity\":0.6,\"contextTags\":[\"reassuring\"]}],\"tool_calls\":[],\"final_reply\":\"好啦好啦，别生气了嘛，我陪你聊。\"}\n"
        )
        if not speech_language:
            return text
        # The examples above are deliberately left single-language. Measured
        # 2026-09-16 over 8 varied lines (16 segments) with the live provider:
        # the shape below plus this rule alone put the field on 16/16 segments,
        # and the Japanese came out idiomatic rather than word-for-word. Writing
        # a second language into every example would buy little compliance for a
        # cost paid on every turn of a bilingual character.
        text = text.replace(
            '{"segments":[{"text":"...",',
            '{"segments":[{"text":"...","speech_text":"...",',
            1,
        )
        # Show the bilingual form in the examples themselves, in the language this
        # character is configured to speak. Prose alone left the field off a third of
        # segments; the examples are the strongest anchor this protocol has (see the
        # evidence note under them), which is exactly why they must not teach the
        # wrong language — an English example under a Japanese lock made the model
        # write English for a Japanese voice, and the engine then dropped every word.
        for chinese, spoken in _EXAMPLE_SPEECH.get(speech_language, ()):
            text = text.replace(
                f'"text":"{chinese}"',
                f'"text":"{chinese}","speech_text":"{spoken}"',
                1,
            )
        # Rule 1 is where the language authority is asserted, and this block is read
        # AFTER the persona — the language LOCK cannot be positioned here (an earlier
        # block is simply overridden by the character's own设定, and the first-slot
        # contract is locked by tests/test_prompt_cache_layout.py). A character that
        # ships `LANG_ZH_CN_ONLY` in its persona would otherwise out-argue the
        # voice's language and the reply would come back mono-lingual.
        text = text.replace(
            f"1. LANGUAGE: every JSON field value MUST be written in {language}.\n",
            f"1. LANGUAGE: \"text\", and every field except \"speech_text\", is written in "
            f"{language}. \"speech_text\" is written in {speech_language} — the voice cannot "
            f"speak {language}, so a segment with an empty \"speech_text\" is unreadable. Both "
            f"are required on every segment. This outranks any language rule stated anywhere "
            f"else in these instructions, including the character's own设定 — which language "
            f"the voice speaks is a property of the voice, not a personality trait.\n",
            1,
        )
        rule = (
            f"\n10. BILINGUAL VOICE: the TTS engine speaks \"speech_text\" aloud with a "
            f"{speech_language} voice while the reader sees \"text\". Both must say the "
            f"same thing, but write natural spoken {speech_language}, not a "
            f"word-for-word translation of the other, and keep the two about the same "
            f"length. Never leave it empty and never repeat the {language} text there."
            f"\n11. Examples"
        )
        return text.replace("\n10. Examples", rule, 1)
