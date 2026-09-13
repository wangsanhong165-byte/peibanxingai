"""A synthetic (test/tooling) turn must never become durable memory.

Measured 2026-09-13: a live probe's turns were stored as facts about the user
(`用户对鲸鱼娘说"我好像有点喜欢你了"`), and a probe line about a bereavement still shaped a
completely different session ten minutes later ("拿丧事当借口硬要我念台词"). The mechanism
added here:

  * the websocket ingress marks turns from a `synthetic-` session
    (`app/transport/websocket/handler.py`, `is_synthetic_session`);
  * the marker rides in TurnInput.metadata -> the memory payload -> `log_turn(metadata=...)`
    -> the `logs.metadata_json` column (which already existed);
  * `MemoryStore.summary_window` drops those rows, and that window is what the rolling
    summary and the fact extractor read.

Deliberately NOT gated: the prompt's short-term history (`history_messages`), so a
multi-turn test still sees its own preceding turns.
"""
from __future__ import annotations

import sqlite3
import unittest

from app.memory.store import MemoryStore, _metadata_is_synthetic
from app.transport.websocket.handler import SYNTHETIC_SESSION_PREFIX, is_synthetic_session


class TestSyntheticSessionDetection(unittest.TestCase):
    def test_prefix_marks_a_synthetic_session(self) -> None:
        self.assertTrue(is_synthetic_session(f"{SYNTHETIC_SESSION_PREFIX}tease_1"))
        self.assertTrue(is_synthetic_session("synthetic-"))

    def test_ordinary_sessions_are_not_synthetic(self) -> None:
        for session_id in ("", None, "abc-123", "session_1", "unsynthetic-1"):
            with self.subTest(session_id=session_id):
                self.assertFalse(is_synthetic_session(session_id))


class TestSummaryWindowSkipsSynthetic(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        import pathlib
        self._dir = pathlib.Path(tempfile.mkdtemp(prefix="synth-"))
        self.store = MemoryStore(str(self._dir))
        self.char = "jingyu"

    def tearDown(self) -> None:
        import shutil
        shutil.rmtree(self._dir, ignore_errors=True)

    def _log(self, text: str, *, synthetic: bool) -> None:
        self.store.log_turn(
            text, {"reply_text": "好"}, character_id=self.char, history_uid="h-synth-test",
            metadata={"synthetic": True} if synthetic else {},
        )

    def test_synthetic_rows_are_absent_from_the_summary_window(self) -> None:
        for index in range(6):
            self._log(f"真实对话第{index}轮，聊的是咖啡和作息", synthetic=False)
        for index in range(6):
            self._log(f"测试轮次第{index}轮，探针灌进来的内容", synthetic=True)
        window = self.store.summary_window(self.char, after_log_id=0, keep_recent=2, limit=100)
        joined = " ".join(str(row.get("content", "")) for row in window)
        self.assertIn("真实对话", joined)
        self.assertNotIn("测试轮次", joined, "synthetic turns must not feed summary/extraction")

    def test_the_turns_are_still_visible_to_the_prompt_history(self) -> None:
        self._log("真实的那一句", synthetic=False)
        self._log("测试的那一句", synthetic=True)
        history = self.store.history_messages("h-synth-test", character_id=self.char)
        texts = " ".join(str(item.get("content", "")) for item in history)
        self.assertIn("测试的那一句", texts,
                      "short-term history must keep them or multi-turn probes break")

    def test_metadata_helper_is_fail_open_for_real_rows(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT '{}' AS metadata_json").fetchone()
        self.assertFalse(_metadata_is_synthetic(row))


if __name__ == "__main__":
    unittest.main()
