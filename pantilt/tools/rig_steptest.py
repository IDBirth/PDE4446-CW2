"""Measure the rig with its own camera: axis signs, scale, delay and rise time.

    python -m pantilt.tools.rig_steptest            # measure and report
    python -m pantilt.tools.rig_steptest --save     # and save to config/tuned.yaml

Point the rig at a STILL, textured scene (a desk, a bookshelf, posters; not a
blank wall) with nobody moving in view. No ball is needed. Each axis makes a
few small steps, a few degrees either side of home. The shift of the whole
picture is measured by phase correlation, so nothing depends on detection.

For each axis it reports:

* the sign: which way a positive command turns the camera;
* degrees per command unit (uses the camera's field of view, which is itself
  an estimate, but the same one the controller uses);
* the delay from setting the command to the first visible movement, which
  includes the camera's own delay and is rounded to whole frames;
* the rise time, from 10% to 90% of the move.

Nothing is saved unless every step agrees on the sign.
"""

from __future__ import annotations

import argparse
import math
import statistics
import time
from dataclasses import dataclass

import cv2
import numpy as np
import yaml

from pantilt.camera import open_source
from pantilt.config import TUNED_CONFIG, CameraConfig, load_config
from pantilt.control import RigConfig
from pantilt.geometry import CameraModel
from pantilt.serial_link import RigLink, RigLinkError

MIN_RESPONSE = 0.05      # phase-correlation peak below this: no usable match
MIN_MOVE_DEG = 1.0       # smaller than this did not clearly move


def to_grey(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)


def picture_shift(before: np.ndarray, after: np.ndarray) -> tuple[float, float, float]:
    """How far the scene moved in the image: (right px, down px, match quality)."""
    window = cv2.createHanningWindow(before.shape[::-1], cv2.CV_32F)
    (dx, dy), response = cv2.phaseCorrelate(before, after, window)
    return dx, dy, response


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
    response: float
    delay_s: float | None
    rise_s: float | None


def analyse_step(delta_cmd: float, times: list[float], turns: list[float],
                 cross: list[float], response: float) -> StepResult:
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
    return StepResult(delta_cmd, final, float(np.median(cross[-tail:])), response, delay, rise)


@dataclass
class AxisFit:
    sign: int                    # 0 when the steps do not agree
    deg_per_unit: float
    spread_pct: float
    delay_s: float | None
    rise_s: float | None
    problem: str = ""


def fit_axis(steps: list[StepResult]) -> AxisFit:
    good = [s for s in steps if s.response >= MIN_RESPONSE and abs(s.delta_deg) >= MIN_MOVE_DEG]
    if len(good) < max(3, len(steps) // 2):
        return AxisFit(0, 0.0, 0.0, None, None,
                       f"only {len(good)} of {len(steps)} steps gave a clear movement")
    scales = [s.delta_deg / s.delta_cmd for s in good]
    signs = {1 if v > 0 else -1 for v in scales}
    if len(signs) != 1:
        return AxisFit(0, 0.0, 0.0, None, None, "the steps disagree about the direction")
    sizes = [abs(v) for v in scales]
    middle = statistics.median(sizes)
    delays = [s.delay_s for s in good if s.delay_s is not None]
    rises = [s.rise_s for s in good if s.rise_s is not None]
    return AxisFit(signs.pop(), middle, 100 * (max(sizes) - min(sizes)) / middle,
                   statistics.median(delays) if delays else None,
                   statistics.median(rises) if rises else None)


def run_step(source, link, camera: CameraModel, axis: int, start: float, end: float,
             hold_s: float) -> StepResult:
    """Make one step and follow the picture until it has settled."""
    frame = source.read()
    if frame is None:
        raise RuntimeError("no frame from the camera")
    reference = to_grey(frame.image)
    target = [0.0, 0.0]
    target[axis] = end
    t0 = time.monotonic()
    link.set_target(*target)
    grabbed = []                 # measured afterwards, so no frames are dropped
    while time.monotonic() - t0 < hold_s:
        frame = source.read()
        if frame is None:
            raise RuntimeError("the camera stopped")
        grabbed.append((frame.t - t0, frame.image))
    times, turns, cross, responses = [], [], [], []
    for t, image in grabbed:
        dx, dy, response = picture_shift(reference, to_grey(image))
        turn = camera_turn(dx, dy, camera)
        times.append(t)
        turns.append(turn[axis])
        cross.append(turn[1 - axis])
        responses.append(response)
    tail = max(3, len(responses) // 4)
    return analyse_step(end - start, times, turns, cross, float(np.median(responses[-tail:])))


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", help="serial port (default: auto-detect)")
    parser.add_argument("--source", help="camera index or 'auto' (default: from config)")
    parser.add_argument("--pan-step", type=float, default=0.06, help="command units")
    parser.add_argument("--tilt-step", type=float, default=0.08, help="command units")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--hold", type=float, default=1.0, help="seconds per step")
    parser.add_argument("--save", action="store_true", help="save to config/tuned.yaml")
    args = parser.parse_args(argv)
    if not (0 < args.pan_step <= 0.2 and 0 < args.tilt_step <= 0.2):
        parser.error("steps must be between 0 and 0.2")

    cfg = CameraConfig.from_dict(load_config()["camera"])
    source = open_source(args.source if args.source is not None else cfg.source,
                         cfg.width, cfg.height, cfg.fps)
    if not source.live:
        source.close()
        parser.error("the step test needs a live camera, not a video file")
    camera = CameraModel(source.width, source.height, cfg.hfov_deg, cfg.vfov_deg)
    print(f"Camera: {source.name} (index {source.index})")
    link = RigLink(port=args.port)
    fits: dict[str, AxisFit] = {}
    try:
        print("Opening the port. The board restarts and the rig goes to its home position.")
        link.open()
        print(f"Connected on {link.stats.port}. Keep the scene still.")
        link.set_target(0.0, 0.0)
        time.sleep(1.5)
        for axis, name, size in ((0, "pan", args.pan_step), (1, "tilt", args.tilt_step)):
            steps, here = [], 0.0
            for target in [size, 0.0, -size, 0.0] * args.repeats:
                s = run_step(source, link, camera, axis, here, target, args.hold)
                here = target
                steps.append(s)
                print(f"  {name:<4} {s.delta_cmd:+.3f} -> {s.delta_deg:+6.2f} deg "
                      f"(other axis {s.cross_deg:+.2f}), match {s.response:.2f}")
            fits[name] = fit_axis(steps)
        if link.stats.acked == 0:
            print("The board never replied OK: check the port and the cable.")
            return 1
    except (RigLinkError, RuntimeError) as exc:
        print(exc)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 1
    finally:
        link.close()
        source.close()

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
        print("Nothing saved. Aim at a still, detailed scene and try again.")
        return 1
    if args.save:
        save_rig({"pan_sign": fits["pan"].sign, "tilt_sign": fits["tilt"].sign,
                  "pan_deg_per_unit": round(fits["pan"].deg_per_unit, 2),
                  "tilt_deg_per_unit": round(fits["tilt"].deg_per_unit, 2)})
        print(f"Saved to {TUNED_CONFIG}")
    else:
        print("Not saved (run again with --save).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
