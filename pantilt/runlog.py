"""Run logs: one folder per run, one CSV row per frame, and a summary.

    data/logs/2026-11-25_141500_ping_pong_ball/
        meta.json       settings used
        frames.csv      one row per processed frame (FRAME_FIELDS)
        events.csv      arming, object switches, link changes
        summary.json    see summarise()
        video.avi       the raw camera frames, while recording is on

The centring error is always taken from the raw detection.
"""

from __future__ import annotations

import csv
import json
import math
import time
from pathlib import Path

import cv2
import numpy as np

LOG_DIR = Path(__file__).resolve().parent.parent / "data" / "logs"
FRAME_FIELDS = [
    "frame", "t_s", "object", "mode", "armed", "x", "y", "confidence",
    "err_x_px", "err_y_px", "err_x_deg", "err_y_deg", "cmd_pan", "cmd_tilt", "flags",
    "detect_ms", "loop_ms", "link", "sent", "acked", "timeouts", "errors",
    "rtt_ms", "video_frame",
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
        self._video: cv2.VideoWriter | None = None
        self._video_frames = 0
        self.recording = False

    def write(self, result, obj: str, stats, loop_ms: float) -> None:
        if self._t0 is None:
            self._t0 = result.frame.t
        t = result.frame.t - self._t0
        best, px, deg = result.detection.best, result.error_px, result.error_deg
        video_frame = ""
        if self.recording:
            video_frame = self._write_video(result.frame.image)
        row = {
            "frame": result.frame.index, "t_s": f"{t:.4f}", "object": obj,
            "mode": result.mode, "armed": int(result.armed),
            "x": f"{best.cx:.1f}" if px else "", "y": f"{best.cy:.1f}" if px else "",
            "confidence": f"{best.confidence:.3f}" if px else "",
            "err_x_px": f"{px[0]:.1f}" if px else "", "err_y_px": f"{px[1]:.1f}" if px else "",
            "err_x_deg": f"{deg[0]:.3f}" if deg else "",
            "err_y_deg": f"{deg[1]:.3f}" if deg else "",
            "cmd_pan": f"{result.command[0]:.4f}", "cmd_tilt": f"{result.command[1]:.4f}",
            "flags": result.control.flags if result.control else "",
            "detect_ms": f"{result.detection.elapsed_ms:.2f}", "loop_ms": f"{loop_ms:.2f}",
            "link": result.link_state, "sent": stats.sent, "acked": stats.acked,
            "timeouts": stats.timeouts, "errors": stats.errors,
            "rtt_ms": f"{stats.last_rtt_s * 1000:.2f}" if stats.last_rtt_s else "",
            "video_frame": video_frame,
        }
        self.rows.append(row)
        self._writer.writerow(row)
        for event in result.events:
            self._event_writer.writerow([f"{t:.4f}", event])

    def event(self, text: str) -> None:
        self._event_writer.writerow([self.rows[-1]["t_s"] if self.rows else "0", text])

    def _write_video(self, image) -> int:
        if self._video is None:
            h, w = image.shape[:2]
            self._video = cv2.VideoWriter(str(self.folder / "video.avi"),
                                          cv2.VideoWriter_fourcc(*"MJPG"), 30.0, (w, h))
            if not self._video.isOpened():
                raise RuntimeError("could not open the video file for recording")
        self._video.write(image)
        self._video_frames += 1
        return self._video_frames - 1

    def close(self) -> dict:
        summary = summarise(self.rows)
        (self.folder / "summary.json").write_text(json.dumps(summary, indent=2))
        self._frames.close()
        self._events.close()
        if self._video is not None:
            self._video.release()
        return summary
