"""Persistent user controls for LLM tool availability."""

from __future__ import annotations

import json
from pathlib import Path


class ToolSettingsStore:
    # Reserved key: it can never collide with a tool name and keeps the
    # "run confirm-risk tools unattended" switch in the same file the UI edits.
    AUTO_APPROVE_KEY = "__auto_approve__"

    def __init__(self, path: Path | None = None):
        self.path = path or (
            Path(__file__).resolve().parents[2] / "data" / "tool_settings.json"
        )
        self._settings = self._load()

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text("utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self._settings, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def is_enabled(self, name: str) -> bool:
        return bool(self._settings.get(name, {}).get("enabled", True))

    def set_enabled(self, name: str, enabled: bool) -> None:
        self._settings.setdefault(name, {})["enabled"] = bool(enabled)
        self._persist()

    def auto_approve(self) -> bool:
        """True when confirm-risk tools may run without asking the user.

        Read-only tools never ask either way; this only widens the set of tools
        that execute unattended (today: web search and page fetch). It is a
        user-controlled setting rather than a code default so the consent step
        can always be restored, per install, without a code change.
        """
        return bool(
            self._settings.get(self.AUTO_APPROVE_KEY, {}).get("enabled", False)
        )

    def set_auto_approve(self, enabled: bool) -> None:
        self._settings.setdefault(self.AUTO_APPROVE_KEY, {})["enabled"] = bool(enabled)
        self._persist()

    def snapshot(self) -> dict:
        return json.loads(json.dumps(self._settings))


tool_settings = ToolSettingsStore()
