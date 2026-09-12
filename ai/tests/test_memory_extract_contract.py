"""Fact extraction must always honour the return_rows contract.

The background memory ticker unpacks ``facts, rows = extract_facts(..., return_rows=True)``.
An empty model answer used to return a bare list, which aborted the whole
extraction cycle (and with it open-loop sync and conflict arbitration).
"""

from __future__ import annotations

from app.memory import extractor


def test_empty_model_answer_returns_both_values(monkeypatch):
    monkeypatch.setattr(extractor, "_call_llm", lambda *args, **kwargs: "")

    facts, rows = extractor.extract_facts(
        "用户说他最喜欢吃提拉米苏，而且今天心情不错。",
        llm_adapter=object(),
        character_id="jingyu",
        return_rows=True,
    )

    assert facts == []
    assert rows == []


def test_short_summary_returns_both_values():
    facts, rows = extractor.extract_facts("太短", llm_adapter=object(), return_rows=True)

    assert facts == []
    assert rows == []


def test_without_rows_the_contract_stays_a_list(monkeypatch):
    monkeypatch.setattr(extractor, "_call_llm", lambda *args, **kwargs: "")

    assert extractor.extract_facts("用户说他最喜欢吃提拉米苏。", llm_adapter=object()) == []
