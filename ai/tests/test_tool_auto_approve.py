"""Unattended tool execution: the switch, its effects, and its default."""

from __future__ import annotations

import asyncio

from app.interfaces.llm import ToolCall
from app.runtime.character_turn import CharacterTurn, TurnInput
from app.runtime.tool_coordinator import ToolCoordinator
from app.runtime.tool_settings import ToolSettingsStore
from app.runtime.user_views import build_capability_view


class _Tools:
    def __init__(self):
        self.executed: list[tuple[str, dict]] = []

    async def execute(self, name, args):
        self.executed.append((name, dict(args)))
        return '{"result": "搜索到了：小熊猫是小熊猫科动物"}'


def _schema(name: str, risk: str) -> dict:
    return {"type": "function", "function": {"name": name, "description": ""}, "risk": risk}


def _run(tmp_path, monkeypatch, tools, risk, *, auto_approve, confirm_result=False):
    """Execute one tool call against a store isolated in tmp_path."""
    store = ToolSettingsStore(tmp_path / "tool_settings.json")
    store.set_auto_approve(auto_approve)
    # Keep the real data/tool_settings.json untouched: the coordinator resolves
    # the module attribute at call time, so patching it is enough.
    monkeypatch.setattr("app.runtime.tool_settings.tool_settings", store)

    coordinator = ToolCoordinator(tools=tools, max_rounds=1)
    turn = CharacterTurn(input=TurnInput(text="帮我搜一下"))
    calls: list[str] = []

    async def confirmation(name, args, risk_name):
        calls.append(name)
        return confirm_result

    turn.confirmation_callback = confirmation
    messages: list[dict] = []
    asyncio.run(coordinator._execute_one_tool(
        turn, messages, [_schema("search", risk)],
        ToolCall(name="search", args={"q": "x"}), 0, 0, [],
    ))
    return turn, calls, messages


def test_auto_approve_defaults_off(tmp_path):
    store = ToolSettingsStore(tmp_path / "tool_settings.json")

    assert store.auto_approve() is False
    assert store.is_enabled("anything") is True  # tools stay enabled by default


def test_auto_approve_round_trips_through_the_file(tmp_path):
    path = tmp_path / "tool_settings.json"
    ToolSettingsStore(path).set_auto_approve(True)

    assert ToolSettingsStore(path).auto_approve() is True


def test_enabling_and_disabling_a_tool_is_unchanged(tmp_path):
    path = tmp_path / "tool_settings.json"
    store = ToolSettingsStore(path)
    store.set_enabled("search", False)
    store.set_auto_approve(True)

    reloaded = ToolSettingsStore(path)
    assert reloaded.is_enabled("search") is False
    assert reloaded.is_enabled("screen_capture") is True
    assert reloaded.auto_approve() is True


def test_auto_approve_runs_confirm_risk_tools_without_asking(tmp_path, monkeypatch):
    tools = _Tools()

    turn, calls, messages = _run(tmp_path, monkeypatch, tools, "confirm", auto_approve=True)

    assert calls == [], "the user must not be asked when auto-approve is on"
    assert tools.executed == [("search", {"q": "x"})]
    assert turn.tool_audit[0]["status"] == "ok"
    assert messages[0]["role"] == "tool"


def test_without_auto_approve_the_consent_step_still_gates(tmp_path, monkeypatch):
    tools = _Tools()

    turn, calls, messages = _run(tmp_path, monkeypatch, tools, "confirm", auto_approve=False)

    assert calls == ["search"], "the consent step must still run"
    assert tools.executed == []
    assert turn.tool_audit[0]["status"] == "denied"
    assert "confirmation_denied_or_required" in str(messages[0]["content"])


def test_read_only_tools_never_ask_regardless_of_the_setting(tmp_path, monkeypatch):
    tools = _Tools()

    turn, calls, _messages = _run(tmp_path, monkeypatch, tools, "read_only", auto_approve=False)

    assert calls == []
    assert tools.executed == [("search", {"q": "x"})]
    assert turn.tool_audit[0]["status"] == "ok"


def test_capability_view_reports_automatic_permission_when_enabled():
    tools = [
        {"name": "search", "risk": "confirm", "enabled": True},
        {"name": "screen_capture", "risk": "read_only", "enabled": True},
    ]

    asking = build_capability_view(tools)
    automatic = build_capability_view(tools, auto_approve=True)

    assert [item["permission"] for item in asking["items"]] == ["ask", "automatic"]
    assert asking["autoApprove"] is False
    assert [item["permission"] for item in automatic["items"]] == ["automatic", "automatic"]
    assert automatic["autoApprove"] is True
