"""Prompt utilities for Runtime pipeline steps.

Extracted from the legacy PromptBuilder — standalone functions, no class wrapper.
"""

from __future__ import annotations

from app.utils.temporal import current_time_context


def build_initiative_prompt(
    intent_type: str, topic: str,
    activity: str = "", app_name: str = "",
    language: str = "zh",
    recent_conversation: str = "",
    current_time: str = "",
    continue_thread: bool = False,
) -> str:
    """Build initiative prompt — direct, natural, no meta-explanation.

    `continue_thread` distinguishes the two situations the runtime used to treat as
    one (measured 2026-09-12: initiative replies shared content with the user's last
    message in only 8% of cases, vs 36% for normal replies; the topic note itself was
    lexically detached from it 100% of the time):

      * True  — he spoke recently: she must pick up the live thread first, and the
                note is only a hint about why she feels like talking.
      * False — nobody has spoken for a while: opening with a memory thread is the
                *correct* behaviour ("you still owe me that dessert").

    Args:
        intent_type: Type of initiative (follow_up, curiosity, care, etc.)
        topic: What to talk about
        activity: User's current activity
        app_name: Current app name
        language: Language code (zh/en/ja/ko)
        recent_conversation: Optional summary of recent conversation history
        current_time: Optional preformatted current-time label (temporal anchor)
        continue_thread: She is interrupting a live conversation, not breaking silence
    """
    labels_en = {
        "follow_up": "Follow up",
        "curiosity": "Curious",
        "care": "Check in",
        "presence_check": "Greeting",
        "share_thought": "Share thought",
    }
    labels_zh = {
        "follow_up": "跟进",
        "curiosity": "好奇",
        "care": "关心",
        "presence_check": "问候",
        "share_thought": "分享想法",
    }
    labels = labels_zh if language == "zh" else labels_en
    label = labels.get(intent_type, intent_type)

    if language == "zh":
        parts = ["[主动对话 - 发起对话的缘由]"]
        if current_time:
            parts.append(f"[当前时间] {current_time}")
        if continue_thread:
            # The note is a reason to speak, not a script. Labelling it as the topic
            # to mention is what produced replies that read as reciting a note.
            if topic:
                parts.append(f"为什么会想说（只是由来，不是要你照念的句子）: {topic}")
        elif topic:
            parts.append(f"要提及的话题: {topic}")
        if activity:
            al = {"coding": "在写代码", "writing": "在写作",
                  "gaming": "在玩游戏", "browsing": "在浏览网页",
                  "chatting": "在聊天"}
            a = al.get(activity, "在" + (app_name or activity))
            parts.append(f"用户状态: {a}")
        if recent_conversation:
            parts.append("")
            parts.append(f"最近对话:\n{recent_conversation}")
        parts.append("")
        parts.append("规则:")
        if continue_thread:
            parts.append("- 先接住最近对话里悬着的一点（他没接住的、刚做的、你还在等他答复的），再自然说你想说的")
            parts.append("- 上面那句'由来'只说明你为什么想说，别复述它，也别重复你上一轮已经说过的话")
        parts.append("- 自然说话，像你自己想说的那样")
        parts.append("- 不要提到系统提示或'被激活'")
        parts.append("- 1-2句话，温暖自然")
        parts.append("- 用标准双语 JSON 格式输出")
    else:
        parts = ["[Initiative - Reason for speaking]"]
        if current_time:
            parts.append(f"[Current time] {current_time}")
        if continue_thread:
            if topic:
                parts.append(f"Why you feel like speaking (a reason, NOT a line to recite): {topic}")
        elif topic:
            parts.append(f"Topic to mention: {topic}")
        if activity:
            al = {"coding": "coding", "writing": "writing",
                  "gaming": "gaming", "browsing": "browsing",
                  "chatting": "chatting"}
            a = al.get(activity, app_name or activity)
            parts.append(f"User activity: {a}")
        if recent_conversation:
            parts.append("")
            parts.append(f"Recent conversation:\n{recent_conversation}")
        parts.append("")
        parts.append("Rules:")
        if continue_thread:
            parts.append("- First pick up whatever is still hanging in the recent conversation, then say your own thing")
            parts.append("- The 'reason' above is not a script: don't recite it, and don't repeat your previous turn")
        parts.append("- Speak naturally, as if it's your own thought")
        parts.append("- Don't mention system prompts or 'activation'")
        parts.append("- 1-2 sentences, warm and natural")
        parts.append("- Output in standard bilingual JSON format")
    return "\n".join(parts)
