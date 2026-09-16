"""Turn a `probe_live2d_background.py` manifest into liveliness numbers.

Two levels, both reported per phase (idle vs the active speech window, taken
from the app's own activity field):

  * parameters — native travel per channel, from the app's resolved values.
    Frame-rate independent, so this is the number to trust.
  * pixels — frame-difference YAVG inside a character box located by TEMPORAL
    variance (no fixed crop can drift when panels open or the model moves),
    normalised to a 30 fps interval, plus motion-frame ratio and longest
    stillness. Reference points: `docs/acceptance-motion-curve.ps1` wants
    AVG 5-6; the Neuro reference never sits still longer than 1 s and moves on
    90% of frames.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

# Native bands, from docs/live2d-axis-visibility-calibration-2026-09-08.md:27-43.
BANDS = {
    "ParamAngleX": ("head.x", 60, "ALIVE strong"),
    "ParamAngleY": ("head.y", 60, "ALIVE strong"),
    "ParamAngleZ": ("head.z", 60, "ALIVE strong"),
    "Param239": ("ear.left", 2, "ALIVE weak"),
    "Param250": ("ear.right", 2, "ALIVE"),
    "Param_Angle_Rotation_1_ArtMesh572": ("tail.root", 90, "ALIVE strong"),
    "ParamEyeBallX": ("eye.x", 2, "ALIVE"),
    "ParamEyeBallY": ("eye.y", 2, "ALIVE weak"),
    "ParamBodyAngleX": ("body.x", 20, "DEAD"),
    "ParamBodyAngleY": ("body.y", 20, "DEAD"),
    "ParamBodyAngleZ": ("body.z", 20, "DEAD"),
    "ParamMouthOpenY": ("mouth.open", 1, "ALIVE (lip sync)"),
    "ParamBreath": ("breath", 1, "FAINT"),
}
SCALE = 0.34


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", nargs="+", type=Path)
    parser.add_argument("--threshold", type=float, default=1.0)
    parser.add_argument("--no-pixels", action="store_true")
    return parser.parse_args()


def phases(snapshots: list[dict]) -> dict[str, list[dict]]:
    return {
        "idle": [s for s in snapshots if s.get("activity") == "idle"],
        "preparing": [s for s in snapshots if s.get("activity") in ("thinking", "listening")],
        "speaking": [s for s in snapshots if s.get("activity") == "speaking"],
    }


def stillness(times: np.ndarray, moving: np.ndarray) -> float:
    longest = 0.0
    run_start: float | None = None
    for index, is_moving in enumerate(moving):
        if is_moving:
            run_start = None
            continue
        if run_start is None:
            run_start = times[index - 1] if index else times[index]
        longest = max(longest, times[index] - run_start)
    return longest


def load_small(path: Path) -> np.ndarray:
    from PIL import Image
    image = Image.open(path).convert("L")
    return np.asarray(image.resize(
        (max(1, int(image.width * SCALE)), max(1, int(image.height * SCALE))),
        Image.BILINEAR), dtype=np.float32)


def locate_character(variance: np.ndarray, cols: int = 28, rows: int = 18) -> tuple[int, int, int, int]:
    """Bounding box of the largest connected moving mass.

    A plain variance threshold attaches to anything that moves — including live
    UI (streaming reply text, panels refreshing, a composer appearing). Those
    are thin, small, high-contrast blobs; the character is one large contiguous
    mass. Keeping the biggest 4-connected cluster of active grid cells is what
    separates them (measured 2026-09-15: without this the box collapsed onto the
    chat overlay and reported a 200-level frame difference that was pure text).
    """
    height, width = variance.shape
    cell_h = max(1, height // rows)
    cell_w = max(1, width // cols)
    activity = np.zeros((rows, cols))
    for row in range(rows):
        for col in range(cols):
            block = variance[row * cell_h:(row + 1) * cell_h, col * cell_w:(col + 1) * cell_w]
            activity[row, col] = float(block.mean()) if block.size else 0.0
    peak = float(activity.max())
    if peak <= 0:
        return (0, 0, width, height)
    active = activity > peak * 0.18
    seen = np.zeros_like(active, dtype=bool)
    best: list[tuple[int, int]] = []
    for row in range(rows):
        for col in range(cols):
            if not active[row, col] or seen[row, col]:
                continue
            stack = [(row, col)]
            seen[row, col] = True
            cluster: list[tuple[int, int]] = []
            while stack:
                current_row, current_col = stack.pop()
                cluster.append((current_row, current_col))
                for delta_row, delta_col in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    next_row, next_col = current_row + delta_row, current_col + delta_col
                    if (0 <= next_row < rows and 0 <= next_col < cols
                            and active[next_row, next_col] and not seen[next_row, next_col]):
                        seen[next_row, next_col] = True
                        stack.append((next_row, next_col))
            if len(cluster) > len(best):
                best = cluster
    if not best:
        return (0, 0, width, height)
    cluster_rows = [row for row, _ in best]
    cluster_cols = [col for _, col in best]
    return (min(cluster_cols) * cell_w, min(cluster_rows) * cell_h,
            min(width, (max(cluster_cols) + 1) * cell_w),
            min(height, (max(cluster_rows) + 1) * cell_h))


def ui_mask_for(manifest: dict, shape: tuple[int, int]) -> np.ndarray:
    """Boolean mask of live interface, from the DOM rects recorded at capture.

    Rects are in CSS pixels; frames are downscaled, so they are rescaled here.
    Without this the frame-difference includes streaming reply text and panel
    refreshes, which sit beside the character and move more than it does.
    """
    height, width = shape
    mask = np.zeros((height, width), dtype=bool)
    viewport = manifest.get("viewport") or {}
    view_width = float(viewport.get("width") or 0)
    view_height = float(viewport.get("height") or 0)
    if not view_width or not view_height:
        return mask
    scale_x = width / view_width
    scale_y = height / view_height
    for rect in manifest.get("uiRects") or []:
        left = max(0, int((rect["x"] - 2) * scale_x))
        top = max(0, int((rect["y"] - 2) * scale_y))
        right = min(width, int((rect["x"] + rect["width"] + 2) * scale_x))
        bottom = min(height, int((rect["y"] + rect["height"] + 2) * scale_y))
        if right > left and bottom > top:
            mask[top:bottom, left:right] = True
    return mask


def pixel_metrics(base: Path, manifest: dict, threshold: float) -> None:
    frames = manifest["frames"]
    if not frames:
        print("  pixels: no frames captured (--no-frames)")
        return
    snapshots = manifest["snapshots"]
    times = np.array([f["wallMs"] for f in frames], dtype=np.float64) / 1000.0
    count = 0
    mean_acc = None
    m2_acc = None
    for frame in frames:
        image = load_small(base / frame["path"])
        if mean_acc is None:
            mean_acc = np.zeros_like(image)
            m2_acc = np.zeros_like(image)
        count += 1
        delta = image - mean_acc
        mean_acc += delta / count
        m2_acc += delta * (image - mean_acc)
    variance = m2_acc / max(1, count)
    ui = ui_mask_for(manifest, variance.shape)
    masked_share = float(ui.mean())
    variance = np.where(ui, 0.0, variance)
    box = locate_character(variance)

    keep = ~ui[box[1]:box[3], box[0]:box[2]]
    inside = np.full(len(frames), np.nan)
    previous = None
    total_diff = 0.0
    total_time = 0.0
    for index, frame in enumerate(frames):
        image = load_small(base / frame["path"])
        if previous is not None and keep.any():
            dt = times[index] - times[index - 1]
            # Screencast frames arrive in bursts; a pair a millisecond apart
            # would otherwise normalise to a nonsense triple-digit difference
            # (measured: max 534 on an 8-bit channel). Drop those pairs and fold
            # the rest into a time-weighted mean, which is rate-independent.
            if 1 / 240 <= dt <= 0.5:
                crop_a = image[box[1]:box[3], box[0]:box[2]]
                crop_b = previous[box[1]:box[3], box[0]:box[2]]
                raw = float(np.abs(crop_a - crop_b)[keep].mean())
                inside[index] = raw * (1 / 30) / dt
                total_diff += raw
                total_time += dt
        previous = image
    time_weighted_mean = (total_diff / total_time) * (1 / 30) if total_time else 0.0

    speaking = [s["wallMs"] / 1000.0 for s in snapshots if s.get("activity") == "speaking"]
    preparing = [s["wallMs"] / 1000.0 for s in snapshots if s.get("activity") in ("thinking", "listening")]
    active_lo = min(preparing + speaking) if (preparing or speaking) else None
    active_hi = max(speaking) if speaking else (max(preparing) if preparing else None)
    valid = ~np.isnan(inside)
    print(f"  characterBox {box[2] - box[0]}x{box[3] - box[1]} (downscaled x{SCALE}) "
          f"-> full {int((box[2] - box[0]) / SCALE)}x{int((box[3] - box[1]) / SCALE)}  "
          f"UI masked {masked_share * 100:.0f}% of frame  "
          f"time-weighted mean {time_weighted_mean:.2f}")

    def report(name: str, mask_array: np.ndarray) -> None:
        values = inside[mask_array]
        if not len(values):
            return
        moving = values > threshold
        ordered = np.sort(values)
        print(f"  [{name:12}] n={len(values):5} mean={values.mean():5.2f} "
              f"median={np.median(values):5.2f} p90={ordered[int(len(ordered) * 0.9)]:5.2f} "
              f"max={values.max():5.2f}  moving>{threshold:g}={moving.mean() * 100:5.1f}%  "
              f"longestStill={stillness(times[mask_array], moving):4.2f}s")

    report("whole", valid)
    if active_lo is not None:
        report("idle", valid & (times <= active_lo))
        report("active", valid & (times >= active_lo) & (times <= active_hi))
    else:
        report("idle", valid)


def lifelike_metrics(manifest: dict) -> None:
    """Numbers for the thing the user actually grades: does it read as a person.

    Two ways animation reads as animation rather than as a person, both visible
    without pixels:

      * dead spots — while talking, a real body is never a statue;
      * metronomic gesture rate — a real speaker's gestures do not land at fixed
        intervals, so the spread of inter-onset intervals is as important as
        their average.
    """
    snapshots = [s for s in manifest.get("snapshots", []) if s.get("activity") == "speaking"]
    if len(snapshots) < 4:
        print("  lifelike: not enough speaking samples")
        return
    times = [s["wallMs"] / 1000.0 for s in snapshots]
    keys = [key for key, (_, _, _) in BANDS.items()
            if all(key in s.get("values", {}) for s in snapshots)]

    still_floor = {key: BANDS[key][1] * 0.01 for key in keys}
    still = 0
    longest = 0.0
    run_start = None
    for index in range(1, len(snapshots)):
        moved = any(abs(snapshots[index]["values"][key] - snapshots[index - 1]["values"][key])
                    > still_floor[key] for key in keys)
        if moved:
            run_start = None
        else:
            still += 1
            run_start = times[index - 1] if run_start is None else run_start
            longest = max(longest, times[index] - run_start)
    print(f"  lifelike: still samples {still / (len(snapshots) - 1) * 100:.0f}% of speech, "
          f"longest still {longest:.2f}s")

    for key in ("ParamAngleZ", "ParamAngleY", "Param250",
                "Param_Angle_Rotation_1_ArtMesh572"):
        if key not in keys:
            continue
        threshold = BANDS[key][1] * 0.05
        series = [s["values"][key] for s in snapshots]
        onsets: list[float] = []
        for index in range(1, len(series)):
            if abs(series[index] - series[index - 1]) <= threshold:
                continue
            if onsets and times[index] - onsets[-1] < 0.6:
                continue
            onsets.append(times[index])
        if len(onsets) < 3:
            continue
        gaps = [onsets[index] - onsets[index - 1] for index in range(1, len(onsets))]
        mean = sum(gaps) / len(gaps)
        spread = (sum((gap - mean) ** 2 for gap in gaps) / len(gaps)) ** 0.5
        print(f"    {BANDS[key][0]:<10} gestures {len(onsets):3}  "
              f"mean gap {mean:4.2f}s  spread {spread:4.2f}s  CV {spread / mean if mean else 0:.2f} "
              f"(metronome = 0.00)")

    # Saturation guard: several writers sum into a narrow channel (emotion
    # stance + voice accent + beat accent all land on the ears, whose real range
    # is -1..1), and a pinned channel cannot express anything. Anything sitting
    # at the stop is a defect, not emphasis.
    for key in ("Param239", "Param250"):
        if key not in keys:
            continue
        limit = BANDS[key][1] / 2
        at_stop = sum(1 for s in snapshots if abs(s["values"][key]) >= limit * 0.97)
        print(f"    {BANDS[key][0]:<10} at the stop {at_stop / len(snapshots) * 100:5.1f}% of speech "
              f"(0% = never pinned)")

    # Lateral balance: "总是往左" is a one-sided SIGN pattern, not an amount.
    # Counted per sample (not per gesture) so a held offset shows up too.
    for key in ("ParamAngleX", "ParamAngleZ"):
        if key not in keys:
            continue
        floor = BANDS[key][1] * 0.04
        left = sum(1 for s in snapshots if s["values"][key] < -floor)
        right = sum(1 for s in snapshots if s["values"][key] > floor)
        if left + right < 4:
            continue
        print(f"    {BANDS[key][0]:<10} lateral samples  left {left:3}  right {right:3}  "
              f"left share {left / (left + right) * 100:.0f}%  (50% = balanced)")


def parameter_metrics(manifest: dict) -> None:
    grouped = phases(manifest["snapshots"])
    print(f"  snapshot activities {manifest.get('activities', {})}")
    print(f"  {'channel':<14}{'verdict':<16}{'idle span':>10}{'speak span':>12}{'%band':>8}"
          f"{'tail peaks':>34}")
    for key, (label, band, verdict) in BANDS.items():
        speaking = [s["values"][key] for s in grouped["speaking"] if key in s.get("values", {})]
        idle = [s["values"][key] for s in grouped["idle"] if key in s.get("values", {})]
        if not speaking:
            continue
        span = max(speaking) - min(speaking)
        idle_span = (max(idle) - min(idle)) if idle else float("nan")
        peaks: list[tuple[float, float]] = []
        times = [s["wallMs"] / 1000.0 for s in grouped["speaking"]]
        for index in range(1, len(speaking) - 1):
            value = speaking[index]
            # Threshold follows the channel's own band: 5% of it, with a small
            # floor so narrow channels (ears ±1, mouth 0..1) still report peaks.
            if abs(value) < max(0.4, band * 0.05):
                continue
            if abs(value) >= abs(speaking[index - 1]) and abs(value) >= abs(speaking[index + 1]):
                if peaks and abs(times[index] - peaks[-1][1]) < 0.9:
                    continue
                peaks.append((value, times[index]))
        shown = ",".join(f"{value:.1f}" for value, _ in peaks[:8])
        print(f"  {label:<14}{verdict:<16}{idle_span:>10.2f}{span:>12.2f}"
              f"{100 * span / band:>7.1f}%{('  ' + shown) if shown else '':>34}")


def main() -> int:
    args = parse_args()
    for manifest_path in args.manifests:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        print(f"===== {manifest_path.stem}  ({manifest.get('durationSeconds')}s, "
              f"{manifest.get('frameCount')} frames @ {manifest.get('effectiveFps')} fps)")
        if manifest.get("prompt"):
            print(f"  prompt: {manifest['prompt'][:60]}")
        parameter_metrics(manifest)
        lifelike_metrics(manifest)
        if not args.no_pixels:
            pixel_metrics(manifest_path.parent, manifest, args.threshold)
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
