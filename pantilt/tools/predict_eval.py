"""Show what the Kalman prediction is worth, on recorded runs. Nothing moves.

    python -m pantilt.tools.predict_eval data/logs/<run> data/logs/<run> ...

Two checks per set of runs (see pantilt/bag.py for what a run holds):

1. Open loop, no simulation. At every frame, predict the image error a
   quarter of a second later from what was known then, and compare it with
   the error that was really recorded.
2. Closed loop, simulated. The object's real path (recorded image error plus
   the camera's real turning, measured from the background) is followed by
   the real controller, with a model of the rig. Each case is repeated with
   the rig made slower, faster, stronger and weaker than the controller
   believes, and with detections missing.

The path is only known while the object was detected, and the simulated rig
has the same form as the model, so check 2 ranks the options; the size of the
error on the rig has to be measured on the rig.
"""

from __future__ import annotations

import argparse
import math
from dataclasses import replace

import numpy as np

from pantilt.bag import Bag
from pantilt.config import load_config
from pantilt.control import ControlConfig, Controller, RigConfig
from pantilt.prediction import AxisFilter, AxisModel, PredictionConfig, Predictor
from pantilt.tools.bag import camera_model, camera_motion

AHEAD_S = 0.25
MAX_GAP_S = 0.12
MIN_FRAMES = 45
SETTLE_FRAMES = 15
VIEW_DEG = (21.5, 16.0)         # a little inside the half-widths of the view
SEND_S = 0.004                  # frame to command, measured
FPS = 30


def segments(bag: Bag, obj: str) -> list[np.ndarray]:
    """Armed stretches where ``obj`` was seen: rows of t, err x, err y, size, cam x, cam y."""
    starts, ends, turns = camera_motion(bag, camera_model())
    if len(starts) == 0:
        return []
    times = np.concatenate([[starts[0]], ends])
    angle = np.vstack([[0.0, 0.0], np.cumsum(turns, axis=0)])
    frames = {m["frame"]: m["t"] for m in bag.topic("/camera")}
    seen = {m["frame"]: m for m in bag.topic("/detection")}
    out, rows = [], []
    for m in bag.topic("/control"):
        d, t = seen[m["frame"]], frames[m["frame"]]
        ok = m["armed"] and d["found"] and d["object"] == obj and m["err_deg"]
        if not ok or (rows and t - rows[-1][0] > MAX_GAP_S):
            if len(rows) >= MIN_FRAMES:
                out.append(np.array(rows))
            rows = []
        if ok:
            cam = [np.interp(t, times, angle[:, k]) for k in (0, 1)]
            rows.append((t, *m["err_deg"], 2 * (d.get("r") or 0) / 480, *cam))
    if len(rows) >= MIN_FRAMES:
        out.append(np.array(rows))
    return out


def make_predictor(cfg: PredictionConfig, rig: RigConfig, make_filter=AxisFilter) -> Predictor:
    return Predictor(cfg, (rig.pan_delay_s, rig.tilt_delay_s), (rig.pan_lag_s, rig.tilt_lag_s),
                     make_filter)


def open_loop(runs, cfg: PredictionConfig, rig: RigConfig,
              make_filter=AxisFilter) -> dict[str, np.ndarray]:
    """Distance (deg) between the predicted and the recorded error AHEAD_S later."""
    still, predicted = [], []
    signs = (rig.pan_sign * rig.pan_deg_per_unit, rig.tilt_sign * rig.tilt_deg_per_unit)
    for bag, segs in runs:
        tx = bag.topic("/serial/tx")
        for seg in segs:
            t = seg[:, 0]
            p = make_predictor(cfg, rig, make_filter)
            ahead = [AxisModel(a.delay_s, a.lag_s) for a in p.axes]
            sent, guess = 0, []
            for row in seg:
                while sent < len(tx) and tx[sent]["t"] <= row[0]:
                    command = tx[sent]["pan"] * signs[0], tx[sent]["tilt"] * signs[1]
                    p.sent(tx[sent]["t"], *command)
                    for axis, c in zip(ahead, command):
                        axis.sent(tx[sent]["t"], c)
                    sent += 1
                p.update(row[0], (row[1], row[2]))
                # Where the camera will point then, with the commands sent so far.
                guess.append([f.angle + f.lead(AHEAD_S) * cfg.lead_share
                              - a.at(row[0] + AHEAD_S) for f, a in zip(p.filters, ahead)])
            guess = np.array(guess)
            j = np.searchsorted(t, t + AHEAD_S - 0.5 / FPS)
            ok = np.flatnonzero(j < len(t))
            ok = ok[(ok >= SETTLE_FRAMES) & (np.abs(t[j[ok]] - t[ok] - AHEAD_S) < 0.03)]
            then = seg[j[ok], 1:3]
            still.append(np.hypot(*(seg[ok, 1:3] - then).T))
            predicted.append(np.hypot(*(guess[ok] - then).T))
    return {"assume nothing changes": np.concatenate(still),
            "Kalman prediction": np.concatenate(predicted)}


def closed_loop(segs, rig: RigConfig, cfg: PredictionConfig | None, kp: float, size_gain: bool,
                slower: float = 0.0, moves: float = 1.0, drop: float = 0.0,
                make_filter=AxisFilter, blind=None, trace=None) -> dict:
    """Follow every recorded path; ``slower``, ``moves`` and ``drop`` spoil the rig.

    ``blind(t, segment)`` may hide the object at chosen times (True = hidden).
    ``trace``, a list, receives (segment number, t, pan error, tilt error).
    """
    rng = np.random.default_rng(0)
    errors, lost, reversals, seconds = [], 0, 0, 0.0
    for number, seg in enumerate(segs):
        path = seg[:, 1:3] + seg[:, 4:6]
        path = path - path[0]
        control = Controller(ControlConfig(kp_per_s=kp, alpha_max=0.04 * kp, size_gain=size_gain),
                             replace(rig, pan_sign=1, tilt_sign=1, pan_limit=1, tilt_limit=1,
                                     pan_deg_per_unit=1000, tilt_deg_per_unit=1000))
        axes = [AxisModel(max(rig.pan_delay_s + slower, 0), rig.pan_lag_s),
                AxisModel(max(rig.tilt_delay_s + slower, 0), rig.tilt_lag_s)]
        predictor = make_predictor(cfg, rig, make_filter) if cfg else None
        before, missing, steps = 0.0, 0, []
        for i, row in enumerate(seg):
            t = row[0]
            dt = t - seg[i - 1, 0] if i else 1 / FPS
            err = path[i] - [a.at(t) for a in axes]
            seen = all(abs(e) < v for e, v in zip(err, VIEW_DEG))
            if trace is not None:
                trace.append((number, t - seg[0, 0], *err))
            if i >= SETTLE_FRAMES:
                errors.append(math.hypot(*err))
                lost += not seen
            if blind is not None and blind(t - seg[0, 0], seg):
                seen = False
            elif missing:
                missing -= 1
                seen = False
            elif drop and rng.random() < drop:
                missing = int(rng.integers(0, 4))
                seen = False
            if predictor:
                aim = predictor.update(t, tuple(err) if seen else None)
                if aim:
                    control.step(aim.target[0] - control.pan.command_deg,
                                 aim.target[1] - control.tilt.command_deg, dt, row[3])
                else:
                    control.rest()
            elif seen:
                control.step(*err, dt, row[3])
            else:
                control.rest()
            command = control.pan.command_deg, control.tilt.command_deg
            steps.append(command[0] - before)
            before = command[0]
            for a, c in zip(axes, command):
                a.sent(t + SEND_S, c * moves)
            if predictor:
                predictor.sent(t + SEND_S, *command)
        moved = np.array([s for s in steps if abs(s) > 0.03])
        reversals += int((np.diff(np.sign(moved)) != 0).sum())
        seconds += seg[-1, 0] - seg[0, 0]
    e = np.array(errors)
    return {"rms": float(np.sqrt((e ** 2).mean())), "median": float(np.median(e)),
            "p95": float(np.percentile(e, 95)), "lost_pct": 100 * lost / len(e),
            "reversals": reversals / seconds}


CASES = {"as modelled": {}, "rig 60 ms slower": {"slower": 0.06},
         "rig 60 ms faster": {"slower": -0.06}, "moves 20% more": {"moves": 1.2},
         "moves 20% less": {"moves": 0.8},
         "slower and 20% more": {"slower": 0.06, "moves": 1.2},
         "10% missed, in bursts": {"drop": 0.1}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+", help="bag folders with video")
    parser.add_argument("--object", default="ping_pong_ball")
    args = parser.parse_args(argv)
    config = load_config()
    rig = RigConfig.from_dict(config["rig"])
    cfg = PredictionConfig.from_dict(config["prediction"])
    if not rig.signs_known:
        print("The axis signs are not known: run rig_steptest first.")
        return 1
    runs = []
    for folder in args.runs:
        try:
            bag = Bag(folder)
        except FileNotFoundError as exc:
            print(exc)
            return 1
        print(f"Measuring the camera's motion in {folder} ...")
        segs = segments(bag, args.object)
        if segs:
            runs.append((bag, segs))
    if not runs:
        print("No armed stretch with the object in view.")
        return 1
    segs = [s for _, part in runs for s in part]
    print(f"\n{len(segs)} stretches, {sum(s[-1, 0] - s[0, 0] for s in segs):.0f} s\n")
    print(f"Open loop: error {AHEAD_S:g} s later against the recording (deg, both axes)")
    for name, e in open_loop(runs, cfg, rig).items():
        print(f"  {name:<24} RMS {np.sqrt((e ** 2).mean()):.2f}  median {np.median(e):.2f}  "
              f"p95 {np.percentile(e, 95):.1f}")
    print("\nClosed loop: simulated rig following the recorded paths")
    for case, spoil in CASES.items():
        print(f"  {case}")
        for name, c, kp, size in (("P, kp 2, size gain", None, 2.0, True),
                                  ("P, kp 5", None, 5.0, False),
                                  ("Kalman", cfg, cfg.kp_per_s, False),
                                  ("Kalman, size gain", cfg, cfg.kp_per_s, True)):
            r = closed_loop(segs, rig, c, kp, size, **spoil)
            print(f"    {name:<19} RMS {r['rms']:5.2f}  median {r['median']:.2f}  "
                  f"p95 {r['p95']:4.1f}  out of view {r['lost_pct']:4.1f}%  "
                  f"reversals {r['reversals']:.2f}/s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
