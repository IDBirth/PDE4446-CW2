"""Frame sources: a live webcam or a recorded video file.

Both give the same interface, so the rest of the tracker does not care where
frames come from::

    with open_source("auto") as source:     # or open_source(0), open_source("clip.mp4")
        frame = source.read()               # Frame or None

"auto" finds the Logitech C270 by name. A camera's index is not a fixed
property: on macOS OpenCV numbers the cameras in order of their unique IDs,
so the C270's index depends on which other cameras are present. On the
development MacBook the C270 is 0 and the built-in camera 1, while ffmpeg
lists them the other way round. A hard-coded index can therefore silently
open the built-in camera.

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

import platform
import re
import subprocess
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

    def __init__(self, camera: int | str = "auto", width: int = 640, height: int = 480,
                 fps: int = 30) -> None:
        # camera: an OpenCV index, or "auto" to find the C270 by name.
        self.index, self.name = resolve_camera(camera)
        if platform.system() == "Darwin":
            # The index ordering resolve_camera reproduces is AVFoundation's.
            self._cap = cv2.VideoCapture(self.index, cv2.CAP_AVFOUNDATION)
        else:
            self._cap = cv2.VideoCapture(self.index)
        if not self._cap.isOpened():
            raise RuntimeError(
                f"Could not open {self.name} (index {self.index}). On macOS, allow camera "
                "access for your terminal or editor in System Settings > Privacy & "
                "Security > Camera.")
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
#Camera Loop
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


def parse_camera_list(text: str) -> list[tuple[str, str]]:
    """Parse ``system_profiler SPCameraDataType`` into (name, unique ID) pairs."""
    cameras, name = [], None
    for line in text.splitlines():
        header = re.match(r"^\s{2,}(\S.*):$", line)       # "    Logi C270 HD WebCam:"
        unique_id = re.match(r"^\s+Unique ID:\s*(\S+)", line)
        if unique_id and name:
            cameras.append((name, unique_id.group(1)))
            name = None
        elif header:
            name = header.group(1)
    return cameras


def opencv_order(cameras: list[tuple[str, str]]) -> list[tuple[int, str]]:
    """Number cameras the way OpenCV does on macOS, as (index, name).

    OpenCV's AVFoundation backend (cap_avfoundation_mac.mm) lists the video
    devices, sorts them by uniqueID, and an index picks from that sorted list.
    """
    ordered = sorted(cameras, key=lambda camera: camera[1])
    return [(index, name) for index, (name, _) in enumerate(ordered)]


def list_cameras() -> list[tuple[int, str]]:
    """The cameras OpenCV can open, as (index, name). macOS only; [] elsewhere."""
    if platform.system() != "Darwin":
        return []
    try:
        result = subprocess.run(["system_profiler", "SPCameraDataType"],
                                capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return opencv_order(parse_camera_list(result.stdout))


def find_camera(hint: str = "C270", cameras: list[tuple[int, str]] | None = None
                ) -> tuple[int, str] | None:
    """The (index, name) of the first camera whose name contains ``hint``."""
    for index, name in (list_cameras() if cameras is None else cameras):
        if hint.lower() in name.lower():
            return index, name
    return None


def is_camera(source: int | str | Path) -> bool:
    """True for a camera setting (an index or "auto"), False for a video file."""
    return (isinstance(source, int)
            or (isinstance(source, str) and (source.isdigit() or source == "auto")))


def resolve_camera(camera: int | str = "auto", finder=find_camera) -> tuple[int, str]:
    """Turn a camera setting into (OpenCV index, description).

    "auto" looks for the C270 by name and falls back to index 0 when it is
    not found (or the list of cameras is not available on this system).
    """
    if isinstance(camera, int) or (isinstance(camera, str) and camera.isdigit()):
        return int(camera), f"camera {int(camera)}"
    if camera == "auto":
        found = finder()
        return found if found else (0, "camera 0 (no C270 found by name)")
    raise ValueError(f"not a camera index or 'auto': {camera!r}")


def open_source(source: int | str | Path, width: int = 640, height: int = 480,
                fps: int = 30, realtime: bool = False, loop: bool = False) -> FrameSource:
    """Open a webcam (index, digit string or "auto") or a video file (path)."""
    if is_camera(source):
        return WebcamSource(source, width, height, fps)
    return VideoFileSource(source, realtime=realtime, loop=loop)
