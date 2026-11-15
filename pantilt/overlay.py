"""On-screen overlay: what the tracker sees and what it is doing.

Draws onto the camera image:

* the frame centre (white cross) - where the object should be kept;
* the detected object (green circle or box, red dot at its centre);
* the error vector from the frame centre to the object (yellow line);
* a text panel with the object, its position and error, FPS, detection
  time, and (once control is added) the commands being sent.

Everything is drawn on a copy, so the original frame stays untouched for
logging or recording.
"""

from __future__ import annotations

import cv2
import numpy as np

from pantilt.detection.base import DetectionResult
from pantilt.geometry import CameraModel

WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
GREEN = (0, 220, 0)
RED = (0, 0, 255)
YELLOW = (0, 220, 255)
GREY = (160, 160, 160)

FONT = cv2.FONT_HERSHEY_SIMPLEX


def put_text(image: np.ndarray, text: str, org: tuple[int, int], colour=WHITE,
             scale: float = 0.5) -> None:
    """Text with a dark outline so it stays readable on any background."""
    cv2.putText(image, text, org, FONT, scale, BLACK, 3, cv2.LINE_AA)
    cv2.putText(image, text, org, FONT, scale, colour, 1, cv2.LINE_AA)


def draw_centre(image: np.ndarray, camera: CameraModel, size: int = 12) -> None:
    """Cross at the image centre."""
    cx, cy = (int(round(v)) for v in camera.centre)
    cv2.line(image, (cx - size, cy), (cx + size, cy), WHITE, 1, cv2.LINE_AA)
    cv2.line(image, (cx, cy - size), (cx, cy + size), WHITE, 1, cv2.LINE_AA)


def draw_overlay(
    frame: np.ndarray,
    camera: CameraModel,
    result: DetectionResult,
    *,
    title: str = "",
    fps: float | None = None,
    extra_lines: list[str] | None = None,
) -> np.ndarray:
    """Return a copy of ``frame`` with the tracking overlay drawn on it."""
    image = frame.copy()
    draw_centre(image, camera)

    # Other valid candidates in grey, so false positives are visible.
    for cand in result.candidates[1:]:
        x, y, w, h = cand.bbox
        cv2.rectangle(image, (x, y), (x + w, y + h), GREY, 1)

    lines = [title] if title else []
    det = result.best
    if det is not None:
        centre = (int(round(det.cx)), int(round(det.cy)))
        if det.radius:
            cv2.circle(image, centre, int(round(det.radius)), GREEN, 2, cv2.LINE_AA)
        else:
            x, y, w, h = det.bbox
            cv2.rectangle(image, (x, y), (x + w, y + h), GREEN, 2)
        frame_centre = tuple(int(round(v)) for v in camera.centre)
        cv2.line(image, frame_centre, centre, YELLOW, 1, cv2.LINE_AA)
        cv2.circle(image, centre, 3, RED, -1, cv2.LINE_AA)     # on top of the line

        ex, ey = camera.pixel_error(det.cx, det.cy)
        yaw, pitch = camera.angle_error(det.cx, det.cy)
        lines += [
            f"pos  ({det.cx:5.1f}, {det.cy:5.1f}) px   conf {det.confidence:.2f}",
            f"err  x {ex:+6.1f} px {yaw:+5.1f} deg   y {ey:+6.1f} px {pitch:+5.1f} deg",
        ]
    else:
        lines.append("NO TARGET")

    timing = []
    if fps is not None:
        timing.append(f"{fps:4.1f} FPS")
    timing.append(f"detect {result.elapsed_ms:4.1f} ms")
    lines.append("   ".join(timing))
    lines += extra_lines or []

    for i, text in enumerate(lines):
        colour = RED if text == "NO TARGET" else WHITE
        put_text(image, text, (10, 22 + 20 * i), colour)
    return image


def mask_inset(image: np.ndarray, mask: np.ndarray, scale: float = 0.25) -> np.ndarray:
    """Paste a small copy of the detection mask into the bottom-right corner.

    ``mask`` is a binary image, or a BGR debug image from detectors that draw one.
    """
    h, w = image.shape[:2]
    small = cv2.resize(mask, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_NEAREST)
    if small.ndim == 2:
        small = cv2.cvtColor(small, cv2.COLOR_GRAY2BGR)
    sh, sw = small.shape[:2]
    out = image.copy()
    out[h - sh - 10:h - 10, w - sw - 10:w - 10] = small
    cv2.rectangle(out, (w - sw - 11, h - sh - 11), (w - 10, h - 10), WHITE, 1)
    return out
