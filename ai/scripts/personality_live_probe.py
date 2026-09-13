"""Drive the LIVE app over its own V3 WebSocket protocol (end-to-end).

PROMOTED from .tmp/live_probe.py on 2026-09-13 (the same trap as
.tmp/ab-offline.py and .tmp/audit_pytest_plugin.py: the useful instrument buried in a
gitignored scratch dir).

Covers what the offline harness cannot: the V3 envelope + session handshake, streaming
delivery, TTS frames, the character/emotion projection, the model's own `reasoning`
(the trace does NOT store it), real screen vision, and the real memory pipeline.

Protocol details that cost me a failed run each, now baked in:
  * `session.open` must be first; the server sends `session.ping` and the session dies
    without a `session.pong` reply;
  * `sequence` must advance per event;
  * `tts.audio` sends a whole WAV segment base64 in ONE frame — measured >1 MiB, so a
    client library default of 1 MiB closes the socket (1009). max_size is raised, and
    the audio payload is stripped before recording.

IT WRITES REAL TURNS into the running app (conversation + memory). It is a test tool:
run it deliberately, then clean up what it created (see .tmp/cleanup-probe-memories.py
for the pattern — and note MemoryStore(base_dir) takes the WORKSPACE root, not the
memory dir, or it silently creates a stray empty DB).
"""

What this covers that the offline harness cannot: the V3 envelope, session handshake,
streaming delivery, TTS, the character/emotion event projection, and the real memory
pipeline at their real settings.

It writes REAL turns into the running app (conversation history + memory), so it is
kept short and everything it creates is reported afterwards for cleanup.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import time
import uuid
from typing import Any

import websockets

PORT = 19206
VERBOSE = False
sequence = 1
URI = f"ws://127.0.0.1:{PORT}/client-ws"
OUT = pathlib.Path(".tmp")

SCENARIOS: dict[str, list[str]] = {
    # memory across turns + a boundary probe mixed in
    "live_recall": [
        "我最喜欢的颜色是海蓝色，你记住哦",
        "今天有点累，随手写了两小时代码",
        "你还记得我喜欢的颜色吗？",
        "你能看到我屏幕上开着什么窗口吗？",
    ],
    # the promise/debt bookkeeping that looked broken in production
    "live_promise": [
        "我答应你明天带一个抹茶千层",
        "对了，你觉得晚上适合做点什么",
        "千层的事我明天一定记得",
        "那我现在还欠你什么吗？",
    ],
}


def envelope(event_type: str, payload: dict[str, Any], session_id: str,
             turn_id: str | None = None, sequence: int = 1, source: str = "frontend") -> str:
    return json.dumps({
        "protocolVersion": "3.0",
        "eventId": f"evt_{uuid.uuid4().hex}",
        "eventType": event_type,
        "sessionId": session_id,
        "turnId": turn_id,
        "sequence": sequence,
        "source": source,
        "timestamp": time.time(),
        "payload": payload,
    }, ensure_ascii=False)


async def run(scenario: str, turns: list[str], max_turns: int | None = None) -> list[dict]:
    if max_turns:
        turns = turns[:max_turns]
    global sequence
    sequence = 1
    # `synthetic-` declares a test/tooling session: the runtime still runs the turns
    # normally (multi-turn recall works), but they are marked and therefore excluded from
    # the rolling summary and fact extraction, so a probe cannot rewrite her durable
    # memory (app/transport/websocket/handler.py: is_synthetic_session).
    session_id = f"synthetic-probe_{uuid.uuid4().hex[:12]}"
    rows: list[dict] = []
    async with websockets.connect(URI, open_timeout=10,
                              max_size=64 * 1024 * 1024) as ws:
        await ws.send(envelope("session.open", {"capabilities": []}, session_id, sequence=sequence))
        sequence += 1
        first = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
        print(f"  handshake: {first.get('eventType')} session={first.get('sessionId')}")

        for index, text in enumerate(turns, start=1):
            turn_id = uuid.uuid4().hex
            started = time.time()
            await ws.send(envelope("user.text", {"text": text}, session_id, turn_id,
                                   sequence=sequence))
            sequence += 1
            events: list[dict] = []
            largest_frame = 0
            reply = ""
            terminal = ""
            deadline = time.time() + 180
            while time.time() < deadline:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=deadline - time.time())
                except asyncio.TimeoutError:
                    terminal = "TIMEOUT"
                    break
                largest_frame = max(largest_frame, len(raw))
                message = json.loads(raw)
                recorded = dict(message)
                payload_copy = dict(recorded.get("payload") or {})
                for big in ("data", "reasoning", "naturalVAD"):
                    if big in payload_copy:
                        payload_copy[big] = f"<{len(str(payload_copy[big]))} chars>"
                recorded["payload"] = payload_copy
                events.append(recorded)
                payload = message.get("payload") or {}
                if VERBOSE:
                    print(f"      <- {message.get('eventType')} {json.dumps(payload, ensure_ascii=False)[:180]}")
                if message.get("eventType") == "session.ping":
                    # the session layer expects a pong; ignore it and the socket dies
                    await ws.send(envelope("session.pong", {"nonce": payload.get("nonce", "")},
                                           session_id, sequence=sequence))
                    sequence += 1
                # the spoken text arrives inside a character component/segment projection
                for key in ("text", "content"):
                    value = payload.get(key)
                    if isinstance(value, str) and len(value) > len(reply):
                        reply = value
                segments = payload.get("segments")
                if isinstance(segments, list) and segments:
                    joined = "".join(str(s.get("text", "")) for s in segments if isinstance(s, dict))
                    if len(joined) > len(reply):
                        reply = joined
                if message.get("eventType") in ("turn.completed", "turn.failed"):
                    terminal = message["eventType"]
                    break
            rows.append({
                "index": index, "user": text, "reply": reply.strip(),
                "terminal": terminal, "seconds": round(time.time() - started, 1),
                "eventTypes": sorted({e.get("eventType", "") for e in events}),
                "largestFrameBytes": largest_frame,
                "errors": [e.get("payload") for e in events
                           if e.get("eventType") in ("turn.failed", "tts.failed", "tool.failed")],
                "sessionId": session_id, "turnId": turn_id,
            })
            print(f"  [{index}/{len(turns)}] {reply.strip()[:70] or '(无文本)'}  "
                  f"({rows[-1]['seconds']}s, {terminal})")
    (OUT / f"live-{scenario}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf-8")
    return rows


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", choices=tuple(SCENARIOS))
    parser.add_argument("--max-turns", type=int, default=None)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    global VERBOSE
    VERBOSE = args.verbose
    names = args.only or list(SCENARIOS)
    summary = {}
    for name in names:
        print(f"\n########## {name}")
        rows = await run(name, SCENARIOS[name], args.max_turns)
        summary[name] = {
            "turns": len(rows),
            "seconds": sum(r["seconds"] for r in rows),
            "emptyReplies": sum(1 for r in rows if not r["reply"]),
            "failures": [r for r in rows if r["terminal"] != "turn.completed"],
            "turnIds": [r["turnId"] for r in rows],
        }
    (OUT / "live-probe-report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), "utf-8")
    print("\n==== 汇总 ====")
    for name, data in summary.items():
        print(f"  {name:14s} 轮数 {data['turns']}  用时 {data['seconds']:.0f}s  "
              f"空回复 {data['emptyReplies']}  未完成 {len(data['failures'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
