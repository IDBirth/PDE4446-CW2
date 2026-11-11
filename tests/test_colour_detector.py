"""Tests for the colour-blob detector on synthetic scenes."""

import math
import statistics

import cv2
import pytest

from pantilt.config import ColourProfile, load_config
from pantilt.detection import ColourBlobDetector
from tests.scenes import draw_ball, make_background


@pytest.fixture
def detector():
    profile = ColourProfile.from_dict(load_config(tuned_path=None)["objects"]["tennis_ball"])
    return ColourBlobDetector(profile)


def test_finds_ball_centre_and_size(detector, background):
    image = draw_ball(background, (400, 200), 40)
    result = detector.detect(image)
    assert result.best is not None
    assert result.best.cx == pytest.approx(400, abs=1.5)
    assert result.best.cy == pytest.approx(200, abs=1.5)
    assert result.best.radius == pytest.approx(40, abs=2.5)


def test_no_ball_means_no_detection(detector, background):
    result = detector.detect(background)
    assert result.best is None
    assert result.candidates == []


def test_seam_and_highlight_do_not_split_the_ball(detector, background):
    image = draw_ball(background, (320, 240), 50)
    result = detector.detect(image)
    assert len(result.candidates) == 1
    assert result.best.area == pytest.approx(math.pi * 50 ** 2, rel=0.1)


def test_elongated_yellow_object_is_rejected(detector, background):
    cv2.rectangle(background, (100, 100), (260, 125), (0, 230, 200), -1)   # 160 x 25 bar
    result = detector.detect(background)
    assert result.best is None


def test_ball_is_chosen_over_yellow_bar(detector, background):
    cv2.rectangle(background, (100, 100), (260, 125), (0, 230, 200), -1)
    image = draw_ball(background, (450, 300), 30)
    result = detector.detect(image)
    assert result.best.cx == pytest.approx(450, abs=1.5)


def test_small_specks_are_ignored(detector, background):
    for x in range(50, 600, 60):
        cv2.circle(background, (x, 450), 3, (0, 230, 200), -1)
    assert detector.detect(background).best is None


def test_larger_of_two_balls_is_best(detector, background):
    image = draw_ball(background, (150, 150), 20, seam=False)
    image = draw_ball(image, (450, 300), 45)
    result = detector.detect(image)
    assert len(result.candidates) == 2
    assert result.best.cx == pytest.approx(450, abs=1.5)


def test_ball_partly_out_of_frame_is_still_found(detector, background):
    image = draw_ball(background, (630, 240), 40)       # three quarters off the right edge
    result = detector.detect(image)
    assert result.best is not None
    assert result.best.cx > 600


def test_hue_range_can_wrap_for_red_objects():
    # Plain background: the clutter's red box and skin-tone disc are red too.
    profile = ColourProfile(hsv_low=(170, 120, 70), hsv_high=(10, 255, 255),
                            min_circularity=0.6)
    image = draw_ball(make_background(clutter=False), (300, 250), 35,
                      colour=(20, 20, 220), seam=False)
    result = ColourBlobDetector(profile).detect(image)
    assert result.best is not None
    assert result.best.cx == pytest.approx(300, abs=1.5)


def test_mask_marks_the_ball(detector, background):
    image = draw_ball(background, (320, 240), 40)
    mask = detector.detect(image).mask
    assert mask.shape == image.shape[:2]
    assert mask[240, 320] == 255
    assert mask[20, 20] == 0


def test_runs_well_inside_the_frame_time(detector, background):
    image = draw_ball(background, (320, 240), 40)
    times = [detector.detect(image).elapsed_ms for _ in range(30)]
    assert statistics.median(times) < 20.0       # 33 ms per frame at 30 FPS
