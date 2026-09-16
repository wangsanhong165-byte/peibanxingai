"""Observe the RUNNING app from inside its renderer, without touching the desktop.

The app must be launched with a DevTools port:

    cd frontend
    node_modules/electron/dist/electron.exe . --remote-debugging-port=9222 \
        --disable-backgrounding-occluded-windows --disable-renderer-backgrounding

Those two Chromium switches keep the animation loop running while the window is
occluded or minimised, which is what makes this a background measurement.

Frames come from Page.startScreencast (renderer side), so no screen capture is
involved: the window may be behind other windows, minimised, or on no visible
desktop at all. Frame arrivals double as a change detector — the screencast only
emits a frame when the page actually repaints.

The app's own runtime snapshot is sampled alongside, including every resolved
native parameter the model is being driven with. `metric_live2d_motion.py`
turns the resulting manifest into numbers.

Why this exists (2026-09-15): every earlier probe read the 4 Hz snapshot, so the
whole suite was structurally blind to anything that happens faster than 250 ms,
and none of them tracked the two channels the calibration calls most visible
(ears, tail root). See docs/live2d-background-observation.md.
"""

from __future__ import annotations

import argparse
import base64
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

TRACKED = (
    "ParamAngleX", "ParamAngleY", "ParamAngleZ",
    "ParamBodyAngleX", "ParamBodyAngleY", "ParamBodyAngleZ",
    "ParamEyeBallX", "ParamEyeBallY",
    "Param239", "Param250",
    "Param_Angle_Rotation_1_ArtMesh572",
    "ParamMouthOpenY", "ParamBreath",
)

SNAPSHOT_JS = """(tracked) => {
  const snapshot = globalThis.__SOULLINK_RUNTIME_SNAPSHOT__;
  if (!snapshot) return null;
  const all = snapshot.resolvedParameters || {};
  const values = {};
  for (const key of tracked) {
    const value = all[key];
    if (typeof value === 'number' && Number.isFinite(value)) values[key] = value;
  }
  return {
    activity: snapshot.activity || '',
    expression: (snapshot.expression && snapshot.expression.name) || '',
    expressionIntensity: (snapshot.expression && snapshot.expression.intensity) || 0,
    activeRequests: ((snapshot.motion || {}).activeRequests || [])
      .map(entry => entry.name || entry.owner || ''),
    director: snapshot.director || {},
    intentAudit: snapshot.intentAudit || {},
    idle: snapshot.idle || {},
    // The ambient layer owns the continuous posture (speech sway + emotion
    // stance) — needed to attribute a HELD offset: the gesture plan is transient,
    // so anything that sits still on one side comes from here or from tracking.
    ambient: snapshot.ambient || {},
    tracking: snapshot.tracking || {},
    attention: snapshot.attention || {},
    frame: snapshot.frame || {},
    lipSync: snapshot.lipSync || {},
    values,
  };
}"""

SUBMIT_JS = """(text) => {
  const box = document.querySelector('input[placeholder="想聊点什么？"]');
  if (!box) return { ok: false, reason: 'no-composer' };
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  setter.call(box, text);
  box.dispatchEvent(new Event('input', { bubbles: true }));
  try { box.focus(); } catch (error) {}
  const send = document.querySelector('button[aria-label="发送"], button.send-button');
  if (!send) return { ok: false, reason: 'no-send-button' };
  send.click();
  return { ok: true };
}"""

# UI rects in CSS pixels, so the metric can mask live interface out of the
# frame-difference. A variance-based crop alone attaches to whatever moves —
# streaming reply text and panel refreshes are exactly that, and they sit right
# next to the character (measured 2026-09-15: an unmasked box reported a
# 200-level frame difference that was pure text).
UI_RECTS_JS = """() => {
  const rects = [];
  const push = (node) => {
    const rect = node.getBoundingClientRect();
    if (rect.width < 8 || rect.height < 8) return;
    rects.push({ x: rect.x, y: rect.y, width: rect.width, height: rect.height });
  };
  for (const selector of ['.composer', '[class*=composer]', '[class*=panel]',
                          'aside', 'header', 'footer', 'nav']) {
    document.querySelectorAll(selector).forEach(push);
  }
  return {
    rects,
    viewport: { width: innerWidth, height: innerHeight },
    devicePixelRatio,
  };
}"""


OPEN_LIVE2D_JS = """() => {
  const nav = document.querySelector('[aria-label="Live2D"]');
  if (!nav) return 'no-nav';
  nav.click();
  return 'opened';
}"""

AUDITION_JS = """(name) => {
  for (const node of document.querySelectorAll('button')) {
    if ((node.textContent || '').trim() === name) { node.click(); return 'clicked ' + name; }
  }
  return 'button-not-found';
}"""


def wait_for_app_page(context: Any, timeout_s: float) -> Any:
    """The Electron window starts on a file:// bootstrap screen and only becomes
    the app once the bridge answers. Waiting here is what lets this be a
    passive observer of whatever the user is doing instead of a driver that
    needs its own turn."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        for candidate in context.pages:
            if candidate.url.startswith("http"):
                return candidate
        time.sleep(0.5)
    urls = [page.url for page in context.pages]
    raise SystemExit(f"no http app page after {timeout_s:.0f}s (saw: {urls})")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cdp", default="http://127.0.0.1:9222")
    parser.add_argument("--duration", type=float, default=40.0)
    parser.add_argument("--out", type=Path, default=Path(".tmp/live2d-observe"))
    parser.add_argument("--label", default="run")
    parser.add_argument("--prompt", default="", help="submit this chat prompt after starting")
    parser.add_argument("--delay", type=float, default=3.0, help="seconds before the prompt")
    parser.add_argument("--no-frames", action="store_true",
                        help="parameters only (kilobytes instead of megabytes)")
    parser.add_argument("--max-width", type=int, default=900)
    parser.add_argument("--page-wait", type=float, default=150.0,
                        help="seconds to wait for the app page to load")
    parser.add_argument("--audition", default="",
                        help="emotion label to re-fire every few seconds: the audition path "
                             "produces the SAME gesture every time, which is what makes "
                             "before/after pixel comparison valid (live conversation does not)")
    parser.add_argument("--audition-every", type=float, default=4.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    frames: list[dict] = []
    snapshots: list[dict] = []
    ui_rects: list[dict] = []
    viewport: dict = {}
    started = time.monotonic()
    submitted = False

    def sample_ui() -> None:
        try:
            payload = page.evaluate(UI_RECTS_JS)
        except Exception:
            return
        nonlocal viewport
        viewport = payload.get("viewport") or viewport
        for rect in payload.get("rects") or []:
            if rect not in ui_rects:
                ui_rects.append(rect)

    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(args.cdp)
        context = browser.contexts[0]
        page = wait_for_app_page(context, args.page_wait)
        cdp = context.new_cdp_session(page)
        print(f"attached: {page.url}")

        def on_frame(event: dict) -> None:
            index = len(frames)
            raw = base64.b64decode(event["data"])
            path = args.out / f"{args.label}_{index:05d}.jpg"
            path.write_bytes(raw)
            frames.append({
                "index": index,
                "atMs": round(event.get("metadata", {}).get("timestamp", 0) * 1000, 1),
                "wallMs": round((time.monotonic() - started) * 1000, 1),
                "bytes": len(raw),
                "path": path.name,
            })
            try:
                cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
            except Exception:
                pass

        if not args.no_frames:
            cdp.on("Page.screencastFrame", on_frame)
            cdp.send("Page.enable")
            cdp.send("Page.startScreencast", {
                "format": "jpeg", "quality": 82, "everyNthFrame": 1,
                "maxWidth": args.max_width,
            })

        deadline = time.monotonic() + args.duration
        next_snapshot = 0.0
        next_ui = 0.0
        next_audition = 0.0
        audition_opened = False
        sample_ui()
        while time.monotonic() < deadline:
            page.wait_for_timeout(100)          # pumps CDP events -> frames
            elapsed = time.monotonic() - started
            if args.prompt and not submitted and elapsed >= args.delay:
                submitted = True
                print("submit:", json.dumps(page.evaluate(SUBMIT_JS, args.prompt),
                                            ensure_ascii=False))
            if args.audition and elapsed >= next_audition:
                next_audition = elapsed + args.audition_every
                if not audition_opened:
                    audition_opened = True
                    print("panel:", page.evaluate(OPEN_LIVE2D_JS))
                    page.wait_for_timeout(700)
                print("audition:", page.evaluate(AUDITION_JS, args.audition))
            if elapsed >= next_ui:
                next_ui = elapsed + 5.0         # the chat overlay appears mid-turn
                sample_ui()
            if elapsed >= next_snapshot:
                next_snapshot = elapsed + 0.25
                try:
                    snapshot = page.evaluate(SNAPSHOT_JS, TRACKED)
                except Exception:
                    continue
                if snapshot:
                    snapshot["wallMs"] = round(elapsed * 1000, 1)
                    snapshots.append(snapshot)

        if not args.no_frames:
            cdp.send("Page.stopScreencast")

    activities: dict[str, int] = {}
    for snapshot in snapshots:
        activities[snapshot["activity"]] = activities.get(snapshot["activity"], 0) + 1
    manifest = {
        "label": args.label,
        "prompt": args.prompt,
        "durationSeconds": args.duration,
        "frameCount": len(frames),
        "effectiveFps": round(len(frames) / args.duration, 2),
        "snapshotCount": len(snapshots),
        "activities": activities,
        "uiRects": ui_rects,
        "viewport": viewport,
        "frames": frames,
        "snapshots": snapshots,
    }
    path = args.out / f"{args.label}_manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({key: value for key, value in manifest.items()
                      if key not in ("frames", "snapshots")}, ensure_ascii=False))
    print("manifest:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
