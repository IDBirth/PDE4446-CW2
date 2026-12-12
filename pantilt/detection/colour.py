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

    # Measure the hue spread both as-is and rotated by half the circle; the smaller spread is the true one (rotation removes a wrap at 0/179).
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


KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))

# Local leniency: a lenient blob that covers more than this fraction of the
# ring just inside the edge of its local area has leaked into something else.
LEAK_FRACTION = 0.15
# Growth is used only if the grown blob fills its enclosing circle at least
# as well as the strict blob, less this tolerance. Recovering a ball's washed
# out part makes the blob more of a full disc; taking in a finger or a patch
# of white desk bulges it and it fills less.
FILL_TOLERANCE = 0.02


def fill_ratio(detection: Detection) -> float:
    """Area over the area of the enclosing circle: near 1 for a full disc."""
    return detection.area / (math.pi * max(detection.radius or 0.0, 1e-6) ** 2)


# Extra radius for the hold search: about how far a hand-moved ball travels
# in one frame at 1 m. Fixed, not growing with each missed frame, so the hold
# search cannot reach out to other objects of a similar colour.
HOLD_SPEED_PX = 30


def in_hsv_range(hsv: np.ndarray, low, high) -> np.ndarray:
    """inRange that treats a hue window with low > high as wrapping past 179."""
    (h_lo, s_lo, v_lo), (h_hi, s_hi, v_hi) = low, high
    if h_lo <= h_hi:
        return cv2.inRange(hsv, (h_lo, s_lo, v_lo), (h_hi, s_hi, v_hi))
    return cv2.bitwise_or(cv2.inRange(hsv, (h_lo, s_lo, v_lo), (179, s_hi, v_hi)),
                          cv2.inRange(hsv, (0, s_lo, v_lo), (h_hi, s_hi, v_hi)))


def lenient_range(profile: ColourProfile) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """The wider range used next to a detected object."""
    (h_lo, s_lo, v_lo), (h_hi, s_hi, v_hi) = profile.hsv_low, profile.hsv_high
    m = profile.local_hue_margin
    width = (h_hi - h_lo) % 180
    if width + 2 * m >= 179:
        h_lo, h_hi = 0, 179                          # the whole hue circle
    else:
        h_lo, h_hi = (h_lo - m) % 180, (h_hi + m) % 180
    return ((h_lo, min(s_lo, profile.local_min_sat), min(v_lo, profile.local_min_val)),
            (h_hi, s_hi, v_hi))


def lenient_mask(hsv: np.ndarray, profile: ColourProfile) -> np.ndarray:
    """Pixels the lenient range accepts: paler or darker, or over-exposed."""
    low, high = lenient_range(profile)
    coloured = in_hsv_range(hsv, low, high)
    bright = cv2.inRange(hsv, (0, profile.local_bright_min_sat, profile.local_bright_val),
                         (179, 255, 255))
    return cv2.bitwise_or(coloured, bright)


class ColourBlobDetector:
    """Find the roundest, largest blob of one colour.

    With ``profile.local_leniency`` the detector also applies two-level
    (hysteresis) thresholding, like the weak and strong edges in Canny edge
    detection:

    * The strict range (``hsv_low``/``hsv_high``) finds seed blobs anywhere.
      A seed does not have to be round: a strip of a ball's rim is enough.
    * Inside a disc around each seed (``local_radius_scale`` times the
      seed's enclosing radius), lenient pixels are also accepted: paler or
      darker ones (the hue window widened by ``local_hue_margin``, floors
      lowered to ``local_min_sat`` and ``local_min_val``) and over-exposed
      ones (at least ``local_bright_val`` bright with a trace of colour, any
      hue). This recovers the parts of the ball the light has changed, such
      as the almost white centre of a near ball, while the rest of the frame
      still needs the strict range.
    * If the lenient growth reaches the edge of its disc it has met something
      else, such as a finger, so it is discarded. It is also discarded unless
      it fills its enclosing circle at least as well as the strict blob alone
      (:func:`fill_ratio`): recovering the washed-out part of a ball makes a
      fuller disc, while taking in a finger or a patch of white desk bulges
      it. So growth can rescue a partial ball but never spoil a good one.
    * For ``hold_frames`` frames after a detection seeded by the strict
      range, the lenient range is also tried around the last position, in
      case the strict seed is missing. Detections made this way do not
      restart the count, so a lenient-only track ends after ``hold_frames``
      frames and cannot follow something else of a similar colour for long.

    The grown blob then faces the same size and roundness checks as any other.
    The detector keeps the last detection between calls; call :meth:`reset`
    when switching to an unrelated video.
    """

    def __init__(self, profile: ColourProfile) -> None:
        self.profile = profile
        self.reset()

    def reset(self) -> None:
        self._last: Detection | None = None     # last detection, seeded or held
        self._since_seed = 0                    # frames since a strict-seeded one

    def _hsv(self, frame_bgr: np.ndarray) -> np.ndarray:
        k = self.profile.blur_ksize
        image = cv2.GaussianBlur(frame_bgr, (k | 1, k | 1), 0) if k and k > 1 else frame_bgr
        return cv2.cvtColor(image, cv2.COLOR_BGR2HSV)

    def _clean(self, mask: np.ndarray) -> np.ndarray:
        p = self.profile
        if p.open_iters:
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, KERNEL, iterations=p.open_iters)
        if p.close_iters:
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, KERNEL, iterations=p.close_iters)
        return mask

    def threshold(self, frame_bgr: np.ndarray) -> np.ndarray:
        """Return the cleaned binary mask of the strict range (255 = object colour)."""
        p = self.profile
        return self._clean(in_hsv_range(self._hsv(frame_bgr), p.hsv_low, p.hsv_high))

    def _grow(self, hsv: np.ndarray, strict: np.ndarray, centre, radius: float,
              seed: np.ndarray | None) -> np.ndarray | None:
        """Lenient growth inside one disc; None if it leaks to the disc's edge.

        Returns a full-frame mask of the grown blob (the component touching the
        seed, or nearest the centre when there is no seed).
        """
        h, w = strict.shape
        cx, cy = centre
        r = int(math.ceil(radius))
        x0, y0 = max(0, int(cx) - r - 1), max(0, int(cy) - r - 1)
        x1, y1 = min(w, int(cx) + r + 2), min(h, int(cy) + r + 2)
        if x1 <= x0 or y1 <= y0:
            return None
        disc = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.circle(disc, (int(round(cx)) - x0, int(round(cy)) - y0), r, 255, -1)
        local = cv2.bitwise_and(lenient_mask(hsv[y0:y1, x0:x1], self.profile), disc)
        local = cv2.bitwise_or(self._clean(local), cv2.bitwise_and(strict[y0:y1, x0:x1], disc))

        count, labels = cv2.connectedComponents(local)
        if count <= 1:
            return None
        if seed is not None:
            ids = np.unique(labels[seed[y0:y1, x0:x1] > 0])
            ids = ids[ids > 0]
            if len(ids) == 0:
                return None
            blob = np.isin(labels, ids)
        else:
            ys, xs = np.nonzero(labels)
            nearest = np.argmin((xs + x0 - cx) ** 2 + (ys + y0 - cy) ** 2)
            blob = labels == labels[ys[nearest], xs[nearest]]

        # Leak test: how much of the ring just inside the disc's edge is covered?
        ring = cv2.subtract(disc, cv2.erode(disc, KERNEL, iterations=2)) > 0
        if ring.any() and (blob & ring).sum() > LEAK_FRACTION * ring.sum():
            return None
        out = np.zeros_like(strict)
        out[y0:y1, x0:x1][blob] = 255
        return out

    def _candidate(self, contour: np.ndarray, max_area: float) -> Detection | None:
        p = self.profile
        area = cv2.contourArea(contour)
        if area < p.min_area_px or area > max_area:
            return None
        perimeter = cv2.arcLength(contour, closed=True)
        if perimeter <= 0:
            return None
        circularity = min(1.0, 4.0 * math.pi * area / perimeter ** 2)
        if circularity < p.min_circularity:
            return None
        moments = cv2.moments(contour)
        (_, _), radius = cv2.minEnclosingCircle(contour)
        return Detection(
            cx=moments["m10"] / moments["m00"], cy=moments["m01"] / moments["m00"],
            bbox=tuple(int(v) for v in cv2.boundingRect(contour)),
            area=area, confidence=circularity, radius=radius, label=p.label)

    def _mask_candidate(self, mask: np.ndarray | None, max_area: float) -> Detection | None:
        """The candidate for a single-blob mask, or None."""
        if mask is None:
            return None
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return None
        return self._candidate(max(contours, key=cv2.contourArea), max_area)

    def detect(self, frame_bgr: np.ndarray) -> DetectionResult: # Detect the object in one BGR frame.
        """Detect the object in one BGR frame."""
        start = time.perf_counter()
        p = self.profile
        hsv = self._hsv(frame_bgr)
        strict = self._clean(in_hsv_range(hsv, p.hsv_low, p.hsv_high))
        mask = strict
        max_area = p.max_area_frac * frame_bgr.shape[0] * frame_bgr.shape[1]

        contours, _ = cv2.findContours(strict, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        candidates: list[Detection] = []
        held: Detection | None = None             # found only by the hold search
        if not p.local_leniency:
            candidates = [c for c in (self._candidate(ct, max_area) for ct in contours) if c]
        else:
            mask = strict.copy()
            covered_last = False
            for contour in contours:
                if cv2.contourArea(contour) < max(4, p.min_area_px // 4):
                    continue
                plain = self._candidate(contour, max_area)
                (sx, sy), sr = cv2.minEnclosingCircle(contour)
                seed = np.zeros_like(strict)
                cv2.drawContours(seed, [contour], -1, 255, -1)
                grown_mask = self._grow(hsv, strict, (sx, sy), sr * p.local_radius_scale + 2,
                                        seed)
                grown = self._mask_candidate(grown_mask, max_area)
                # Use the growth only if it is valid and fills its circle at
                # least as well as the strict blob.
                if grown is not None and (plain is None or
                                          fill_ratio(grown) >= fill_ratio(plain) - FILL_TOLERANCE):
                    candidates.append(grown)
                    mask = cv2.bitwise_or(mask, grown_mask)
                elif plain is not None:
                    candidates.append(plain)
                if self._last is not None and math.hypot(
                        self._last.cx - sx, self._last.cy - sy) <= sr * p.local_radius_scale:
                    covered_last = True
            if (self._last is not None and not covered_last
                    and self._since_seed < p.hold_frames):
                radius = (self._last.radius or 10) * p.local_radius_scale + HOLD_SPEED_PX
                grown_mask = self._grow(hsv, strict, (self._last.cx, self._last.cy), radius, None)
                held = self._mask_candidate(grown_mask, max_area)
                if held is not None:
                    candidates.append(held)
                    mask = cv2.bitwise_or(mask, grown_mask)
        candidates.sort(key=lambda d: d.area * d.confidence, reverse=True)
        best = candidates[0] if candidates else None
        if best is not None:
            self._last = best
        if best is not None and best is not held:
            self._since_seed = 0
        else:
            self._since_seed += 1
        return DetectionResult(
            best=best,
            candidates=candidates,
            mask=mask,
            elapsed_ms=(time.perf_counter() - start) * 1000.0,
        )
