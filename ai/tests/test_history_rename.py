"""Renaming a conversation: the manager side.

The list used to show only `latest_message`, so a long history of sessions all looked
alike and nothing could be told apart. `rename_history` stores a user-chosen name in the
history index (`title`), `get_history_list` surfaces it, and an empty string clears it so
the UI falls back to the snippet.
"""
from __future__ import annotations

import json

import pytest

from app.runtime.management import RuntimeManager


class _Conversation:
    def clear(self):
        pass


class _Runtime:
    providers = {}
    conversation = _Conversation()

    def get_character_info(self):
        return {"card": {"id": "monika"}}


def _manager(tmp_path) -> RuntimeManager:
    return RuntimeManager(base_dir=tmp_path, runtime=_Runtime())


def test_rename_sets_the_title_in_the_list(tmp_path):
    manager = _manager(tmp_path)
    uid = manager.create_history()["history_uid"]

    result = manager.rename_history(uid, "  深夜  调试 Live2D  ")

    assert result == {"history_uid": uid, "title": "深夜 调试 Live2D"}
    listed = {item["uid"]: item for item in manager.get_history_list()}
    assert listed[uid]["title"] == "深夜 调试 Live2D"


def test_the_title_is_persisted_in_the_index_file(tmp_path):
    manager = _manager(tmp_path)
    uid = manager.create_history()["history_uid"]
    manager.rename_history(uid, "甜点账")

    index = json.loads((tmp_path / "data" / "memory" / "histories" / "index.json").read_text("utf-8"))
    assert index[uid]["title"] == "甜点账"


def test_an_empty_name_clears_it_so_the_ui_can_fall_back(tmp_path):
    manager = _manager(tmp_path)
    uid = manager.create_history()["history_uid"]
    manager.rename_history(uid, "临时名字")

    manager.rename_history(uid, "   ")

    listed = {item["uid"]: item for item in manager.get_history_list()}
    assert listed[uid]["title"] is None
    index = json.loads((tmp_path / "data" / "memory" / "histories" / "index.json").read_text("utf-8"))
    assert "title" not in index[uid]


def test_the_name_is_capped_like_the_backend_contract_says(tmp_path):
    manager = _manager(tmp_path)
    uid = manager.create_history()["history_uid"]

    result = manager.rename_history(uid, "名" * 200)

    assert len(result["title"]) == 60


def test_unknown_history_raises(tmp_path):
    manager = _manager(tmp_path)
    with pytest.raises(KeyError):
        manager.rename_history("hist_missing", "x")


def test_another_characters_history_cannot_be_renamed(tmp_path):
    manager = _manager(tmp_path)
    uid = manager.create_history()["history_uid"]
    manager._history_index[uid]["character_id"] = "someone_else"

    with pytest.raises(KeyError):
        manager.rename_history(uid, "偷改别人的")
