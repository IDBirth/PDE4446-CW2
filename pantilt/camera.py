"""Frame sources: a live webcam or a recorded video file.

Both give the same interface, so the rest of the tracker does not care where
frames come from::

    with open_source(0) as source:          # or open_source("clip.mp4")
        frame = source.read()               # Frame or None

Live webcams are read on a background thread that keeps only the newest
frame. If the tracker is slower than the camera, it skips frames instead of
working through a growing backlog, which would add latency to every command.

Video files are read in order. With ``realtime=True`` they are paced to their
recorded frame rate, so a replay behaves like the live camera; otherwise they
run as fast as the pipeline allows.

Frame.t is a time in seconds: time.monotonic() at capture for a webcam, and
the position within the video for a file.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


@dataclass
class Frame:
    """One captured image."""

    image: np.ndarray    # BGR, as OpenCV delivers it
    index: int           # frame number from the start of the source
    t: float             # capture time in seconds (see module docstring)


class FrameSource:
    """Common interface of WebcamSource and VideoFileSource."""

    width: int
    height: int
    fps: float
    live: bool

    def read(self, timeout: float = 1.0) -> Frame | None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def __enter__(self) -> "FrameSource":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class WebcamSource(FrameSource):
    """A live camera read on a background thread (newest frame only)."""

    live = True

    def __init__(self, index: int = 0, width: int = 640, height: int = 480,
                 fps: int = 30) -> None:
        self._cap = cv2.VideoCapture(index)
        if not self._cap.isOpened():
            raise RuntimeError(
                f"Could not open camera {index}. On macOS, allow camera access for "
                "your terminal or editor in System Settings > Privacy & Security > Camera.")
        # Requests only: the camera picks the nearest mode it supports.
        self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self._cap.set(cv2.CAP_PROP_FPS, fps)
        self.width = int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self.fps = self._cap.get(cv2.CAP_PROP_FPS) or float(fps)

        self._latest: Frame | None = None
        self._last_returned = -1
        self._count = 0
        self.dropped = 0      # frames replaced by a newer one before being read
        self._new_frame = threading.Condition()
        self._running = True
        self._thread = threading.Thread(target=self._grab_loop, name="Webcam", daemon=True)
        self._thread.start()

    def _grab_loop(self) -> None:
        while self._running:
            ok, image = self._cap.read()
            if not ok:
                time.sleep(0.005)
                continue
            frame = Frame(image=image, index=self._count, t=time.monotonic())
            self._count += 1
            with self._new_frame:
                self._latest = frame          # older unread frames are dropped
                self._new_frame.notify_all()

    def read(self, timeout: float = 1.0) -> Frame | None:
        """Return the newest frame not returned before, waiting up to ``timeout``."""
        deadline = time.monotonic() + timeout
        with self._new_frame:
            while self._latest is None or self._latest.index == self._last_returned:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not self._running:
                    return None
                self._new_frame.wait(remaining)
            # Frames between the last one returned and this one were skipped.
            if self._last_returned >= 0:
                self.dropped += self._latest.index - self._last_returned - 1
            self._last_returned = self._latest.index
            return self._latest

    def close(self) -> None:
        self._running = False
        self._thread.join(timeout=1.0)
        self._cap.release()


class VideoFileSource(FrameSource):
    """A recorded video, read frame by frame."""

    live = False

    def __init__(self, path: str | Path, realtime: bool = False, loop: bool = False) -> None:
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(self.path)
        self._cap = cv2.VideoCapture(str(self.path))
        if not self._cap.isOpened():
            raise RuntimeError(f"Could not open video {self.path}")
        self.width = int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self.fps = self._cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.frame_count = int(self._cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self.realtime = realtime
        self.loop = loop
        self._index = 0
        self._start_wall: float | None = None

    def read(self, timeout: float = 1.0) -> Frame | None:
        """Return the next frame, or None at the end of the video."""
        ok, image = self._cap.read()
        if not ok and self.loop and self._index > 0:
            self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self._start_wall = None
            ok, image = self._cap.read()
        if not ok:
            return None
        t = self._index / self.fps
        if self.realtime:
            # Sleep until this frame's place in the recording comes round.
            now = time.monotonic()
            if self._start_wall is None:
                self._start_wall = now - t
            delay = self._start_wall + t - now
            if delay > 0:
                time.sleep(delay)
        frame = Frame(image=image, index=self._index, t=t)
        self._index += 1
        return frame

    def close(self) -> None:
        self._cap.release()


def open_source(source: int | str | Path, width: int = 640, height: int = 480,
                fps: int = 30, realtime: bool = False, loop: bool = False) -> FrameSource:
    """Open a webcam (int or digit string) or a video file (path)."""
    if isinstance(source, int) or (isinstance(source, str) and source.isdigit()):
        return WebcamSource(int(source), width, height, fps)
    return VideoFileSource(source, realtime=realtime, loop=loop)
