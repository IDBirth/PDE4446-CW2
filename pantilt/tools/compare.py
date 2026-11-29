"""Compare tracking with and without the Kalman prediction, from run logs.

    python -m pantilt.tools.compare data/logs/<run> [data/logs/<run> ...]

Frames are split by whether the prediction was steering (the ``predicting``
column of frames.csv), so a run made with ``track --ab 20``, which switches
every 20 s, or with the k key, gives both sides from the same session. Runs
made with and without --no-predict can be given together as well.

Only armed frames count. For each side it reports:

  centring error   raw detection to frame centre, on frames with the object
                   found: median, p95 and RMS (deg)
  found            share of frames on which the object was detected
  ball speed       how fast the object moved in the world (deg/s, from the
                   image error plus the rig model's pose), to check that both
                   sides were asked to do the same
  reversals        changes of direction of the pan command per second: a
                   measure of hunting
  still jitter     command changes per second while the ball moved slower
                   than 3 deg/s

It writes comparison.png next to the first run: the error over time, shaded
where the prediction was on, and the medians side by side.
"""

from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path

import cv2
import numpy as np

ON, OFF = "with prediction", "without"
COLOURS = {ON: (60, 160, 60), OFF: (40, 110, 230)}
STILL_DEG_S = 3.0


def read(folder: Path) -> list[dict]:
    with open(folder / "frames.csv", newline="") as fh:
        return list(csv.DictReader(fh))


def number(value: str) -> float:
    return float(value) if value not in ("", None) else math.nan


def side_rows(rows: list[dict]) -> dict[str, list[dict]]:
    out = {ON: [], OFF: []}
    for r in rows:
        if r["armed"] == "1":
            out[ON if r.get("predicting") == "1" else OFF].append(r)
    return out


def speeds(rows: list[dict]) -> np.ndarray:
    """World speed of the object between consecutive found frames (deg/s)."""
    out = []
    for a, b in zip(rows, rows[1:]):
        dt = number(b["t_s"]) - number(a["t_s"])
        if not (0 < dt < 0.1) or "" in (a["x"], b["x"], a["pose_x_deg"], b["pose_x_deg"]):
            continue
        world = [[number(r["err_x_deg"]) + number(r["pose_x_deg"]),
                  number(r["err_y_deg"]) + number(r["pose_y_deg"])] for r in (a, b)]
        out.append(math.dist(*world) / dt)
    return np.array(out)


def summarise(rows: list[dict]) -> dict | None:
    if len(rows) < 30:
        return None
    t = np.array([number(r["t_s"]) for r in rows])
    gaps = np.diff(t)
    seconds = float(gaps[(gaps > 0) & (gaps < 0.2)].sum())
    found = [r for r in rows if r["x"] != ""]
    err = np.array([math.hypot(number(r["err_x_deg"]), number(r["err_y_deg"])) for r in found])
    pan = np.array([number(r["cmd_pan"]) for r in rows])
    steps = np.diff(pan)
    moved = steps[np.abs(steps) > 1e-4]
    reversals = int((np.diff(np.sign(moved)) != 0).sum())
    speed = speeds(rows)
    still_rows = [r for r, s in zip(rows[1:], np.concatenate([speed, np.full(len(rows), np.nan)]))
                  if s < STILL_DEG_S] if len(speed) else []
    still_changes = sum(abs(number(b["cmd_pan"]) - number(a["cmd_pan"])) > 1e-4
                        for a, b in zip(still_rows, still_rows[1:]))
    out = {"seconds": seconds, "frames": len(rows),
           "found_pct": 100 * len(found) / len(rows),
           "reversals_per_s": reversals / seconds if seconds else math.nan,
           "still_changes_per_s": (still_changes / (len(still_rows) / 30)
                                   if len(still_rows) > 30 else math.nan)}
    if len(err):
        out.update(median=float(np.median(err)), p95=float(np.percentile(err, 95)),
                   rms=float(np.sqrt(np.mean(err ** 2))))
    if len(speed):
        out.update(speed_median=float(np.median(speed)), speed_p90=float(np.percentile(speed, 90)))
    return out


def chart(runs: list[tuple[Path, list[dict]]], results: dict, path: Path) -> None:
    w, h = 1200, 560
    img = np.full((h, w, 3), 255, np.uint8)
    put = lambda text, org, scale=0.5, colour=(40, 40, 40): cv2.putText(
        img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, colour, 1, cv2.LINE_AA)
    # Top: error over time, all runs one after another.
    x0, y0, pw, ph, top = 60, 30, w - 90, 300, 20.0
    series, offset = [], 0.0
    for _, rows in runs:
        armed = [r for r in rows if r["armed"] == "1"]
        if not armed:
            continue
        start = number(armed[0]["t_s"])
        for r in armed:
            e = (math.hypot(number(r["err_x_deg"]), number(r["err_y_deg"]))
                 if r["x"] != "" else math.nan)
            series.append((offset + number(r["t_s"]) - start, e, r.get("predicting") == "1"))
        offset = series[-1][0] + 2.0
    if not series:
        return
    span = series[-1][0] or 1.0
    px = lambda t: int(x0 + t / span * pw)
    py = lambda e: int(y0 + ph - min(e, top) / top * ph)
    for (t, _, on), (t2, _, _) in zip(series, series[1:]):
        if on:
            cv2.rectangle(img, (px(t), y0), (px(t2) + 1, y0 + ph), (225, 245, 225), -1)
    for deg in range(0, int(top) + 1, 5):
        cv2.line(img, (x0, py(deg)), (x0 + pw, py(deg)), (225, 225, 225), 1)
        put(f"{deg}", (x0 - 30, py(deg) + 5), 0.45)
    for (t, e, on), (t2, e2, _) in zip(series, series[1:]):
        if not (math.isnan(e) or math.isnan(e2)) and t2 - t < 0.2:
            cv2.line(img, (px(t), py(e)), (px(t2), py(e2)), COLOURS[ON if on else OFF], 1,
                     cv2.LINE_AA)
    cv2.rectangle(img, (x0, y0), (x0 + pw, y0 + ph), (120, 120, 120), 1)
    put("centring error (deg) over time; green background: prediction on", (x0, y0 - 10))
    put(f"{span:.0f} s", (x0 + pw - 40, y0 + ph + 18), 0.45)
    # Bottom: bars.
    names = [("median", "median error"), ("p95", "p95 error"), ("rms", "RMS error"),
             ("reversals_per_s", "reversals per s"), ("speed_median", "ball speed (deg/s)")]
    bx, by, bh = 60, 390, 130
    # Errors share one scale; the other groups each have their own.
    errors = [results[s].get(k, 0) for s in results if results[s]
              for k in ("median", "p95", "rms")]
    for i, (key, label) in enumerate(names):
        cx = bx + i * 220
        for j, side in enumerate((OFF, ON)):
            r = results.get(side)
            if not r or key not in r:
                continue
            group = errors if key in ("median", "p95", "rms") else [
                results[s].get(key, 0) for s in results if results[s]]
            peak = max(group + [1e-9])
            top_y = int(by + bh - r[key] / peak * bh)
            cv2.rectangle(img, (cx + j * 70, top_y), (cx + j * 70 + 60, by + bh),
                          COLOURS[side], -1)
            put(f"{r[key]:.1f}", (cx + j * 70 + 8, top_y - 6), 0.45)
        put(label, (cx, by + bh + 22))
    for j, side in enumerate((OFF, ON)):
        cv2.rectangle(img, (w - 250, 375 + j * 22), (w - 236, 389 + j * 22), COLOURS[side], -1)
        put(side, (w - 228, 388 + j * 22))
    cv2.imwrite(str(path), img)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+", help="run folders under data/logs")
    args = parser.parse_args(argv)
    runs = []
    for folder in map(Path, args.runs):
        if not (folder / "frames.csv").exists():
            print(f"{folder}: no frames.csv")
            return 1
        runs.append((folder, read(folder)))
    sides = {ON: [], OFF: []}
    for _, rows in runs:
        for side, part in side_rows(rows).items():
            sides[side].extend(part)
    results = {side: summarise(rows) for side, rows in sides.items()}
    print(f"{'':22}{OFF:>18}{ON:>18}")
    lines = [("armed time (s)", "seconds", "{:.0f}"), ("object found (%)", "found_pct", "{:.1f}"),
             ("error median (deg)", "median", "{:.2f}"), ("error p95 (deg)", "p95", "{:.1f}"),
             ("error RMS (deg)", "rms", "{:.2f}"), ("ball speed median", "speed_median", "{:.1f}"),
             ("ball speed p90", "speed_p90", "{:.1f}"),
             ("reversals per s", "reversals_per_s", "{:.2f}"),
             ("still: changes per s", "still_changes_per_s", "{:.2f}")]
    for label, key, fmt in lines:
        cells = []
        for side in (OFF, ON):
            r = results[side]
            value = r.get(key) if r else None
            cells.append("-" if value is None or (isinstance(value, float) and math.isnan(value))
                         else fmt.format(value))
        print(f"{label:<22}{cells[0]:>18}{cells[1]:>18}")
    if not all(results.values()):
        print("\nOne side has under 30 armed frames: use track --ab 20, or press k.")
    else:
        a, b = results[OFF].get("speed_median"), results[ON].get("speed_median")
        if a and b and max(a, b) > 1.5 * min(a, b):
            print("\nThe ball moved at different speeds on the two sides: compare with care.")
    path = runs[0][0] / "comparison.png"
    chart(runs, results, path)
    print(f"\nChart: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
