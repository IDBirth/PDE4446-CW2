"""Recording everything that happens in a run, in the style of a ROS bag.

A bag is a folder with every message of a run on ONE clock, and the camera
frames the tracker actually used:

    messages.jsonl   one message per line: {"t": ..., "topic": ..., ...}
    video.avi        the raw frames (MJPEG); frame k of the video is the
                     /camera message with "video": k

``t`` is time.monotonic() in seconds for every topic, including the serial
thread's, so any two messages can be compared directly.

    /camera         frame, video            a frame arrived from the camera
    /detection      frame, found, x, y ...  the detector finished on that frame
    /prediction     frame, pose, target, velocity ...   the Kalman filter and rig model
    /control        frame, mode, armed, pan, tilt ...   the command was decided
    /serial/tx      pan, tilt, line, keepalive          written to the board
    /serial/rx      data, ack, rtt_ms                   what the board returned
    /serial/state   state, error
    /event          text

What it cannot see: a /camera time is when the frame reached this program,
after the camera's exposure and USB transfer. And the board returns only OK,
never its position. Both show up only as the time from a command to visible
movement, which ``python -m pantilt.tools.bag delay`` measures.

Writing happens on a background thread. If the disk cannot keep up, video
frames are dropped and counted; the tracker is never held up.
"""

from __future__ import annotations

import json
import queue
import threading
from bisect import bisect_right
from pathlib import Path

import cv2
import numpy as np

MAX_QUEUED_IMAGES = 90          # 3 s at 30 fps, about 80 MB


class BagWriter:
    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.video_frames = 0           # frames accepted for the video
        self.video_dropped = 0
        self.error: str | None = None
        self._images_waiting = 0
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._file = open(self.folder / "messages.jsonl", "w", encoding="utf-8")
        self._thread = threading.Thread(target=self._run, name="Bag", daemon=True)
        self._closed = False
        self._thread.start()

    def write(self, topic: str, t: float, **data) -> None:
        """Record one message. Never blocks; safe from any thread."""
        if not self._closed:
            self._queue.put(("message", {"t": round(t, 5), "topic": topic, **data}))

    def image(self, frame, video: bool = True) -> int | None:
        """Record a camera frame. Returns its number in the video, if it is in it."""
        number = None
        if video and not self._closed:
            with self._lock:
                if self._images_waiting < MAX_QUEUED_IMAGES:
                    self._images_waiting += 1
                    number = self.video_frames
                    self.video_frames += 1
                else:
                    self.video_dropped += 1
            if number is not None:
                self._queue.put(("image", frame.image))
        self.write("/camera", frame.t, frame=frame.index, video=number)
        return number

    def close(self) -> None:
        """Write everything still queued, then close the files."""
        if self._closed:
            return
        self._closed = True
        self._queue.put(("stop", None))
        self._thread.join()
        if self.error:
            print(f"Recording problem: {self.error}")
        if self.video_dropped:
            print(f"{self.video_dropped} video frames were dropped (disk too slow).")

    def _run(self) -> None:
        video = None
        while True:
            kind, item = self._queue.get()
            if kind == "stop":
                break
            try:
                if kind == "message":
                    self._file.write(json.dumps(item) + "\n")
                else:
                    if video is None:
                        h, w = item.shape[:2]
                        video = cv2.VideoWriter(str(self.folder / "video.avi"),
                                                cv2.VideoWriter_fourcc(*"MJPG"), 30.0, (w, h))
                        if not video.isOpened():
                            self.error = "could not open video.avi"
                    video.write(item)
            except (OSError, ValueError, TypeError, cv2.error) as exc:
                self.error = str(exc)
            if kind == "image":
                with self._lock:
                    self._images_waiting -= 1
        if video is not None:
            video.release()
        self._file.close()


class Bag:
    """A recorded bag, read back."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder)
        path = self.folder / "messages.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"{path}: not a bag")
        self.messages = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                self.messages.append(json.loads(line))
            except json.JSONDecodeError:
                break                       # cut short by a crash
        # Threads queue messages slightly out of order.
        self.messages.sort(key=lambda m: m["t"])

    def topic(self, name: str) -> list[dict]:
        return [m for m in self.messages if m["topic"] == name]

    @property
    def topics(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for m in self.messages:
            counts[m["topic"]] = counts.get(m["topic"], 0) + 1
        return counts

    def images(self):
        """Yield (message, image) for every recorded video frame."""
        cap = cv2.VideoCapture(str(self.folder / "video.avi"))
        try:
            for m in sorted((m for m in self.topic("/camera") if m["video"] is not None),
                            key=lambda m: m["video"]):
                ok, image = cap.read()
                if not ok:
                    return
                yield m, image
        finally:
            cap.release()


def command_at(tx: list[dict], times: np.ndarray, axis: str) -> np.ndarray:
    """The last command written at or before each time (0, home, before the first)."""
    sent = [m["t"] for m in tx]
    values = [0.0] + [m[axis] for m in tx]
    return np.array([values[bisect_right(sent, t)] for t in times])
