"""Run logs: one folder per run, one CSV row per frame, and a summary.

    data/logs/2026-11-25_141500_ping_pong_ball/
        meta.json       settings used
        frames.csv      one row per processed frame (FRAME_FIELDS)
        events.csv      arming, object switches, CSRT locks, link changes
        summary.json    see summarise()
        messages.jsonl  the bag: every frame, command and reply on one clock
    video.avi       the raw camera frames, while recording is on

The bag's format is described in pantilt/bag.py.
The centring error is always taken from the raw detection.
"""

from __future__ import annotations

import csv
import json
import math
import time
from pathlib import Path

import numpy as np

from pantilt.bag import BagWriter

LOG_DIR = Path(__file__).resolve().parent.parent / "data" / "logs"
FRAME_FIELDS = [
    "frame", "t_s", "object", "mode", "armed", "x", "y", "confidence",
    "err_x_px", "err_y_px", "err_x_deg", "err_y_deg", "size", "gain_scale", "predicting", "aim_x_deg", "aim_y_deg",
    "pose_x_deg", "pose_y_deg", "cmd_pan", "cmd_tilt",
    "flags",
    "detect_ms", "loop_ms", "link", "sent", "acked", "timeouts", "errors",
    "rtt_ms", "video_frame", "estimator",
    "lock",          # the CSRT lock: seeking, waiting, locked or lost; empty without one
]


def summarise(rows: list[dict]) -> dict:
    """Frame rate, time in each mode and centring error.

    Errors cover frames that were armed and TRACKING, so a run on which the
    motors never moved reports none.
    """
    out: dict = {"frames": len(rows)}
    if not rows:
        return out
    t = np.array([float(r["t_s"]) for r in rows])
    if len(t) > 1 and t[-1] > t[0]:
        out["duration_s"] = round(float(t[-1] - t[0]), 2)
        out["fps"] = round((len(t) - 1) / float(t[-1] - t[0]), 2)
    out["found_pct"] = round(100 * sum(r["x"] != "" for r in rows) / len(rows), 1)
    modes = [r["mode"] for r in rows]
    out["mode_pct"] = {m: round(100 * modes.count(m) / len(rows), 1) for m in sorted(set(modes))}
    for unit in ("px", "deg"):
        err = [math.hypot(float(r[f"err_x_{unit}"]), float(r[f"err_y_{unit}"]))
               for r in rows if r["mode"] == "TRACKING" and int(r["armed"])]
        if err:
            out[f"error_{unit}"] = {
                "frames": len(err), "median": round(float(np.median(err)), 2),
                "p95": round(float(np.percentile(err, 95)), 2),
                "rms": round(float(np.sqrt(np.mean(np.square(err)))), 2),
                "max": round(max(err), 2)}
    return out


class RunLog:
    def __init__(self, name: str, meta: dict, base: Path = LOG_DIR) -> None:
        stem = f"{time.strftime('%Y-%m-%d_%H%M%S')}_{name}"
        self.folder = Path(base) / stem
        n = 2
        while self.folder.exists():
            self.folder = Path(base) / f"{stem}_{n}"
            n += 1
        self.folder.mkdir(parents=True)
        (self.folder / "meta.json").write_text(json.dumps(meta, indent=2, default=str))
        self.rows: list[dict] = []
        self._t0: float | None = None
        self._frames = open(self.folder / "frames.csv", "w", newline="")
        self._writer = csv.DictWriter(self._frames, FRAME_FIELDS)
        self._writer.writeheader()
        self._events = open(self.folder / "events.csv", "w", newline="")
        self._event_writer = csv.writer(self._events)
        self._event_writer.writerow(["t_s", "event"])
        self.bag = BagWriter(self.folder)
        self.recording = False

    def write(self, result, obj: str, stats, loop_ms: float,
              t_done: float | None = None) -> None:
        """Log one frame. ``t_done`` is when the step finished, on the frame's clock."""
        if self._t0 is None:
            self._t0 = result.frame.t
        t = result.frame.t - self._t0
        best, px, deg = result.detection.best, result.error_px, result.error_deg
        t_done = result.frame.t + loop_ms / 1000 if t_done is None else t_done
        number = self._write_bag(result, obj, t_done)
        video_frame = "" if number is None else number
        row = {
            "frame": result.frame.index, "t_s": f"{t:.4f}", "object": obj,
            "mode": result.mode, "armed": int(result.armed),
            "x": f"{best.cx:.1f}" if px else "", "y": f"{best.cy:.1f}" if px else "",
            "confidence": f"{best.confidence:.3f}" if px else "",
            "err_x_px": f"{px[0]:.1f}" if px else "", "err_y_px": f"{px[1]:.1f}" if px else "",
            "err_x_deg": f"{deg[0]:.3f}" if deg else "",
            "err_y_deg": f"{deg[1]:.3f}" if deg else "",
            "size": f"{result.size:.4f}" if result.size else "",
            "gain_scale": f"{result.control.gain_scale:.3f}" if result.control else "",
            "predicting": int(result.predicting),
            "aim_x_deg": f"{result.aim.target[0]:.3f}" if result.aim else "",
            "aim_y_deg": f"{result.aim.target[1]:.3f}" if result.aim else "",
            "pose_x_deg": f"{result.pose[0]:.3f}" if result.pose else "",
            "pose_y_deg": f"{result.pose[1]:.3f}" if result.pose else "",
            "cmd_pan": f"{result.command[0]:.4f}", "cmd_tilt": f"{result.command[1]:.4f}",
            "flags": result.control.flags if result.control else "",
            "detect_ms": f"{result.detection.elapsed_ms:.2f}", "loop_ms": f"{loop_ms:.2f}",
            "link": result.link_state, "sent": stats.sent, "acked": stats.acked,
            "timeouts": stats.timeouts, "errors": stats.errors,
            "rtt_ms": f"{stats.last_rtt_s * 1000:.2f}" if stats.last_rtt_s else "",
            "video_frame": video_frame, "estimator": result.estimator,
            "lock": getattr(result, "lock", ""),
        }
        self.rows.append(row)
        self._writer.writerow(row)
        for event in result.events:
            self._event_writer.writerow([f"{t:.4f}", event])
            self.bag.write("/event", t_done, text=event)

    def event(self, text: str) -> None:
        self._event_writer.writerow([self.rows[-1]["t_s"] if self.rows else "0", text])
        self.bag.write("/event", time.monotonic(), text=text)

    def _write_bag(self, result, obj: str, t_done: float) -> int | None:
        frame, best = result.frame, result.detection.best
        number = self.bag.image(frame, video=self.recording)
        found = result.error_px is not None
        data = {"frame": frame.index, "object": obj, "found": found,
                "ms": round(result.detection.elapsed_ms, 3)}
        if getattr(result, "lock", ""):
            data["lock"] = result.lock
        if found:
            data.update(x=round(best.cx, 2), y=round(best.cy, 2),
                        r=round(best.radius, 2) if best.radius else None,
                        conf=round(best.confidence, 3))
        self.bag.write("/detection", frame.t + result.detection.elapsed_ms / 1000, **data)
        pan, tilt = result.command
        c = result.control
        sent_at = result.sent_at
        self.bag.write(
            "/control", t_done, frame=frame.index, mode=result.mode, armed=result.armed,
            err_deg=[round(v, 3) for v in result.error_deg] if found else None,
            pan=round(pan, 4), tilt=round(tilt, 4),
            step_deg=[round(c.pan.step_deg, 4), round(c.tilt.step_deg, 4)] if c else None,
            flags=c.flags if c else "", size=round(result.size, 4) if result.size else None,
            gain_scale=round(c.gain_scale, 3) if c else None, sent=sent_at is not None,
            t_sent=round(sent_at, 5) if sent_at is not None else None)
        if result.pose is not None:
            aim = result.aim
            two = lambda v: [round(v[0], 3), round(v[1], 3)]
            self.bag.write("/prediction", t_done, frame=frame.index, pose=two(result.pose),
                           steering=result.predicting, estimator=result.estimator or None,
                           angle=two(aim.angle) if aim else None,
                           velocity=two(aim.velocity) if aim else None,
                           target=two(aim.target) if aim else None,
                           fresh=aim.fresh if aim else None,
                           rejected=aim.rejected if aim else None)
        return number

    def close(self) -> dict:
        summary = summarise(self.rows)
        (self.folder / "summary.json").write_text(json.dumps(summary, indent=2))
        self._frames.close()
        self._events.close()
        self.bag.close()
        return summary
