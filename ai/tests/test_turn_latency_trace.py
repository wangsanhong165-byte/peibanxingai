"""Latency instrumentation: turn milestones and the recorder's latency block."""

from __future__ import annotations

import time
from pathlib import Path

from app.runtime.character_turn import CharacterTurn, TurnInput
from app.runtime.turn_recorder import TurnRecorder


def test_mark_measures_from_turn_start():
    turn = CharacterTurn(input=TurnInput(text="你好"))
    turn.started_at = time.perf_counter() - 1.25

    elapsed = turn.mark("text_ready")

    assert 1200 <= elapsed <= 1400
    assert turn.metrics["text_ready_ms"] == elapsed


def test_recorder_persists_latency_block(tmp_path: Path):
    recorder = TurnRecorder(tmp_path / "turns.db")
    turn = CharacterTurn(input=TurnInput(text="你好"))
    turn.reply_text = "在的"
    turn.started_at = time.perf_counter() - 0.5
    turn.mark("text_ready")
    turn.mark("tts_first_clip")
    turn.metrics["DecisionStep_ms"] = 400.0
    turn.metrics["TTSStep_ms"] = 100.0
    turn.metrics["e2e_latency_ms"] = 900.0
    turn.output.audio = b"RIFF"

    recorder.record(turn)

    detail = recorder.get_turn(turn.turn_id)
    latency = detail["latency"]
    assert latency["e2eMs"] == 900.0
    assert 480 <= latency["textReadyMs"] <= 520
    assert 480 <= latency["ttsFirstClipMs"] <= 520
    assert latency["llmFirstTokenMs"] is None
    assert latency["stepsMs"]["DecisionStep"] == 400.0
    assert latency["stepsMs"]["TTSStep"] == 100.0
    # e2e stays out of the reconstructed per-step timeline
    assert all("e2e" not in event["event"].lower() for event in detail["timeline"])


def test_latency_block_is_empty_when_nothing_was_measured(tmp_path: Path):
    recorder = TurnRecorder(tmp_path / "turns.db")
    turn = CharacterTurn(input=TurnInput(text="你好"))

    recorder.record(turn)

    latency = recorder.get_turn(turn.turn_id)["latency"]
    assert latency["e2eMs"] is None
    assert latency["textReadyMs"] is None
    assert latency["ttsFirstClipMs"] is None
    assert latency["llmFirstTokenMs"] is None
    assert latency["stepsMs"] == {}
