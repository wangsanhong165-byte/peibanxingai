"""Streamed reply parsing: segment boundaries must survive any chunk split."""

from __future__ import annotations

import json

from app.runtime.stream_json import SegmentStreamParser

ENVELOPE = (
    '{"segments":['
    '{"text":"第一段。","emotion":"playful","behavior":"speak"},'
    '{"text":"第二段，包含 {括号} 与 \\"引号\\"。","emotion":"happy","behavior":"speak"}'
    '],"tool_calls":[],"final_reply":"第一段。第二段，包含 {括号} 与 \\"引号\\"。"}'
)


def test_parser_finds_every_segment_across_arbitrary_splits():
    for size in (1, 3, 7, 13, 64, len(ENVELOPE)):
        parser = SegmentStreamParser()
        collected = []
        for start in range(0, len(ENVELOPE), size):
            collected.extend(parser.feed(ENVELOPE[start:start + size]))
        assert len(collected) == 2, f"chunk size {size} lost a segment"
        assert [item["text"] for item in collected] == [
            "第一段。", '第二段，包含 {括号} 与 "引号"。',
        ]
        assert parser.complete is True
        assert parser.broken is False


def test_parser_reports_segments_before_the_envelope_ends():
    parser = SegmentStreamParser()
    head = '{"segments":[{"text":"只有一段。","emotion":"calm","behavior":"speak"}]'
    completed = parser.feed(head)

    assert [item["text"] for item in completed] == ["只有一段。"]
    assert parser.array_closed is True
    # final_reply and tool_calls are still streaming, but the segment list is
    # already final — that is what early delivery waits for.
    parser.feed(',"tool_calls":[],"final_reply":"只有一段。"}')
    assert parser.complete is True


def test_parser_handles_nested_objects_inside_a_segment():
    parser = SegmentStreamParser()
    payload = json.dumps(
        {
            "segments": [
                {
                    "text": "带动作计划。",
                    "emotion": "happy",
                    "motionPlan": {"durationMs": 900, "steps": [{"atMs": 0, "durationMs": 400}]},
                }
            ],
            "tool_calls": [],
            "final_reply": "带动作计划。",
        },
        ensure_ascii=False,
    )

    collected = []
    for index in range(0, len(payload), 5):
        collected.extend(parser.feed(payload[index:index + 5]))

    assert len(collected) == 1
    assert collected[0]["motionPlan"]["steps"][0]["durationMs"] == 400
    assert parser.complete is True


def test_parser_goes_broken_instead_of_raising_on_bad_json():
    parser = SegmentStreamParser()

    completed = parser.feed('{"segments":[{"text":"坏掉的段",,}]}')

    assert completed == []
    assert parser.broken is True
    assert parser.complete is False


def test_parser_waits_for_a_key_split_across_deltas():
    parser = SegmentStreamParser()

    assert parser.feed('{"segm') == []
    assert parser.feed('ents":[') == []
    assert [item["text"] for item in parser.feed('{"text":"到了。","emotion":"calm"}]')] == ["到了。"]
    assert parser.array_closed is True


def test_parser_ignores_envelopes_without_a_segments_array():
    parser = SegmentStreamParser()

    assert parser.feed("就是一句普通的回答，没有结构化输出。") == []
    assert parser.complete is False
    assert parser.broken is False
