"""Look into a recorded run (see pantilt/bag.py for what is recorded).

    python -m pantilt.tools.bag info            # topics, rates and reply times
    python -m pantilt.tools.bag delay           # where the delay comes from
    python -m pantilt.tools.bag play            # watch it, with the commands
    python -m pantilt.tools.bag info data/logs/2026-11-25_185233_ping_pong_ball

Without a folder, the newest bag in data/logs is used. ``delay`` and ``play``
need the video. ``delay`` measures how the CAMERA turned from the shift of the
background between frames, and fits it to the commands that were sent:

    camera angle(t) = scale x (command, delayed, then smoothed by a lag)

It fits movement only, so drift cannot accumulate. The fit needs a run in
which the rig moved, and a detailed background. Read a fit that explains
little of the movement (below about 60%) as "not measured".

Play keys: space pause, . and , one frame forward or back, q quit.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

from pantilt.bag import Bag, command_at
from pantilt.config import CameraConfig, load_config
from pantilt.geometry import CameraModel
from pantilt.overlay import put_text
from pantilt.runlog import LOG_DIR
from pantilt.tools.rig_steptest import (MIN_MATCHES, camera_turn, features, picture_shift,
                                        to_grey)

GRID_S = 0.005
MAX_GAP_S = 0.08                # frames further apart are not compared
MIN_TRAVEL_DEG = 5.0
QUIET_S = 1.0                   # a command unchanged this long should mean no movement
STRAY_DEG = 0.5                 # ... more than this in a frame is movement


def newest(base: Path = LOG_DIR) -> Path:
    bags = sorted((p.parent for p in base.glob("*/messages.jsonl")),
                  key=lambda p: (p / "messages.jsonl").stat().st_mtime)
    if not bags:
        raise FileNotFoundError(f"no bags in {base}")
    return bags[-1]


def spread(values, unit: str = "ms") -> str:
    if len(values) == 0:
        return "none"
    v = np.asarray(values, float)
    return (f"median {np.median(v):.1f}, p95 {np.percentile(v, 95):.1f}, "
            f"max {v.max():.1f} {unit}")


def chain(bag: Bag) -> dict[str, list[float]]:
    """The delay of each stage inside this computer, in ms."""
    cam = {m["frame"]: m["t"] for m in bag.topic("/camera")}
    times = sorted(cam.values())
    tx = bag.topic("/serial/tx")
    new = [m for m in tx if not m["keepalive"]]
    decided = [m for m in bag.topic("/control") if m["sent"]]
    waits, i = [], 0
    for c in decided:
        while i < len(new) and new[i]["t"] < c["t_sent"]:
            i += 1
        # Superseded targets are never written, so accept only a match.
        if i < len(new) and abs(new[i]["pan"] - c["pan"]) < 6e-4 \
                and abs(new[i]["tilt"] - c["tilt"]) < 6e-4:
            waits.append((new[i]["t"] - c["t_sent"]) * 1000)
    return {
        "camera: time between frames": list(np.diff(times) * 1000),
        "detect": [m["ms"] for m in bag.topic("/detection")],
        "frame arrived -> target set": [(c["t_sent"] - cam[c["frame"]]) * 1000 for c in decided
                                        if c["frame"] in cam],
        "target set -> written to serial": waits,
        "written -> OK received": [m["rtt_ms"] for m in bag.topic("/serial/rx") if m.get("ack")],
    }


def camera_motion(bag: Bag, camera: CameraModel):
    """(start times, end times, turns in degrees [right, up]) between video frames."""
    starts, ends, turns = [], [], []
    last = None
    for m, image in bag.images():
        found = features(to_grey(image))
        if last is not None and 0 < m["t"] - last[0] <= MAX_GAP_S:
            dx, dy, n = picture_shift(last[1], found)
            if n >= MIN_MATCHES:
                starts.append(last[0])
                ends.append(m["t"])
                turns.append(camera_turn(dx, dy, camera))
        last = (m["t"], found)
    return np.array(starts), np.array(ends), np.array(turns).reshape(-1, 2)


def smooth(values: np.ndarray, tau: float) -> np.ndarray:
    """First-order lag on the analysis grid, starting settled."""
    if tau <= 0:
        return values
    a = 1 - np.exp(-GRID_S / tau)
    out = np.empty_like(values)
    y = values[0]
    for i, v in enumerate(values):
        y += a * (v - y)
        out[i] = y
    return out


def fit_motion(tx: list[dict], starts, ends, turns, axis: int) -> dict | None:
    """Fit scale, delay and lag for one axis, or None if it barely moved."""
    name = ("pan", "tilt")[axis]
    if not tx or len(starts) < 30:
        return None
    grid = np.arange(starts[0] - 1.5, ends[-1] + GRID_S, GRID_S)
    command = command_at(tx, grid, name)
    moved = turns[:, axis]
    if np.abs(moved).sum() < MIN_TRAVEL_DEG or np.ptp(command) == 0:
        return None
    best = None
    for tau in np.arange(0, 0.405, 0.02):
        lagged = smooth(command, tau)
        for delay in np.arange(0, 0.505, 0.01):
            predicted = (np.interp(ends - delay, grid, lagged)
                         - np.interp(starts - delay, grid, lagged))
            power = float(predicted @ predicted)
            if power <= 0:
                continue
            scale = float(predicted @ moved) / power
            left = float(((moved - scale * predicted) ** 2).sum())
            if best is None or left < best[0]:
                best = (left, scale, delay, tau)
    if best is None:
        return None
    left, scale, delay, tau = best
    return {"deg_per_unit": scale, "delay_s": float(delay), "lag_s": float(tau),
            "explained_pct": 100 * (1 - left / float((moved ** 2).sum()))}


def stray_motion(tx: list[dict], starts, ends, turns) -> list[tuple[float, float, float]]:
    """(t, right, up) where the camera turned though nothing new had been commanded.

    Both axes count as one: any change on either axis is a reason to move.
    """
    changes = [b["t"] for a, b in zip(tx, tx[1:])
               if abs(a["pan"] - b["pan"]) > 0.005 or abs(a["tilt"] - b["tilt"]) > 0.005]
    changes = np.array([tx[0]["t"]] + changes) if tx else np.array([])
    out = []
    for s, e, (right, up) in zip(starts, ends, turns):
        before = changes[changes <= e]
        if len(before) and s - before[-1] >= QUIET_S and max(abs(right), abs(up)) > STRAY_DEG:
            out.append((float(e), float(right), float(up)))
    return out


def camera_model() -> CameraModel:
    c = CameraConfig.from_dict(load_config()["camera"])
    return CameraModel(c.width, c.height, c.hfov_deg, c.vfov_deg)


def info(bag: Bag) -> None:
    length = bag.messages[-1]["t"] - bag.messages[0]["t"] if bag.messages else 0
    print(f"{bag.folder}\n{length:.1f} s, {len(bag.messages)} messages")
    for name, n in sorted(bag.topics.items()):
        print(f"  {name:<15} {n:6d}   {n / length if length else 0:6.1f} per s")
    with_video = sum(m["video"] is not None for m in bag.topic("/camera"))
    print(f"  in the video    {with_video:6d} frames")
    rx = bag.topic("/serial/rx")
    print(f"\nReplies: {sum(bool(m.get('ack')) for m in rx)} OK to "
          f"{len(bag.topic('/serial/tx'))} commands, "
          f"{sum(bool(m.get('timeout')) for m in rx)} timeouts, "
          f"{sum(bool(m.get('late')) for m in rx)} late")
    odd = [m["data"] for m in rx if m["data"] != "OK"]
    if odd:
        print(f"  replies other than exactly OK: {len(odd)}, e.g. {odd[0]!r}")
    for m in bag.topic("/event") + bag.topic("/serial/state"):
        print(f"  {m['t'] - bag.messages[0]['t']:7.2f} s  {m.get('text') or m.get('state')}")


def delay(bag: Bag) -> None:
    print("Inside this computer:")
    for name, values in chain(bag).items():
        print(f"  {name:<32} {spread(values)}")
    tx = bag.topic("/serial/tx")
    if not (bag.folder / "video.avi").exists():
        print("\nNo video in this bag, so the rig's movement cannot be measured.")
        return
    print("\nCommand written -> camera turned (measured from the video, please wait):")
    starts, ends, turns = camera_motion(bag, camera_model())
    frames = sum(m["video"] is not None for m in bag.topic("/camera"))
    print(f"  background followed in {len(starts)} of {max(frames - 1, 0)} frame pairs")
    for axis, name in enumerate(("pan", "tilt")):
        fit = fit_motion(tx, starts, ends, turns, axis)
        if fit is None:
            print(f"  {name:<5} not enough movement to measure")
        else:
            note = "" if fit["explained_pct"] >= 60 else "   <- poor fit, do not use"
            print(f"  {name:<5} delay {fit['delay_s'] * 1000:.0f} ms, then lag "
                  f"{fit['lag_s'] * 1000:.0f} ms, {fit['deg_per_unit']:+.1f} deg per unit, "
                  f"explains {fit['explained_pct']:.0f}% of the movement{note}")
    stray = stray_motion(tx, starts, ends, turns)
    print(f"  moved with no new command for {QUIET_S:g} s: {len(stray)} frames")
    for t, right, up in stray[:8]:
        print(f"    {t - bag.messages[0]['t']:7.2f} s  right {right:+.1f}, up {up:+.1f} deg")


def play(bag: Bag) -> int:
    frames = list(bag.images())
    if not frames:
        print("No video in this bag.")
        return 1
    tx, rx = bag.topic("/serial/tx"), bag.topic("/serial/rx")
    by_frame = {m["frame"]: m for m in bag.topic("/detection")}
    control = {m["frame"]: m for m in bag.topic("/control")}
    start = bag.messages[0]["t"]
    tx_t = np.array([m["t"] for m in tx])
    i, paused = 0, False
    while 0 <= i < len(frames):
        m, image = frames[i]
        view = image.copy()
        det, ctl = by_frame.get(m["frame"], {}), control.get(m["frame"], {})
        if det.get("found"):
            cv2.circle(view, (int(det["x"]), int(det["y"])), int(det.get("r") or 8),
                       (0, 220, 0), 2)
        sent = [c for c in tx if c["t"] <= m["t"]]
        got = [r for r in rx if r["t"] <= m["t"] and r.get("ack")]
        put_text(view, f"{m['t'] - start:7.3f} s  frame {m['frame']}  {ctl.get('mode', '')}"
                       f"{' ARMED' if ctl.get('armed') else ''}", (10, 22))
        if sent:
            age = (m["t"] - sent[-1]["t"]) * 1000
            put_text(view, f"sent pan {sent[-1]['pan']:+.3f} tilt {sent[-1]['tilt']:+.3f}, "
                           f"{age:.0f} ms ago   OK {len(got)}/{len(sent)}", (10, 42))
        # The commands from 3 s before to 1 s after this frame.
        h, w = view.shape[:2]
        strip = np.zeros((90, w, 3), np.uint8)
        x_of = lambda t: int((t - m["t"] + 3) / 4 * w)
        times = m["t"] - 3 + np.arange(w) / w * 4
        for axis, colour in (("pan", (0, 220, 255)), ("tilt", (255, 160, 0))):
            y = (45 - 80 * command_at(tx, times, axis)).clip(0, 89).astype(int)
            cv2.polylines(strip, [np.stack([np.arange(w), y], 1).astype(np.int32)], False,
                          colour, 1)
        for t in tx_t[(tx_t > m["t"] - 3) & (tx_t < m["t"] + 1)]:
            cv2.line(strip, (x_of(t), 84), (x_of(t), 89), (160, 160, 160), 1)
        cv2.line(strip, (x_of(m["t"]), 0), (x_of(m["t"]), 89), (255, 255, 255), 1)
        put_text(strip, "pan", (6, 14), (0, 220, 255), 0.4)
        put_text(strip, "tilt", (40, 14), (255, 160, 0), 0.4)
        cv2.imshow("Bag", np.vstack([view, strip]))
        ahead = frames[i + 1][0]["t"] - m["t"] if i + 1 < len(frames) else 0.033
        key = cv2.waitKey(0 if paused else max(1, int(ahead * 1000))) & 0xFF
        if key in (ord("q"), 27):
            break
        if key == ord(" "):
            paused = not paused
        elif key == ord(","):
            paused, i = True, max(0, i - 1)
        elif key == ord(".") or not paused:
            i += 1
    cv2.destroyAllWindows()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["info", "delay", "play"])
    parser.add_argument("folder", nargs="?", help="bag folder (default: the newest)")
    args = parser.parse_args(argv)
    try:
        bag = Bag(args.folder or newest())
    except FileNotFoundError as exc:
        print(exc)
        return 1
    if args.action == "play":
        return play(bag)
    if args.action == "delay":
        print(bag.folder)
        delay(bag)
    else:
        info(bag)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
