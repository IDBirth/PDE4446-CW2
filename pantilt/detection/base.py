"""Types shared by all detectors."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class Detection:
    """One detected object in pixel coordinates.

    ``cx, cy`` is the point the tracker should centre on. ``confidence`` is
    in 0..1 and its meaning depends on the detector (circularity for the
    colour detector, class score for a neural detector).
    """

    cx: float
    cy: float
    bbox: tuple[int, int, int, int]      # x, y, width, height
    area: float                          # pixels covered by the object
    confidence: float
    radius: float | None = None          # set by detectors that fit a circle
    label: str = ""


@dataclass
class DetectionResult:
    """Output of a detector for one frame."""

    best: Detection | None                          # the object to track, if any
    candidates: list[Detection] = field(default_factory=list)   # every valid object found
    mask: np.ndarray | None = None                  # binary debug image, if the detector has one
    elapsed_ms: float = 0.0                         # time spent detecting
