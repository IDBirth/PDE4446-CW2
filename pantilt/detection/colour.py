"""Colour-blob detector, used for Object A (the orange ping-pong ball).

Why colour: the ball is a single colour and, being a sphere, looks the same
from every side, so its colour and outline do not change as it rotates.
Colour thresholding takes about a millisecond per 640x480 frame, leaving
almost the whole frame time for filtering and control, and every step is
easy to tune and explain. The same detector serves any single-colour
object through its ColourProfile (a tennis-ball profile is also provided).

The main risk is skin: the ball is held in a hand, and skin is close to it in
colour. On the C270 the ball is a pale yellow-orange (hue 17-20), so hue
removes most skin, and the saturation and value floors remove the skin
highlights and shadows that reach the ball's hue (measurements in the
README). The roundness check does not catch a hand that gets through: it
merges with the ball into a blob that is still round enough, so the colour
range itself has to exclude skin.

Pipeline for each frame:

1. Gaussian blur, to suppress sensor noise before thresholding.
2. Convert BGR to HSV and keep pixels inside the hue/saturation/value range.
   Hue separates the colour from brightness, so shading on the ball matters
   less than it would in RGB.
3. Morphological opening (removes isolated specks), then closing (fills the
   printed logo, a tennis ball's seam and specular highlights, so the ball is
   one blob).
4. Find the outer contours and keep those that are big enough, not too big,
   and round enough: circularity = 4*pi*area / perimeter^2 is 1.0 for a
   circle and much lower for elongated or ragged shapes.
5. Score the survivors by area x circularity and return the best one, with
   its centroid (from image moments) and its enclosing circle.
"""

from __future__ import annotations

import math
import time

import cv2
import numpy as np

from pantilt.config import ColourProfile
from pantilt.detection.base import Detection, DetectionResult


def suggest_hsv_range(
    hsv_pixels: np.ndarray,
    hue_margin: int = 4,
    sat_margin: int = 40,
    val_margin: int = 60,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Suggest an HSV threshold range from pixels sampled on the object.

    Used by the detection viewer's click-to-sample. The hue range covers the
    5th-95th percentile of the samples plus ``hue_margin``. Saturation and
    value run from the 5th percentile minus a margin up to 255, because more
    saturated or brighter pixels of the same hue are still the object (the
    margins cover the darker, shaded side that a small sample may miss).

    Hue is circular: if the samples straddle 0/179 (red), the returned
    hue_low is greater than hue_high, which the detector treats as a range
    that wraps around.

    Args:
        hsv_pixels: array of shape (..., 3) in OpenCV HSV units.
    Returns:
        (hsv_low, hsv_high) as integer triples.
    """
    pixels = np.asarray(hsv_pixels).reshape(-1, 3).astype(float)
    hue, sat, val = pixels[:, 0], pixels[:, 1], pixels[:, 2]

    # Measure the hue spread both as-is and rotated by half the circle; the
    # smaller spread is the true one (rotation removes a wrap at 0/179).
    def spread(h):
        return np.percentile(h, 95) - np.percentile(h, 5)

    rotated = (hue + 90) % 180
    shift = 90 if spread(rotated) < spread(hue) else 0
    h = (hue + shift) % 180
    h_lo = (np.percentile(h, 5) - hue_margin - shift) % 180
    h_hi = (np.percentile(h, 95) + hue_margin - shift) % 180

    s_lo = max(0.0, np.percentile(sat, 5) - sat_margin)
    v_lo = max(0.0, np.percentile(val, 5) - val_margin)
    h_lo, h_hi = int(round(h_lo)) % 180, int(round(h_hi)) % 180    # keep within 0..179
    return (h_lo, int(round(s_lo)), int(round(v_lo))), (h_hi, 255, 255)


class ColourBlobDetector:
    """Find the roundest, largest blob of one colour."""

    def __init__(self, profile: ColourProfile) -> None:
        self.profile = profile

    def threshold(self, frame_bgr: np.ndarray) -> np.ndarray:
        """Return the cleaned binary mask (255 = object colour)."""
        p = self.profile
        image = frame_bgr
        if p.blur_ksize and p.blur_ksize > 1:
            k = p.blur_ksize | 1                       # kernel size must be odd
            image = cv2.GaussianBlur(image, (k, k), 0)
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)

        (h_lo, s_lo, v_lo), (h_hi, s_hi, v_hi) = p.hsv_low, p.hsv_high
        if h_lo <= h_hi:
            mask = cv2.inRange(hsv, (h_lo, s_lo, v_lo), (h_hi, s_hi, v_hi))
        else:
            # Hue range wraps past 179 back to 0 (e.g. red: 170..10).
            mask = cv2.bitwise_or(
                cv2.inRange(hsv, (h_lo, s_lo, v_lo), (179, s_hi, v_hi)),
                cv2.inRange(hsv, (0, s_lo, v_lo), (h_hi, s_hi, v_hi)),
            )

        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        if p.open_iters:
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=p.open_iters)
        if p.close_iters:
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=p.close_iters)
        return mask

    def detect(self, frame_bgr: np.ndarray) -> DetectionResult:
        """Detect the object in one BGR frame."""
        start = time.perf_counter()
        p = self.profile
        mask = self.threshold(frame_bgr)
        max_area = p.max_area_frac * frame_bgr.shape[0] * frame_bgr.shape[1]

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        candidates: list[Detection] = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < p.min_area_px or area > max_area:
                continue
            perimeter = cv2.arcLength(contour, closed=True)
            if perimeter <= 0:
                continue
            circularity = min(1.0, 4.0 * math.pi * area / perimeter ** 2)
            if circularity < p.min_circularity:
                continue
            moments = cv2.moments(contour)
            cx = moments["m10"] / moments["m00"]
            cy = moments["m01"] / moments["m00"]
            (_, _), radius = cv2.minEnclosingCircle(contour)
            candidates.append(Detection(
                cx=cx, cy=cy,
                bbox=tuple(int(v) for v in cv2.boundingRect(contour)),
                area=area,
                confidence=circularity,
                radius=radius,
                label=p.label,
            ))

        candidates.sort(key=lambda d: d.area * d.confidence, reverse=True)
        return DetectionResult(
            best=candidates[0] if candidates else None,
            candidates=candidates,
            mask=mask,
            elapsed_ms=(time.perf_counter() - start) * 1000.0,
        )
