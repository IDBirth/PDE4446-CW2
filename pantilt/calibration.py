"""Colour calibration: fit an object's HSV range to the current lighting.

How the camera sees the ball depends on the light. The same orange ping-pong
ball measured at hue 18, saturation 123 in one room and at hue 13, saturation
83 in another, which put it among the skin colours of the hand holding it.
On macOS, OpenCV cannot lock the C270's automatic exposure or white balance
(every property set is refused), and correcting the white balance in
software did not bring the two measurements together. So the range is
calibrated in the light the tracker will run in, from two samples:

* object pixels: the object held over a target in the middle of the frame;
* background pixels: everything that will be in view without the object
  (hands, clothes, furniture), which the range must reject.

:func:`fit_hsv_range` chooses the hue window and the saturation and value
floors that keep as many object pixels as possible while letting through at
most a set fraction of background pixels. For each candidate hue window it
scores every pair of floors exactly, using cumulative 2-D histograms of
saturation and value, so the search is exhaustive and takes well under a
second.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

import numpy as np

from pantilt.detection.colour import ColourBlobDetector

# Quality thresholds on the fraction of object pixels the range keeps. The
# detector's morphological closing fills small gaps, so a range keeping 50%
# of the pixels can still find the whole ball, but with less margin.
GOOD_KEPT = 0.80
MARGINAL_KEPT = 0.50

# Below this saturation a pixel is nearly grey (a white highlight, a dark
# printed logo) and its hue is meaningless, so it does not shape the hue window.
MIN_HUE_SATURATION = 40
# The fitted saturation floor never goes below this: under it, hue is too
# unreliable to tell colours apart anywhere in the frame.
MIN_SAT_FLOOR = 30
# Nor the value floor below this: in dark pixels sensor noise makes the
# saturation and hue jump about.
MIN_VAL_FLOOR = 60
# Margins kept above the lowest floors the background allows. The saturation
# margin is small because the frame-level check already guarantees no
# detections on the sampled background, and a near, over-exposed ball's
# most saturated part (its rim, S ~51) can sit just above the floor.
SAT_MARGIN = 5
VAL_MARGIN = 20


@dataclass(frozen=True)
class Fit:
    """The result of a calibration fit."""

    hsv_low: tuple[int, int, int]
    hsv_high: tuple[int, int, int]
    object_kept: float          # fraction of object pixels inside the range
    background_passed: float    # fraction of background pixels inside the range
    quality: str                # "good", "marginal" or "poor"

    def summary(self) -> str:
        return (f"H {self.hsv_low[0]}-{self.hsv_high[0]}, S >= {self.hsv_low[1]}, "
                f"V >= {self.hsv_low[2]}: keeps {self.object_kept:.1%} of the object, "
                f"passes {self.background_passed:.3%} of the background ({self.quality})")


def in_hue_window(hue: np.ndarray, low: int, high: int) -> np.ndarray:
    """Hue test matching the detector: a window with low > high wraps past 179."""
    if low <= high:
        return (hue >= low) & (hue <= high)
    return (hue >= low) | (hue <= high)


def hue_windows(hue: np.ndarray, margin: int = 2) -> list[tuple[int, int]]:
    """Candidate hue windows around the object's hues, widest first.

    Each window spans a central percentile range of the object's hue plus
    ``margin``. Hue is circular, so if the samples straddle 0/179 (red) the
    windows are measured on hues rotated by half the circle and come back
    with low > high.
    """
    hue = np.asarray(hue, dtype=float)

    def spread(h):
        return np.percentile(h, 95) - np.percentile(h, 5)

    shift = 90 if spread((hue + 90) % 180) < spread(hue) else 0
    shifted = (hue + shift) % 180
    windows = []
    for p_low, p_high in ((0.5, 99.5), (2, 98), (5, 95), (10, 90)):
        low = int(np.floor(np.percentile(shifted, p_low))) - margin - shift
        high = int(np.ceil(np.percentile(shifted, p_high))) + margin - shift
        window = (low % 180, high % 180)
        if window not in windows:
            windows.append(window)
    return windows


def _at_least(sat: np.ndarray, val: np.ndarray) -> np.ndarray:
    """counts[s, v] = number of pixels with saturation >= s and value >= v."""
    flat = np.bincount(sat.astype(np.int64) * 256 + val.astype(np.int64), minlength=256 * 256)
    hist = flat.reshape(256, 256).astype(np.float64)
    return hist[::-1, ::-1].cumsum(axis=0).cumsum(axis=1)[::-1, ::-1]


def fit_hsv_range(object_hsv: np.ndarray, background_hsv: np.ndarray,
                  max_background: float = 0.0005, keep_tolerance: float = 0.02,
                  hue_margin: int = 2) -> Fit:
    """Fit an HSV range that keeps the object and rejects the background.

    Args:
        object_hsv: pixels sampled on the object, shape (..., 3), OpenCV HSV.
        background_hsv: pixels sampled without the object, shape (..., 3).
        max_background: the largest fraction of background pixels the range
            may let through. 0.05% of a 640x480 frame is about 150 pixels,
            scattered, which the detector's opening and size check remove.
        keep_tolerance: object pixels the floors may lose for margin, and
            how close to the best a narrower hue window must come to be
            preferred.
        hue_margin: added to each side of every candidate hue window.

    The floors are set a margin above the lowest floors the background
    allows (``SAT_MARGIN``, ``VAL_MARGIN``), never below ``MIN_SAT_FLOOR``
    and ``MIN_VAL_FLOOR``, and never above the object's own palest and
    darkest 2%. The object sample shows the ball at one distance and in one
    light, so floors fitted tightly to it fail elsewhere: a ball sampled
    close to the light gave V >= 233 and was lost when moved away, and
    floors halfway to the sample still lost the paler ball further off.
    The background, which the range must reject, is what should set them.

    Returns:
        The best range. If no range meets ``max_background`` with at least
        half the object kept, the range letting through the least background
        is returned with quality "poor": the object and the background
        overlap in this light.
    """
    obj = np.asarray(object_hsv).reshape(-1, 3)
    bg = np.asarray(background_hsv).reshape(-1, 3)
    if len(obj) == 0 or len(bg) == 0:
        raise ValueError("need both object and background pixels")
    coloured = obj[obj[:, 1] >= MIN_HUE_SATURATION, 0]
    if len(coloured) < 0.2 * len(obj):
        raise ValueError("the object sample is nearly grey: was the target on the object?")

    fits = []               # (quality rank, object kept, -width, Fit)
    for low_h, high_h in hue_windows(coloured, hue_margin):
        o = obj[in_hue_window(obj[:, 0], low_h, high_h)]
        b = bg[in_hue_window(bg[:, 0], low_h, high_h)]
        kept = _at_least(o[:, 1], o[:, 2]) / len(obj)            # [s_floor, v_floor]
        passed = _at_least(b[:, 1], b[:, 2]) / len(bg)
        allowed = passed <= max_background
        allowed[:MIN_SAT_FLOOR, :] = False
        if allowed.any():
            top = kept[allowed].max()
            # The lowest floors the background allows, keeping the most object.
            ok = allowed & (kept >= top - keep_tolerance)
            s_grid, v_grid = np.nonzero(ok)
            i = int(np.argmin(s_grid + v_grid))
            s_bg, v_bg = int(s_grid[i]), int(v_grid[i])
            # A margin above them, within the minimums, but not above the
            # object's own palest and darkest 2%. (Raising floors only ever
            # removes background, so the result stays allowed.)
            s_obj = int(np.percentile(o[:, 1], 2)) if len(o) else s_bg
            v_obj = int(np.percentile(o[:, 2], 2)) if len(o) else v_bg
            s = max(s_bg, min(max(s_bg + SAT_MARGIN, MIN_SAT_FLOOR), s_obj))
            v = max(v_bg, min(max(v_bg + VAL_MARGIN, MIN_VAL_FLOOR), v_obj))
            quality = ("good" if kept[s, v] >= GOOD_KEPT else
                       "marginal" if kept[s, v] >= MARGINAL_KEPT else "poor")
        else:
            # No floors meet the limit: least background with half the object.
            score = np.where(kept >= MARGINAL_KEPT, passed, np.inf)
            if not np.isfinite(score).any():
                score = passed - kept               # nothing keeps half: best trade
            s, v = (int(x) for x in np.unravel_index(np.argmin(score), score.shape))
            quality = "poor"
        fit = Fit((low_h, s, v), (high_h, 255, 255), float(kept[s, v]),
                  float(passed[s, v]), quality)
        rank = {"good": 2, "marginal": 1, "poor": 0}[quality]
        width = (high_h - low_h) % 180
        fits.append((rank, fit.object_kept, -width, fit))
    # Best quality first; then, among windows within keep_tolerance of the
    # most object kept, the narrowest (a wide window admits colours, such as
    # yellow or green, that the background sample may not have shown).
    top_rank = max(f[0] for f in fits)
    same = [f for f in fits if f[0] == top_rank]
    most = max(f[1] for f in same)
    close = [f for f in same if f[1] >= most - keep_tolerance]
    return max(close, key=lambda f: (f[2], f[1]))[3]


def disc_pixels(image_hsv: np.ndarray, centre: tuple[float, float], radius: float) -> np.ndarray:
    """The pixels of an HSV image inside a disc, as an (N, 3) array."""
    h, w = image_hsv.shape[:2]
    yy, xx = np.ogrid[:h, :w]
    inside = (xx - centre[0]) ** 2 + (yy - centre[1]) ** 2 <= radius ** 2
    return image_hsv[inside]


def subsample(image_hsv: np.ndarray, step: int = 4) -> np.ndarray:
    """Every ``step``-th pixel in each direction, as an (N, 3) array."""
    return image_hsv[::step, ::step].reshape(-1, 3)


# --------------------------------------------------------------------------
# Checking a fit on whole frames
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Check:
    """How a fitted range performs with the full detector on the sampled frames."""

    object_found: int        # object frames where the object was detected
    object_frames: int
    false_detections: int    # background frames (no object) with a detection
    background_frames: int

    def summary(self) -> str:
        found = self.object_found / self.object_frames if self.object_frames else 0.0
        return (f"object found in {self.object_found}/{self.object_frames} frames ({found:.0%}); "
                f"false detections in {self.false_detections}/{self.background_frames} "
                f"frames without it")


def check_fit(profile, object_frames: list[np.ndarray], background_frames: list[np.ndarray],
              target: tuple[float, float] | None = None, target_radius: float = 0.0) -> Check:
    """Run the detector with ``profile`` on the sampled frames.

    With ``target``, an object detection only counts if its centre is within
    ``target_radius`` of it, since the object was held over the target.
    """
    detector = ColourBlobDetector(profile)
    found = 0
    for frame in object_frames:
        best = detector.detect(frame).best
        if best is not None and (target is None or
                                 np.hypot(best.cx - target[0], best.cy - target[1])
                                 <= target_radius):
            found += 1
    # A fresh detector, so its memory of the object (the hold search) does
    # not carry over into the frames without it.
    detector.reset()
    false = sum(detector.detect(frame).best is not None for frame in background_frames)
    return Check(found, len(object_frames), false, len(background_frames))


def calibrate(base_profile, object_hsv: np.ndarray, background_hsv: np.ndarray,
              object_frames: list[np.ndarray], background_frames: list[np.ndarray],
              target: tuple[float, float] | None = None, target_radius: float = 0.0,
              max_background: float = 0.0005, rounds: int = 6):
    """Fit a range, then tighten it until no background frame has a detection.

    A few background pixels inside the range are harmless when scattered,
    but can be detected if they clump into a roundish blob. So after each
    pixel fit the full detector runs on the background frames, and while it
    finds anything the allowed background fraction is cut by a factor of 4
    and the range refitted. Stops when the background frames are clean or
    the fit becomes poor.

    Returns (fit, check, profile) for the last fit tried.
    """
    limit = max_background
    for _ in range(rounds):
        fit = fit_hsv_range(object_hsv, background_hsv, max_background=limit)
        profile = dataclasses.replace(base_profile, hsv_low=fit.hsv_low, hsv_high=fit.hsv_high)
        check = check_fit(profile, object_frames, background_frames, target, target_radius)
        if check.false_detections == 0 or fit.quality == "poor":
            break
        limit /= 4
    return fit, check, profile
