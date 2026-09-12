import asyncio

from app.character.registry import CharacterRegistry
from app.domain.character.character import Character
from app.providers.memory.sqlite_memory import SQLiteMemory


def run(coro):
    return asyncio.run(coro)


def test_preference_learn_restart_and_recall_by_topic(tmp_path):
    """A learned preference survives a restart and is recallable — by its topic.

    The query names the topic (蛋糕) instead of relying on the 喜欢 frame. That
    distinction is deliberate: the alias table rewrites "爱吃"→"喜欢", so a
    frame-only question shares nothing with this row but the frame, and frame-only
    matches are no longer evidence — measured on 266 real user turns, that class
    was ~80% wrong matches (docs/memory-personality-audit-2026-09-10.md §13).
    Recall through a topic word, a retrieval key or the vector channel all still
    work; the assertion below pins that.
    """
    memory = SQLiteMemory()
    from app.memory.store import MemoryStore
    memory._store = MemoryStore(base_dir=tmp_path)
    card = CharacterRegistry().active
    character = Character(card)

    run(memory.store("conversation_turn", {
        "user": "我最喜欢巧克力蛋糕",
        "assistant": "记住了。",
        "character_id": character.id,
        "character": character,
    }))

    restarted = Character(card)
    memory.restore_character(restarted)
    recalled = run(memory.retrieve(
        "我喜欢吃什么蛋糕", character_id=restarted.id, limit=10
    ))

    assert restarted.preferences.get("巧克力蛋糕") is not None
    assert any(
        "巧克力蛋糕" in item.get("data", {}).get("content", "")
        for item in recalled
    )


def test_frame_only_preference_question_is_not_answered_from_a_loose_match(tmp_path):
    """The deliberate cost of the rule above, pinned so it is not a silent loss.

    "你知道我爱吃什么吗" normalizes to "你知道我喜欢什么吗" (常用别名 爱吃→喜欢),
    which leaves only the 喜欢 frame — the same shape as "你喜欢吗", the query
    that pulled in four unrelated preferences on real turns. So it retrieves
    nothing here, and the character falls back to the conversation it already
    has rather than to an arbitrary preference.
    """
    from app.memory.store import MemoryStore

    store = MemoryStore(base_dir=tmp_path)
    store.upsert_memory(
        memory_type="preference", subject="user", predicate="likes",
        content="用户喜欢吃巧克力蛋糕", character_id="monika", importance=0.7,
        confidence=0.9, stable_key="preference:user:likes",
    )

    assert store.search_memories("你喜欢吗", character_id="monika", limit=5) == []
    # ... and the same row is reachable as soon as the question names its topic.
    hit = store.search_memories("我喜欢吃什么蛋糕", character_id="monika", limit=5)
    assert hit and "巧克力蛋糕" in hit[0]["content"]


def test_long_history_soft_budget_stabilizes():
    from app.runtime.context_budget import ContextBudget
    budget = ContextBudget(soft_tokens=3000, hard_tokens=6000)
    fixed = [
        {"role": "system", "content": "PERSONA_CORE " + "人格" * 500},
        {"role": "system", "content": "IMPORTANT_MEMORY " + "记忆" * 500},
    ]
    history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": "长期对话" * 300}
        for i in range(1000)
    ]
    fitted, report = budget.fit_messages(fixed + history + [
        {"role": "user", "content": "当前问题"}
    ])
    text = "\n".join(str(message["content"]) for message in fitted)

    assert report["estimated_tokens"] <= budget.hard_tokens
    assert "PERSONA_CORE" in text
    assert "IMPORTANT_MEMORY" in text
    assert "当前问题" in text
