"""Lock on to an object with OpenCV's CSRT tracker, and follow only that.

The detectors look for their object afresh in every frame: the colour of the
ping-pong ball, the black patches of the stress ball, a phone for the
network. A tracker works the other way. CSRT (Lukezic et al., "Discriminative
Correlation Filter with Channel and Spatial Reliability", CVPR 2017) is given
a box once, learns what is inside it (edge directions, colour names and
grey levels, with a mask that leaves out the background in the box's
corners), and in each new frame finds the best match near where the object
was, updating what it has learnt as the object turns.

``CsrtLock`` puts the two together:

* With a detector (Objects A, B and C), it passes the detector's results on
  until the object has been found on ``after_frames`` frames in a row. Then
  it starts CSRT on that box and stops running the detector: from then on
  only CSRT follows the object.
* Without one (Object D), it waits for a box (``aim``), such as one drawn
  with the mouse, so it can follow anything.

The lock lasts until the operator ends it: ``reset`` drops it and, with a
detector, looks for the object again. In the tracker that is the object's
key pressed again. CSRT knows how the object looked, not what it is, so it
can slide onto the background or onto the hand holding the object. It
reports the object lost only when nothing nearby matches well; the rig then
holds as it does for a missed detection, and CSRT keeps looking where it
last saw the object, so it finds it again if it comes back there.

CSRT is in opencv-contrib-python, not in the plain opencv-python build.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, fields

import cv2
import numpy as np

from pantilt.detection.base import Detection, DetectionResult

# The states, shown on the screen and written to the run log.
SEEKING = "seeking"      # the detector is looking; not locked yet
WAITING = "waiting"      # no detector: waiting for a box
LOCKED = "locked"        # CSRT is following the object
LOST = "lost"            # CSRT found no good match in this frame; it keeps looking

INSTALL = "CSRT needs opencv-contrib-python: pip uninstall opencv-python, " \
          "then pip install -r requirements.txt"


def csrt_available() -> bool:
    return hasattr(cv2, "TrackerCSRT_create")


@dataclass
class LockConfig:
    # Frames in a row the detector must find the object before CSRT takes
    # over. One false detection would otherwise be followed until the
    # operator noticed; three cost a tenth of a second.
    after_frames: int = 3
    # A box narrower or shorter than this is widened about its centre:
    # CSRT has too few pixels to learn from in a smaller one.
    min_box_px: int = 12
    # How clear CSRT's best match must be (its peak-to-sidelobe ratio)
    # before it reports the object found. OpenCV's default, 0.035, kept a
    # "match" on the background after the stress ball had left the view.
    # At 0.08 that stopped (0 of 82 such frames on the clips where it locked
    # on the ball, down from 35) and the ball was still found as often; at
    # 0.15 it was lost in most frames (docs/csrt-lock.md).
    psr_threshold: float = 0.08

    def __post_init__(self) -> None:
        for name, low in (("after_frames", 1), ("min_box_px", 4)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < low:
                raise ValueError(f"lock {name} must be a whole number, at least {low}")
        psr = self.psr_threshold
        if isinstance(psr, bool) or not isinstance(psr, (int, float)) or not 0 < psr < 1:
            raise ValueError("lock psr_threshold must be between 0 and 1")

    @classmethod
    def from_dict(cls, data: dict | None) -> "LockConfig":
        data = dict(data or {})
        unknown = set(data) - {f.name for f in fields(cls)}
        if unknown:
            raise ValueError(f"unknown lock settings: {', '.join(sorted(unknown))}")
        return cls(**data)


def detection_box(det: Detection) -> tuple[float, float, float, float]:
    """The box to lock on to: the fitted circle's square, or the detector's box."""
    if det.radius:
        r = det.radius
        return det.cx - r, det.cy - r, 2 * r, 2 * r
    return tuple(float(v) for v in det.bbox)


def close(a: Detection, b: Detection) -> bool:
    """Whether ``b`` is near enough to ``a`` to be the same object a frame later."""
    size = max(*detection_box(a)[2:], 1.0)
    return (b.cx - a.cx) ** 2 + (b.cy - a.cy) ** 2 <= size ** 2


def fit_box(box, shape, min_px: int) -> tuple[int, int, int, int] | None:
    """Make ``box`` at least ``min_px`` each way and keep it inside the frame.

    Returns None when the box is not in the frame at all.
    """
    height, width = shape[:2]
    x, y, w, h = (float(v) for v in box)
    if w < 0:
        x, w = x + w, -w
    if h < 0:
        y, h = y + h, -h
    cx, cy = x + w / 2, y + h / 2
    w, h = max(w, min_px), max(h, min_px)
    x0, y0 = max(0.0, cx - w / 2), max(0.0, cy - h / 2)
    x1, y1 = min(float(width), cx + w / 2), min(float(height), cy + h / 2)
    if x1 - x0 < min_px or y1 - y0 < min_px:
        return None
    return int(round(x0)), int(round(y0)), int(round(x1 - x0)), int(round(y1 - y0))


def new_tracker(frame: np.ndarray, box: tuple[int, int, int, int], psr_threshold: float):
    """A CSRT tracker started on ``box`` in ``frame``; None if OpenCV refuses the box."""
    params = cv2.TrackerCSRT_Params()
    params.psr_threshold = psr_threshold
    tracker = cv2.TrackerCSRT_create(params)
    try:
        tracker.init(frame, box)
    except cv2.error:
        return None
    return tracker


class CsrtLock:
    """A detector that finds the object once (or is given a box), then CSRT follows it."""

    def __init__(self, seed=None, cfg: LockConfig | None = None, label: str = "CSRT") -> None:
        if not csrt_available():
            raise RuntimeError(INSTALL)
        self.seed = seed
        self.cfg = cfg or LockConfig()
        self.label = label
        # A ball's size in the image tells its distance (the size gain uses
        # that); an object drawn round with the mouse could be anything.
        self.size_cue = getattr(seed, "size_cue", True) if seed is not None else False
        self.lock_state = SEEKING if seed is not None else WAITING
        self.box: tuple[int, int, int, int] | None = None    # the last box followed
        self._tracker = None
        self._aimed: tuple[float, float, float, float] | None = None
        self._run = 0                         # detections of the same object in a row
        self._last: Detection | None = None   # the detector's last detection
        self._good = None                     # (frame, box): the last time CSRT was on it

    @property
    def locked(self) -> bool:
        return self._tracker is not None

    def reset(self) -> None:
        """Drop the lock. With a detector, look for the object again."""
        self._tracker = self._aimed = self.box = self._last = self._good = None
        self._run = 0
        self.lock_state = SEEKING if self.seed is not None else WAITING
        reset = getattr(self.seed, "reset", None)
        if callable(reset):
            reset()

    def aim(self, box) -> None:
        """Lock on to ``box`` (x, y, width, height, in pixels) in the next frame."""
        self._aimed = tuple(float(v) for v in box)

    def detect(self, frame: np.ndarray) -> DetectionResult:
        start = time.perf_counter()
        if self._aimed is not None:
            box, self._aimed = fit_box(self._aimed, frame.shape, self.cfg.min_box_px), None
            if box is not None and self._start(frame, box):
                return self._result(box, start)
        if self._tracker is not None:
            return self._follow(frame, start)
        if self.seed is None:
            return DetectionResult(None, elapsed_ms=self._ms(start))
        found = self.seed.detect(frame)
        best = found.best
        # Only the same object counts again: a detection that jumped further
        # than the object's own size since the last frame starts a new count.
        self._run = 0 if best is None else (
            self._run + 1 if self._last is not None and close(self._last, best) else 1)
        self._last = best
        if best is not None and self._run >= self.cfg.after_frames:
            box = fit_box(detection_box(best), frame.shape, self.cfg.min_box_px)
            if box is not None:
                self._start(frame, box)
        # The detector's own result this frame: it found the object.
        return DetectionResult(best, found.candidates, found.mask, self._ms(start))

    def _start(self, frame: np.ndarray, box: tuple[int, int, int, int]) -> bool:
        tracker = new_tracker(frame, box, self.cfg.psr_threshold)
        if tracker is None:
            return False
        self._tracker, self.box, self.lock_state = tracker, box, LOCKED
        self._good = frame.copy(), box
        return True

    def _follow(self, frame: np.ndarray, start: float) -> DetectionResult:
        try:
            ok, box = self._tracker.update(frame)
        except cv2.error:
            ok = False
        box = tuple(int(round(v)) for v in box) if ok else None
        # A box that has left the frame or shrunk to nothing is no match either.
        if box is None or box[2] < 1 or box[3] < 1:
            self.lock_state = LOST
            # OpenCV's CSRT never finds the object again after a miss: it
            # then searches round the point (-1, -1). A new one, started on
            # the last frame where it was on the object, looks there again.
            self._tracker = new_tracker(*self._good, self.cfg.psr_threshold) or self._tracker
            return DetectionResult(None, elapsed_ms=self._ms(start))
        self.lock_state, self.box = LOCKED, box
        self._good = frame.copy(), box
        return self._result(box, start)

    def _result(self, box, start: float) -> DetectionResult:
        x, y, w, h = box
        det = Detection(x + w / 2, y + h / 2, box, float(w * h), 1.0, label=self.label)
        return DetectionResult(det, [det], None, self._ms(start))

    @staticmethod
    def _ms(start: float) -> float:
        return (time.perf_counter() - start) * 1000
