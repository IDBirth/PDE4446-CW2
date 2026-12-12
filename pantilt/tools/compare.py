"""Compare tracking with and without prediction, and between estimators, from run logs.

    python -m pantilt.tools.compare                          # the newest run
    python -m pantilt.tools.compare data/logs/<run> [data/logs/<run> ...]

Frames are split by the condition that was steering: "without" (plain P
control) or the estimator's name (the ``predicting`` and ``estimator``
columns of frames.csv; older runs without the second count as cv). So a run
made with ``track --ab 20``, or ``track --ab 15 --estimators all``, or with
the k and e keys, gives every condition from the same session. Several runs
can be given together as well.

Only armed frames count, and the first SETTLE_S after each switch is left out
on every side: a new estimator starts from zero velocity. For each side:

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
where a prediction was on, and the figures side by side.
"""

from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path

import cv2
import numpy as np

from pantilt.runlog import LOG_DIR

OFF = "without"
ORDER = (OFF, "cv", "singer", "ca", "alpha_beta", "holt", "line", "imm")
PALETTE = [(40, 110, 230), (60, 160, 60), (180, 90, 40), (40, 40, 200), (150, 60, 160),
           (20, 160, 200), (120, 120, 0), (90, 90, 90)]          # BGR
STILL_DEG_S = 3.0
SETTLE_S = 0.5


def read(folder: Path) -> list[dict]:
    with open(folder / "frames.csv", newline="") as fh:
        return list(csv.DictReader(fh))


def number(value: str) -> float:
    return float(value) if value not in ("", None) else math.nan


def side_of(row: dict) -> str:
    if row.get("predicting") != "1":
        return OFF
    return row.get("estimator") or "cv"


def side_rows(rows: list[dict]) -> dict[str, list[dict]]:
    """Armed rows by condition, without the first SETTLE_S after each switch."""
    out: dict[str, list[dict]] = {}
    side, since = None, -math.inf
    for r in rows:
        if r["armed"] != "1":
            side = None
            continue
        t, now = number(r["t_s"]), side_of(r)
        if now != side:
            side, since = now, t
        if t - since >= SETTLE_S:
            out.setdefault(now, []).append(r)
    return out


def ordered(sides) -> list[str]:
    known = [s for s in ORDER if s in sides]
    return known + sorted(s for s in sides if s not in ORDER)


def colour(side: str) -> tuple[int, int, int]:
    return PALETTE[ORDER.index(side) % len(PALETTE)] if side in ORDER else (0, 0, 0)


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
    sides = [s for s in ordered(results) if results[s]]
    bar = 60 if len(sides) <= 2 else max(18, 300 // len(sides))
    group_w = max(220, len(sides) * (bar + 6) + 40)
    w, h = max(1200, 60 + 5 * group_w), 560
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
            series.append((offset + number(r["t_s"]) - start, e, side_of(r)))
        offset = series[-1][0] + 2.0
    if not series:
        return
    span = series[-1][0] or 1.0
    px = lambda t: int(x0 + t / span * pw)
    py = lambda e: int(y0 + ph - min(e, top) / top * ph)
    for (t, _, side), (t2, _, _) in zip(series, series[1:]):
        if side != OFF:
            cv2.rectangle(img, (px(t), y0), (px(t2) + 1, y0 + ph), (225, 245, 225), -1)
    for deg in range(0, int(top) + 1, 5):
        cv2.line(img, (x0, py(deg)), (x0 + pw, py(deg)), (225, 225, 225), 1)
        put(f"{deg}", (x0 - 30, py(deg) + 5), 0.45)
    for (t, e, side), (t2, e2, _) in zip(series, series[1:]):
        if not (math.isnan(e) or math.isnan(e2)) and t2 - t < 0.2:
            cv2.line(img, (px(t), py(e)), (px(t2), py(e2)), colour(side), 1, cv2.LINE_AA)
    cv2.rectangle(img, (x0, y0), (x0 + pw, y0 + ph), (120, 120, 120), 1)
    put("centring error (deg) over time; green background: a prediction on", (x0, y0 - 10))
    put(f"{span:.0f} s", (x0 + pw - 40, y0 + ph + 18), 0.45)
    # Bottom: bars.
    names = [("median", "median error"), ("p95", "p95 error"), ("rms", "RMS error"),
             ("reversals_per_s", "reversals per s"), ("speed_median", "ball speed (deg/s)")]
    bx, by, bh = 60, 390, 130
    # Errors share one scale; the other groups each have their own.
    errors = [results[s].get(k, 0) for s in results if results[s]
              for k in ("median", "p95", "rms")]
    for i, (key, label) in enumerate(names):
        cx = bx + i * group_w
        for j, side in enumerate(sides):
            r = results[side]
            if key not in r or math.isnan(r[key]):
                continue
            group = errors if key in ("median", "p95", "rms") else [
                results[s].get(key, 0) for s in sides]
            peak = max([g for g in group if not math.isnan(g)] + [1e-9])
            top_y = int(by + bh - r[key] / peak * bh)
            x = cx + j * (bar + 6)
            cv2.rectangle(img, (x, top_y), (x + bar, by + bh), colour(side), -1)
            put(f"{r[key]:.1f}", (x, top_y - 6), 0.4 if bar >= 30 else 0.3)
        put(label, (cx, by + bh + 22))
    for j, side in enumerate(sides):
        lx, ly = w - 160 - 140 * (j // 4), 20 + (j % 4) * 20
        cv2.rectangle(img, (lx, ly - 11), (lx + 14, ly + 3), colour(side), -1)
        put(side, (lx + 20, ly + 2), 0.45)
    cv2.imwrite(str(path), img)


def run_folders(given: list[str], base: Path = LOG_DIR) -> list[Path]:
    """The run folders to read: those given, or the newest run.

    An unquoted path with a space ("PDE4446 CW2") reaches here as two
    arguments; if neither is a run but the two joined are, that is used.
    """
    if not given:
        runs = sorted((p.parent for p in base.glob("*/frames.csv")),
                      key=lambda p: (p / "frames.csv").stat().st_mtime)
        if not runs:
            raise FileNotFoundError(f"no runs in {base}")
        return [runs[-1]]
    folders = [Path(g) for g in given]
    joined = Path(" ".join(given))
    if (len(given) > 1 and not any((f / "frames.csv").exists() for f in folders)
            and (joined / "frames.csv").exists()):
        print(f"Read as one path with a space in it: {joined}")
        return [joined]
    return folders


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="*", help="run folders under data/logs (default: the newest)")
    args = parser.parse_args(argv)
    try:
        folders = run_folders(args.runs)
    except FileNotFoundError as exc:
        print(exc)
        return 1
    runs = []
    for folder in folders:
        if not (folder / "frames.csv").exists():
            print(f"{folder}: no frames.csv")
            return 1
        runs.append((folder, read(folder)))
    sides: dict[str, list[dict]] = {}
    for _, rows in runs:
        for side, part in side_rows(rows).items():
            sides.setdefault(side, []).extend(part)
    if len(sides) < 2:
        sides.setdefault(OFF if "cv" in sides or not sides else "cv", [])
    names = ordered(sides)
    results = {side: summarise(sides[side]) for side in names}
    width = 18 if len(names) <= 2 else 12
    print(f"{'':22}" + "".join(f"{n:>{width}}" for n in names))
    lines = [("armed time (s)", "seconds", "{:.0f}"), ("object found (%)", "found_pct", "{:.1f}"),
             ("error median (deg)", "median", "{:.2f}"), ("error p95 (deg)", "p95", "{:.1f}"),
             ("error RMS (deg)", "rms", "{:.2f}"), ("ball speed median", "speed_median", "{:.1f}"),
             ("ball speed p90", "speed_p90", "{:.1f}"),
             ("reversals per s", "reversals_per_s", "{:.2f}"),
             ("still: changes per s", "still_changes_per_s", "{:.2f}")]
    for label, key, fmt in lines:
        cells = []
        for side in names:
            r = results[side]
            value = r.get(key) if r else None
            cells.append("-" if value is None or (isinstance(value, float) and math.isnan(value))
                         else fmt.format(value))
        print(f"{label:<22}" + "".join(f"{c:>{width}}" for c in cells))
    short = [n for n in names if not results[n]]
    if short:
        print(f"\n{', '.join(short)}: under 30 armed frames. "
              "Use track --ab 20 (with --estimators), or the k and e keys.")
    speed = [results[n]["speed_median"] for n in names
             if results[n] and results[n].get("speed_median")]
    if len(speed) >= 2 and max(speed) > 1.5 * min(speed):
        print("\nThe ball moved at different speeds on different sides: compare with care.")
    path = runs[0][0] / "comparison.png"
    chart(runs, results, path)
    print(f"\nChart: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
