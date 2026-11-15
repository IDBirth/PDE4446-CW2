"""Tests for local leniency in the colour detector (two-level thresholding).

The strict range finds a seed; next to it a lenient range lets in the parts of
the ball the light has changed. Each scene below is drawn from a situation in
the recordings: a near ball whose centre is over-exposed to almost white, a
ball whose lower half is too pale for the strict range, a finger the lenient
range would accept touching the ball, and a ball that fades for a few frames.
"""

import dataclasses

import cv2
import numpy as np
import pytest

from pantilt.config import ColourProfile, load_config
from pantilt.detection.colour import ColourBlobDetector, fill_ratio, lenient_range
from tests.scenes import make_background


def hsv_bgr(h, s, v):
    return tuple(int(c) for c in cv2.cvtColor(np.uint8([[[h, s, v]]]), cv2.COLOR_HSV2BGR)[0, 0])


# The strict range from the near-ball recording (calibrated close to the light).
STRICT = dict(hsv_low=(6, 48, 220), hsv_high=(16, 255, 255))
RIM = hsv_bgr(10, 55, 228)          # measured rim of the near ball: H 10, S 51, V 226
WASHED = hsv_bgr(19, 18, 243)       # measured centre: H 19, S 18, V 243
FADED = hsv_bgr(12, 45, 150)        # passes the lenient range only (V < 220)


def profile(leniency=True, **changes):
    base = ColourProfile.from_dict(load_config(tuned_path=None)["objects"]["ping_pong_ball"])
    return dataclasses.replace(base, local_leniency=leniency, **{**STRICT, **changes})


def near_ball(centre=(320, 240), r=50, seed=0):
    """A near ball: an orange rim, an over-exposed centre that also covers one
    side of the rim, so the strict range sees only a crescent ("C")."""
    image = make_background(seed=seed, clutter=False)
    cv2.circle(image, centre, r, RIM, -1)
    ball = np.zeros(image.shape[:2], np.uint8)
    cv2.circle(ball, centre, r, 255, -1)
    washed = np.zeros_like(ball)
    cv2.circle(washed, (centre[0] - r // 3, centre[1] - r // 4), int(r * 0.85), 255, -1)
    image[(ball > 0) & (washed > 0)] = WASHED          # only within the ball's outline
    return image


def detect(image, leniency=True, **changes):
    return ColourBlobDetector(profile(leniency, **changes)).detect(image).best


# --------------------------------------------------------------------------
# Rescuing a washed-out ball
# --------------------------------------------------------------------------

def test_over_exposed_near_ball_is_found_only_with_leniency():
    image = near_ball()
    strict_only = detect(image, leniency=False)
    assert strict_only is None or np.hypot(strict_only.cx - 320, strict_only.cy - 240) > 10
    best = detect(image)
    assert best is not None
    assert best.cx == pytest.approx(320, abs=3) and best.cy == pytest.approx(240, abs=3)
    assert best.radius == pytest.approx(50, rel=0.1)


def test_pale_half_of_a_ball_is_recovered():
    # Upper half passes the strict range, lower half only the lenient one.
    image = make_background(seed=1, clutter=False)
    cv2.circle(image, (300, 220), 40, FADED, -1)
    cv2.ellipse(image, (300, 220), (40, 40), 0, 180, 360, RIM, -1)
    strict_only = detect(image, leniency=False)
    best = detect(image)
    assert best is not None
    assert best.cy == pytest.approx(220, abs=3)
    assert strict_only is None or abs(strict_only.cy - 220) > abs(best.cy - 220)


def test_lenient_colour_alone_never_starts_a_detection():
    image = make_background(seed=2, clutter=False)
    cv2.circle(image, (320, 240), 45, FADED, -1)          # round, but only lenient
    assert detect(image) is None


# --------------------------------------------------------------------------
# Not spoiling a good detection
# --------------------------------------------------------------------------

@pytest.mark.parametrize("finger", [hsv_bgr(12, 60, 200), hsv_bgr(15, 25, 235)],
                         ids=["skin_in_lenient_hue", "bright_skin"])
def test_finger_touching_the_ball_does_not_pull_the_centre(finger):
    image = make_background(seed=3, clutter=False)
    cv2.ellipse(image, (320 + 45, 240 + 20), (14, 40), -30, 0, 360, finger, -1)   # finger
    cv2.circle(image, (320, 240), 42, RIM, -1)
    best = detect(image)
    assert best is not None
    assert best.cx == pytest.approx(320, abs=2) and best.cy == pytest.approx(240, abs=2)


def test_palm_that_fills_the_local_area_is_a_leak():
    image = make_background(seed=4, clutter=False)
    cv2.rectangle(image, (200, 240), (440, 420), hsv_bgr(12, 60, 200), -1)   # palm below
    cv2.circle(image, (320, 220), 42, RIM, -1)
    best = detect(image)
    assert best is not None
    assert best.cx == pytest.approx(320, abs=2) and best.cy == pytest.approx(220, abs=2)


def test_clean_ball_is_unchanged_by_leniency():
    image = make_background(seed=5, clutter=False)
    cv2.circle(image, (250, 300), 35, RIM, -1)
    with_l, without = detect(image), detect(image, leniency=False)
    assert (with_l.cx, with_l.cy) == pytest.approx((without.cx, without.cy), abs=0.5)


# --------------------------------------------------------------------------
# Holding through a few faded frames, but not for ever
# --------------------------------------------------------------------------

def faded_ball(centre, r=40, seed=0):
    image = make_background(seed=seed, clutter=False)
    cv2.circle(image, centre, r, FADED, -1)
    return image


def strict_ball(centre, r=40, seed=0):
    image = make_background(seed=seed, clutter=False)
    cv2.circle(image, centre, r, RIM, -1)
    return image


def test_hold_follows_a_faded_ball_then_stops():
    detector = ColourBlobDetector(profile(hold_frames=5))
    assert detector.detect(strict_ball((300, 240))).best is not None
    found = []
    for k in range(8):                                  # the ball fades and drifts
        best = detector.detect(faded_ball((300 + 6 * (k + 1), 240), seed=k)).best
        found.append(best is not None)
    # Lenient-only detections do not restart the hold, so it ends after 5.
    assert found == [True] * 5 + [False] * 3


def test_a_strict_detection_restarts_the_hold():
    detector = ColourBlobDetector(profile(hold_frames=2))
    detector.detect(strict_ball((300, 240)))
    assert detector.detect(faded_ball((305, 240))).best is not None
    assert detector.detect(strict_ball((310, 240))).best is not None    # seeded again
    assert detector.detect(faded_ball((315, 240))).best is not None
    assert detector.detect(faded_ball((320, 240))).best is not None


def test_hold_search_does_not_reach_a_distant_object():
    detector = ColourBlobDetector(profile())
    detector.detect(strict_ball((120, 120)))
    for k in range(5):
        assert detector.detect(faded_ball((450, 330), seed=k)).best is None


def test_hold_search_ignores_a_patch_that_fills_its_area():
    # After the ball is lost, a hand in a lenient colour covers the place it
    # was. Clipped to the search disc it would look like a round blob; the
    # leak test sees it reach the disc's edge and rejects it.
    detector = ColourBlobDetector(profile())
    detector.detect(strict_ball((320, 240)))
    image = make_background(seed=9, clutter=False)
    cv2.rectangle(image, (150, 80), (500, 420), FADED, -1)
    assert detector.detect(image).best is None


def test_reset_forgets_the_last_detection():
    detector = ColourBlobDetector(profile())
    detector.detect(strict_ball((300, 240)))
    detector.reset()
    assert detector.detect(faded_ball((305, 240))).best is None


# --------------------------------------------------------------------------
# Helpers and settings
# --------------------------------------------------------------------------

def test_lenient_range_widens_hue_and_lowers_floors():
    low, high = lenient_range(profile())
    assert low == (178, 40, 60) and high == (24, 255, 255)        # 6-8 wraps to 178
    wide = profile(hsv_low=(0, 100, 100), hsv_high=(170, 255, 255))
    assert lenient_range(wide)[0][0] == 0 and lenient_range(wide)[1][0] == 179


def test_fill_ratio_of_a_disc_and_a_crescent():
    from pantilt.detection.base import Detection
    disc = Detection(0, 0, (0, 0, 1, 1), area=np.pi * 400, confidence=1, radius=20)
    crescent = Detection(0, 0, (0, 0, 1, 1), area=np.pi * 400 * 0.4, confidence=1, radius=20)
    assert fill_ratio(disc) == pytest.approx(1.0)
    assert fill_ratio(crescent) == pytest.approx(0.4)


def test_ping_pong_profile_uses_leniency_and_tennis_does_not():
    objects = load_config(tuned_path=None)["objects"]
    assert ColourProfile.from_dict(objects["ping_pong_ball"]).local_leniency
    assert not ColourProfile.from_dict(objects["tennis_ball"]).local_leniency
