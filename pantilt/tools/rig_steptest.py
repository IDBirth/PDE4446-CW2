"""Measure the rig with its own camera: axis signs, scale, delay and rise time.

    python -m pantilt.tools.rig_steptest            # measure and report
    python -m pantilt.tools.rig_steptest --save     # and save to config/tuned.yaml
    python -m pantilt.tools.rig_steptest --by-eye --save    # signs only: you watch

The board never reports its position: OK only means the command was received.
So the camera is the feedback. Point the rig at a detailed scene (a desk, a
bookshelf, posters; not a blank wall). No ball is needed. Each axis makes a
few small steps, a few degrees either side of home, and the picture before
and after is compared.

The shift is the one most matched ORB features agree on. The first version
used phase correlation of the whole picture, which failed on the rig because
the scene was changing: match quality 0.2 at best, and 0.02 on tilt. Features
on a moving person disagree with the background and are outvoted.

The run is recorded as a bag (pantilt/bag.py) unless --no-bag is given.

--by-eye makes one larger move on each axis and asks which way the lens
turned. It measures no scale or delay.

For each axis it reports:

* the sign: which way a positive command turns the camera;
* degrees per command unit, saved only if the steps agree (uses the camera's field of view, which is itself
  an estimate, but the same one the controller uses);
* the delay from setting the command to the first visible movement, which
  includes the camera's own delay and is rounded to whole frames;
* the rise time, from 10% to 90% of the move.

Nothing is saved unless nearly every step agrees on the sign.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from dataclasses import dataclass

import cv2
import numpy as np
import yaml

from pantilt.bag import BagWriter
from pantilt.camera import open_source
from pantilt.config import TUNED_CONFIG, CameraConfig, load_config
from pantilt.control import RigConfig
from pantilt.geometry import CameraModel
from pantilt.runlog import LOG_DIR
from pantilt.serial_link import RigLink, RigLinkError

MIN_MATCHES = 20         # features that must agree on the shift
AGREE_PX = 3.0           # two features agree when their shifts differ by less
MIN_MOVE_DEG = 1.0       # smaller than this did not clearly move
MIN_AGREEMENT = 0.8      # share of the clear steps that must have the same sign
MAX_SPREAD_PCT = 30.0    # above this the scale is reported but not saved
BY_EYE_MOVE = 0.15       # command units


def to_grey(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def features(grey: np.ndarray):
    """ORB key points (as an array of x, y) and their descriptors."""
    points, descriptors = cv2.ORB_create(1500, fastThreshold=7).detectAndCompute(grey, None)
    return np.array([p.pt for p in points]).reshape(-1, 2), descriptors


def picture_shift(before, after) -> tuple[float, float, int]:
    """How far the scene moved, from two ``features()``: (right px, down px, matches).

    ``matches`` is the number of features that agree on the shift.
    """
    (points_a, desc_a), (points_b, desc_b) = before, after
    if desc_a is None or desc_b is None:
        return 0.0, 0.0, 0
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(desc_a, desc_b)
    if not pairs:
        return 0.0, 0.0, 0
    shifts = (points_b[[m.trainIdx for m in pairs]] - points_a[[m.queryIdx for m in pairs]])
    apart = np.hypot(*(shifts[:, None, :] - shifts[None, :, :]).transpose(2, 0, 1))
    agree = apart < AGREE_PX
    best = agree[int(np.argmax(agree.sum(axis=1)))]
    dx, dy = shifts[best].mean(axis=0)
    return float(dx), float(dy), int(best.sum())


def camera_turn(dx: float, dy: float, camera: CameraModel) -> tuple[float, float]:
    """The camera's turn in degrees (right, up) from the scene's shift in pixels.

    The scene moves left when the camera turns right, and down when it turns up.
    """
    return (math.degrees(math.atan2(-dx, camera.fx)),
            math.degrees(math.atan2(dy, camera.fy)))


@dataclass
class StepResult:
    delta_cmd: float             # change in the command (units)
    delta_deg: float             # change in the camera's angle on that axis
    cross_deg: float             # movement on the other axis
    matches: int
    delay_s: float | None
    rise_s: float | None


def analyse_step(delta_cmd: float, times: list[float], turns: list[float],
                 cross: list[float], matches: int) -> StepResult:
    """``turns[i]`` is the camera's angle ``times[i]`` seconds after the command."""
    tail = max(3, len(turns) // 4)
    final = float(np.median(turns[-tail:]))
    delay = rise = None
    if abs(final) >= MIN_MOVE_DEG:
        share = [v / final for v in turns]

        def first(level: float) -> float | None:
            return next((t for t, s in zip(times, share) if s >= level), None)

        delay = first(0.1)
        ninety = first(0.9)
        if delay is not None and ninety is not None:
            rise = ninety - delay
    return StepResult(delta_cmd, final, float(np.median(cross[-tail:])), matches, delay, rise)


@dataclass
class AxisFit:
    sign: int                    # 0 when the steps do not agree
    deg_per_unit: float
    spread_pct: float
    delay_s: float | None
    rise_s: float | None
    problem: str = ""


def fit_axis(steps: list[StepResult]) -> AxisFit:
    good = [s for s in steps if s.matches >= MIN_MATCHES and abs(s.delta_deg) >= MIN_MOVE_DEG]
    if len(good) < max(3, len(steps) // 2):
        return AxisFit(0, 0.0, 0.0, None, None,
                       f"only {len(good)} of {len(steps)} steps gave a clear movement")
    scales = [s.delta_deg / s.delta_cmd for s in good]
    sign = 1 if statistics.median(scales) > 0 else -1
    same = [s for s, v in zip(good, scales) if v * sign > 0]
    if len(same) < MIN_AGREEMENT * len(good):
        return AxisFit(0, 0.0, 0.0, None, None, "the steps disagree about the direction")
    good, scales = same, [v for v in scales if v * sign > 0]
    sizes = [abs(v) for v in scales]
    middle = statistics.median(sizes)
    delays = [s.delay_s for s in good if s.delay_s is not None]
    rises = [s.rise_s for s in good if s.rise_s is not None]
    return AxisFit(sign, middle, 100 * (max(sizes) - min(sizes)) / middle,
                   statistics.median(delays) if delays else None,
                   statistics.median(rises) if rises else None)


def record_step(source, link, axis: int, end: float, hold_s: float, bag=None):
    """Make one step. Returns the picture before it and [(seconds after it, picture)]."""
    frame = source.read()
    if frame is None:
        raise RuntimeError("no frame from the camera")
    if bag:
        bag.image(frame)
    reference = to_grey(frame.image)
    target = [0.0, 0.0]
    target[axis] = end
    t0 = time.monotonic()
    link.set_target(*target)
    grabbed = []                 # measured at the end, so no frames are missed
    while time.monotonic() - t0 < hold_s:
        frame = source.read()
        if frame is None:
            raise RuntimeError("the camera stopped")
        if bag:
            bag.image(frame)
        grabbed.append((frame.t - t0, to_grey(frame.image)))
    return reference, grabbed


def measure_step(reference, grabbed, camera: CameraModel, axis: int,
                 delta_cmd: float) -> StepResult:
    """Follow the picture through one recorded step."""
    reference = features(reference)
    times, turns, cross, counts = [], [], [], []
    for t, image in grabbed:
        dx, dy, count = picture_shift(reference, features(image))
        turn = camera_turn(dx, dy, camera)
        if count < MIN_MATCHES:
            continue                 # blurred or unclear: not evidence of anything
        times.append(t)
        turns.append(turn[axis])
        cross.append(turn[1 - axis])
        counts.append(count)
    if len(times) < 5:
        return StepResult(delta_cmd, 0.0, 0.0, 0, None, None)
    tail = max(3, len(counts) // 4)
    return analyse_step(delta_cmd, times, turns, cross, int(np.median(counts[-tail:])))


def ask_by_eye(link, ask=input, sleep=time.sleep) -> dict | None:
    """Move each axis and ask which way the lens turned. None if it was not clear."""
    signs = {}
    print("Answer from the CAMERA's point of view: stand behind it, looking where it looks.")
    for axis, name, positive, negative in ((0, "pan", "r", "l"), (1, "tilt", "u", "d")):
        ask(f"Watch the camera. Press Enter to move {name}... ")
        for i in range(1, 11):           # a slow, visible move rather than a jump
            target = [0.0, 0.0]
            target[axis] = BY_EYE_MOVE * i / 10
            link.set_target(*target)
            sleep(0.1)
        question = ("Did the lens turn right or left? [r/l] " if axis == 0
                    else "Did the lens turn up or down? [u/d] ")
        answer = ask(question).strip().lower()[:1]
        for i in range(9, -1, -1):
            target = [0.0, 0.0]
            target[axis] = BY_EYE_MOVE * i / 10
            link.set_target(*target)
            sleep(0.05)
        if answer not in (positive, negative):
            return None
        signs[f"{name}_sign"] = 1 if answer == positive else -1
    return signs


def save_rig(values: dict, path=TUNED_CONFIG) -> None:
    """Merge ``values`` into the ``rig`` section of tuned.yaml, keeping the rest."""
    tuned = {}
    if path.exists():
        tuned = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    tuned.setdefault("rig", {}).update(values)
    RigConfig.from_dict(tuned["rig"])            # refuse to write a bad section
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(tuned, sort_keys=False, default_flow_style=None)
    path.write_text("# Written by the tuning tools. Overrides config/default.yaml.\n" + text,
                    encoding="utf-8")


def by_eye(args) -> int:
    link = RigLink(port=args.port)
    try:
        print("Opening the port. The board restarts and the rig goes to its home position.")
        link.open()
        link.set_target(0.0, 0.0)
        time.sleep(1.0)
        signs = ask_by_eye(link)
        if link.stats.acked == 0:
            print("The board never replied OK: check the port and the cable.")
            return 1
    except RigLinkError as exc:
        print(exc)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
        return 1
    finally:
        link.close()
    if signs is None:
        print("Not clear, so nothing was saved.")
        return 1
    print(signs)
    if args.save:
        save_rig(signs)
        print(f"Saved to {TUNED_CONFIG}")
    else:
        print("Not saved (run again with --save).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", help="serial port (default: auto-detect)")
    parser.add_argument("--source", help="camera index or 'auto' (default: from config)")
    parser.add_argument("--pan-step", type=float, default=0.08, help="command units")
    parser.add_argument("--tilt-step", type=float, default=0.10, help="command units")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--hold", type=float, default=1.0, help="seconds per step")
    parser.add_argument("--save", action="store_true", help="save to config/tuned.yaml")
    parser.add_argument("--keepalive", type=float, default=0.25,
                        help="seconds between resends of an unchanged target")
    parser.add_argument("--dither", type=float, default=0.0,
                        help="nudge resends by this much so the servos stay powered (try 0.002)")
    parser.add_argument("--no-bag", action="store_true", help="do not record the run")
    parser.add_argument("--by-eye", action="store_true",
                        help="you say which way each axis moved; no measurements")
    args = parser.parse_args(argv)
    if not (0 < args.pan_step <= 0.2 and 0 < args.tilt_step <= 0.2):
        parser.error("steps must be between 0 and 0.2")

    if args.by_eye:
        return by_eye(args)

    cfg = CameraConfig.from_dict(load_config()["camera"])
    source = open_source(args.source if args.source is not None else cfg.source,
                         cfg.width, cfg.height, cfg.fps)
    if not source.live:
        source.close()
        parser.error("the step test needs a live camera, not a video file")
    camera = CameraModel(source.width, source.height, cfg.hfov_deg, cfg.vfov_deg)
    print(f"Camera: {source.name} (index {source.index})")
    bag = None
    if not args.no_bag:
        bag = BagWriter(LOG_DIR / f"{time.strftime('%Y-%m-%d_%H%M%S')}_steptest")
        (bag.folder / "meta.json").write_text(json.dumps(vars(args), indent=2))
    link = RigLink(port=args.port, keepalive_s=args.keepalive, hold_dither=args.dither,
                   tap=bag.write if bag else None)
    fits: dict[str, AxisFit] = {}
    try:
        print("Opening the port. The board restarts and the rig goes to its home position.")
        link.open()
        print(f"Connected on {link.stats.port}. Keep the scene still.")
        link.set_target(0.0, 0.0)
        time.sleep(1.5)
        recorded = []
        for axis, name, size in ((0, "pan", args.pan_step), (1, "tilt", args.tilt_step)):
            here = 0.0
            for target in [size, 0.0, -size, 0.0] * args.repeats:
                if bag:
                    bag.write("/event", time.monotonic(), text=f"{name} {here:+g} -> {target:+g}")
                recorded.append((axis, name, target - here,
                                 record_step(source, link, axis, target, args.hold, bag)))
                here = target
        if link.stats.acked == 0:
            print("The board never replied OK: check the port and the cable.")
            return 1
        print("Measuring the pictures...")
        for axis, name in ((0, "pan"), (1, "tilt")):
            steps = []
            for a, _, delta, pictures in recorded:
                if a != axis:
                    continue
                s = measure_step(*pictures, camera, axis, delta)
                steps.append(s)
                print(f"  {name:<4} {s.delta_cmd:+.3f} -> {s.delta_deg:+6.2f} deg "
                      f"(other axis {s.cross_deg:+.2f}), {s.matches} features agree")
            fits[name] = fit_axis(steps)
    except (RigLinkError, RuntimeError) as exc:
        print(exc)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 1
    finally:
        link.close()
        source.close()
        if bag:
            bag.close()
            print(f"Recorded: {bag.folder}")

    print()
    ways = {"pan": ("RIGHT", "LEFT"), "tilt": ("UP", "DOWN")}
    for name, fit in fits.items():
        if fit.problem:
            print(f"{name}: NOT MEASURED, {fit.problem}")
            continue
        ms = lambda v: "?" if v is None else f"{v * 1000:.0f} ms"
        print(f"{name}: + turns the camera {ways[name][0 if fit.sign > 0 else 1]}, "
              f"{fit.deg_per_unit:.1f} deg per unit (spread {fit.spread_pct:.0f}%), "
              f"delay {ms(fit.delay_s)}, rise {ms(fit.rise_s)}")
    if any(f.problem for f in fits.values()):
        print("Nothing saved. Aim at a still, detailed scene and try again, "
              "or use --by-eye.")
        return 1
    if args.save:
        values = {}
        for name, fit in fits.items():
            values[f"{name}_sign"] = fit.sign
            if fit.spread_pct <= MAX_SPREAD_PCT:
                values[f"{name}_deg_per_unit"] = round(fit.deg_per_unit, 2)
            else:
                print(f"{name}: the scale varies too much, so only its sign is saved.")
        save_rig(values)
        print(f"Saved to {TUNED_CONFIG}")
    else:
        print("Not saved (run again with --save).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
