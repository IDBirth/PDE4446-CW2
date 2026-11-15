"""Tests for the pattern-ball detector (Object B, the football-pattern stress ball).

Synthetic scenes drawn from the recordings: the ball near, far, over-exposed
and held in the fingers, and the things that fooled earlier versions: cables
on a white desk, a single dark spot ringed by white (an eye, a printed logo),
and a black phone.
"""

import cv2
import numpy as np
import pytest

from pantilt.config import PatternProfile, load_config
from pantilt.detection import (
    ColourBlobDetector,
    PatternBallDetector,
    make_detector,
)
from pantilt.detection.pattern import ransac_circle
from tests.scenes import SKIN_TAN_BGR, draw_football, make_background


def detector(**changes):
    settings = {**load_config(tuned_path=None)["objects"]["stress_ball"], **changes}
    return PatternBallDetector(PatternProfile.from_dict(settings))


def grey(seed=0):
    return make_background(seed=seed, clutter=False)


# --------------------------------------------------------------------------
# Finding the ball
# --------------------------------------------------------------------------

@pytest.mark.parametrize("radius", [60, 30, 16])
def test_finds_ball_centre_and_size(radius):
    image = draw_football(grey(), (300, 220), radius)
    best = detector().detect(image).best
    assert best is not None
    assert best.cx == pytest.approx(300, abs=max(2, 0.06 * radius))
    assert best.cy == pytest.approx(220, abs=max(2, 0.06 * radius))
    assert best.radius == pytest.approx(radius, rel=0.15)


def test_over_exposed_near_ball_with_grey_patches():
    # Measured on a near ball: the white clips at 255 and the patches only
    # fall to about 100, above any fixed "black" level.
    image = draw_football(grey(1), (320, 240), 55, white_v=255, patch_v=105)
    best = detector().detect(image).best
    assert best is not None
    assert (best.cx, best.cy) == pytest.approx((320, 240), abs=4)


def test_ball_held_in_the_fingers():
    image = grey(2)
    draw_football(image, (320, 230), 45)
    for dx in (-25, 20):                                    # two fingertips over the lower edge
        cv2.ellipse(image, (320 + dx, 285), (13, 32), 0, 0, 360, SKIN_TAN_BGR, -1)
    best = detector().detect(image).best
    assert best is not None
    assert (best.cx, best.cy) == pytest.approx((320, 230), abs=5)


def test_rim_agreement_threshold_is_applied():
    # No fit can have more than all its rim points on the circle, so a
    # threshold above 1 must reject even a clean ball.
    image = draw_football(grey(2), (320, 230), 45)
    assert detector().detect(image).best is not None
    assert detector(min_inliers=1.01).detect(image).best is None


def test_runs_well_inside_the_frame_time():
    image = draw_football(grey(3), (300, 220), 40)
    det = detector()
    times = [det.detect(image).elapsed_ms for _ in range(10)]
    assert np.median(times) < 25                            # a frame is 33 ms at 30 fps


# --------------------------------------------------------------------------
# Not finding things that are not the ball
# --------------------------------------------------------------------------

def test_plain_background_gives_nothing():
    assert detector().detect(grey(4)).best is None


def test_black_cables_on_a_white_desk_are_not_a_ball():
    image = np.full((480, 640, 3), 225, np.uint8)
    rng = np.random.default_rng(5)
    for _ in range(12):                                     # loops of black cable
        pts = rng.integers([0, 0], [640, 480], size=(6, 2)).astype(np.int32)
        cv2.polylines(image, [pts], False, (20, 20, 20), int(rng.integers(3, 7)), cv2.LINE_AA)
    assert detector().detect(image).best is None


@pytest.mark.parametrize("what", ["eye", "logo"])
def test_a_single_dark_spot_ringed_by_white_is_not_a_ball(what):
    # An eye (dark pupil in the white of the eye) or a printed logo on a
    # pale ball: one patch, so no group.
    image = grey(6)
    if what == "eye":
        cv2.ellipse(image, (320, 240), (40, 18), 0, 0, 360, (235, 235, 235), -1)
        cv2.circle(image, (320, 240), 10, (25, 25, 25), -1)
    else:
        cv2.circle(image, (320, 240), 45, (235, 235, 235), -1)
        cv2.rectangle(image, (305, 232), (335, 246), (30, 30, 30), -1)
    assert detector().detect(image).best is None


def test_black_phone_is_not_a_ball():
    image = grey(7)
    cv2.rectangle(image, (250, 120), (390, 400), (25, 25, 25), -1)
    for y in (150, 185, 220):                                # camera lenses with bright rims
        cv2.circle(image, (285, y), 13, (200, 200, 200), 2)
    assert detector().detect(image).best is None


def test_orange_logo_ball_is_not_a_ball():
    # The ping-pong ball's dark logo sits on orange, not white.
    image = grey(8)
    cv2.circle(image, (320, 240), 45, (103, 162, 201), -1)
    cv2.rectangle(image, (300, 230), (318, 244), (30, 30, 30), -1)
    cv2.rectangle(image, (325, 230), (343, 244), (30, 30, 30), -1)
    assert detector().detect(image).best is None


@pytest.mark.parametrize("size", [(140, 100), (280, 200)], ids=["label", "page"])
def test_dark_spots_on_a_white_rectangle_are_not_a_ball(size):
    # Pentagon-like spots ringed by white, but the white is a rectangle (a
    # label, a page): its edges and the spots' edges do not lie on one circle.
    image = grey(12)
    w, h = size
    cv2.rectangle(image, (315 - w // 2, 250 - h // 2), (315 + w // 2, 250 + h // 2),
                  (232, 232, 232), -1)
    for c in ((300, 230), (330, 250), (310, 270)):
        cv2.circle(image, c, 9, (25, 25, 25), -1)
    assert detector().detect(image).best is None


def test_white_disc_with_black_dashes_is_not_a_ball():
    # Printed text on a white mug or a lid: dashes are lines, not patches.
    image = grey(13)
    cv2.circle(image, (320, 240), 50, (232, 232, 232), -1)
    for y in (220, 240, 260):
        cv2.line(image, (300, y), (340, y), (25, 25, 25), 4)
    assert detector().detect(image).best is None


# Rim points found on a white 140x100 px label with three dark spots on it:
# they lie on a rectangle, not a circle.
LABEL_RIM = np.array([
    [386, 250], [386, 263], [386, 276], [386, 292], [374, 301], [356, 301], [343, 301],
    [332, 301], [322, 301], [313, 301], [304, 301], [295, 301], [284, 301], [271, 301],
    [253, 301], [244, 290], [244, 275], [244, 262], [244, 250], [244, 238], [244, 225],
    [244, 210], [253, 199], [271, 199], [284, 199], [295, 199], [304, 199], [313, 199],
    [322, 199], [332, 199], [343, 199], [356, 199], [374, 199], [386, 208], [386, 224],
    [386, 237]], float)


def test_circle_fit_measures_agreement_on_the_final_circle():
    # Before the fix, three nearly collinear points gave a huge circle whose
    # tolerance let every point "agree", and the refitted circle was then
    # reported with that share: 1.0 for the label.
    for seed in range(5):
        fit = ransac_circle(LABEL_RIM, np.random.default_rng(seed), max_r=91)
        assert fit is None or fit[3] < 0.65
    angles = np.linspace(0, 2 * np.pi, 36, endpoint=False)
    ring = np.stack([300 + 60 * np.cos(angles), 240 + 60 * np.sin(angles)], axis=1)
    cx, cy, r, share, _ = ransac_circle(ring, np.random.default_rng(0), max_r=90)
    assert (cx, cy, r) == pytest.approx((300, 240, 60), abs=0.5) and share == 1.0


# --------------------------------------------------------------------------
# The patch stage on its own
# --------------------------------------------------------------------------

def patches_in(image):
    hsv = cv2.cvtColor(cv2.GaussianBlur(image, (3, 3), 0), cv2.COLOR_BGR2HSV)
    return detector().find_patches(hsv[..., 2], hsv[..., 1])[0]


def test_a_patch_needs_a_colourless_ring():
    white, orange = grey(14), grey(14)
    cv2.circle(white, (320, 240), 40, (232, 232, 232), -1)
    cv2.circle(orange, (320, 240), 40, (103, 162, 201), -1)          # the ping-pong ball's colour
    for image in (white, orange):
        cv2.circle(image, (320, 240), 8, (25, 25, 25), -1)
    assert len(patches_in(white)) == 1
    assert patches_in(orange) == []


def test_a_ragged_blob_is_not_a_patch():
    image = grey(15)
    cv2.circle(image, (320, 240), 50, (232, 232, 232), -1)
    star = np.array([(320 + (22 if k % 2 == 0 else 6) * np.cos(k * np.pi / 6),
                      240 + (22 if k % 2 == 0 else 6) * np.sin(k * np.pi / 6))
                     for k in range(12)], np.int32)
    cv2.fillPoly(image, [star], (25, 25, 25))
    assert patches_in(image) == []


# --------------------------------------------------------------------------
# Memory: one patch near the last position is enough for a few frames
# --------------------------------------------------------------------------

def single_patch_ball(centre, seed):
    """A ball where only the middle pentagon shows (the rest blurred away)."""
    return draw_football(grey(seed), centre, 30, outer=False)


def test_alone_a_single_patch_is_not_a_ball():
    assert detector().detect(single_patch_ball((300, 240), 9)).best is None


def test_memory_holds_a_single_patch_then_lets_go():
    det = detector(hold_frames=4)
    assert det.detect(draw_football(grey(10), (300, 240), 30)).best is not None
    found = [det.detect(single_patch_ball((300 + 4 * k, 240), 11 + k)).best is not None
             for k in range(1, 8)]
    # Held detections do not restart the count, so it lets go after 4.
    assert found == [True] * 4 + [False] * 3


def lone_patch_on_white(centre, seed):
    """One pentagon on a large white area: no rim, so no outline can be fitted."""
    image = grey(seed)
    cv2.rectangle(image, (100, 60), (540, 420), (230, 230, 230), -1)
    cx, cy = centre
    pts = np.array([(cx + 7 * np.cos(k * 2 * np.pi / 5), cy + 7 * np.sin(k * 2 * np.pi / 5))
                    for k in range(5)], np.int32)
    cv2.fillPoly(image, [pts], (25, 25, 25))
    return image


def test_memory_reports_a_far_ball_at_its_patch_but_not_a_near_one():
    # A far, small ball (radius 10): a lone patch is close to its centre,
    # so it is reported there with the last size.
    det = detector()
    assert det.detect(draw_football(grey(30), (320, 240), 10)).best is not None
    held = det.detect(lone_patch_on_white((322, 240), 31)).best
    assert held is not None and held.radius == pytest.approx(10, rel=0.2)
    # A near, big ball (radius 50): a lone patch may sit by the edge, so no
    # circle is placed on it.
    det = detector()
    assert det.detect(draw_football(grey(32), (320, 240), 50)).best is not None
    assert det.detect(lone_patch_on_white((355, 270), 33)).best is None


def test_memory_does_not_reach_a_distant_patch():
    det = detector()
    det.detect(draw_football(grey(20), (150, 150), 30))
    assert det.detect(single_patch_ball((480, 360), 21)).best is None


def test_reset_forgets():
    det = detector()
    det.detect(draw_football(grey(22), (300, 240), 30))
    det.reset()
    assert det.detect(single_patch_ball((302, 240), 23)).best is None


# --------------------------------------------------------------------------
# Settings and the detector registry
# --------------------------------------------------------------------------

def test_config_chooses_the_detector():
    objects = load_config(tuned_path=None)["objects"]
    profile, det = make_detector(objects["stress_ball"])
    assert isinstance(det, PatternBallDetector) and profile.label.startswith("B:")
    _, det = make_detector(objects["ping_pong_ball"])
    assert isinstance(det, ColourBlobDetector)
    with pytest.raises(ValueError, match="unknown detector"):
        make_detector({"detector": "magic"})


def test_unknown_settings_are_rejected():
    with pytest.raises(ValueError):
        PatternProfile.from_dict({"detector": "pattern", "min_patchs": 3})


def test_debug_view_matches_the_frame():
    image = draw_football(grey(24), (300, 220), 35)
    result = detector().detect(image)
    assert result.mask.shape == image.shape
    # The middle pentagon (centred at about (302, 218)) is an accepted patch: red.
    assert tuple(result.mask[218, 302]) == (0, 0, 255)
