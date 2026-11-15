"""Tests for the colour-blob detector on synthetic scenes.

The general tests run for both colour profiles in config/default.yaml: the
orange ping-pong ball (Object A) and the alternative tennis ball.
"""

import math
import statistics

import cv2
import pytest

from pantilt.config import ColourProfile, load_config
from pantilt.detection import ColourBlobDetector
from tests.scenes import (
    PING_PONG_BGR,
    SKIN_DARK_BGR,
    SKIN_MEDIUM_BGR,
    SKIN_TAN_BGR,
    TENNIS_BGR,
    draw_ball,
    draw_hand,
    make_background,
)

# profile name -> (ball colour, how the ball is marked)
PROFILES = {
    "ping_pong_ball": (PING_PONG_BGR, dict(seam=False, logo=True)),
    "tennis_ball": (TENNIS_BGR, dict(seam=True, logo=False)),
}


def load_detector(name):
    profile = ColourProfile.from_dict(load_config(tuned_path=None)["objects"][name])
    return ColourBlobDetector(profile)


@pytest.fixture(params=list(PROFILES))
def case(request):
    """(detector, function drawing that profile's ball, colour) for each profile."""
    colour, marks = PROFILES[request.param]

    def ball(image, centre, radius, **kwargs):
        return draw_ball(image, centre, radius, colour=colour, **{**marks, **kwargs})

    return load_detector(request.param), ball, colour


@pytest.fixture
def ping_pong():
    return load_detector("ping_pong_ball")


# ----------------------------------------------------------- both profiles
def test_finds_ball_centre_and_size(case, background):
    detector, ball, _ = case
    result = detector.detect(ball(background, (400, 200), 40))
    assert result.best is not None
    assert result.best.cx == pytest.approx(400, abs=1.5)
    assert result.best.cy == pytest.approx(200, abs=1.5)
    assert result.best.radius == pytest.approx(40, abs=2.5)


def test_no_ball_means_no_detection(case, background):
    detector, _, _ = case
    result = detector.detect(background)
    assert result.best is None
    assert result.candidates == []


def test_markings_and_highlight_do_not_split_the_ball(case, background):
    detector, ball, _ = case
    result = detector.detect(ball(background, (320, 240), 50))
    assert len(result.candidates) == 1
    assert result.best.area == pytest.approx(math.pi * 50 ** 2, rel=0.1)


def test_elongated_object_of_same_colour_is_rejected(case, background):
    detector, _, colour = case
    cv2.rectangle(background, (100, 100), (260, 125), colour, -1)      # 160 x 25 bar
    assert detector.detect(background).best is None


def test_ball_is_chosen_over_same_colour_bar(case, background):
    detector, ball, colour = case
    cv2.rectangle(background, (100, 100), (260, 125), colour, -1)
    result = detector.detect(ball(background, (450, 300), 30))
    assert result.best.cx == pytest.approx(450, abs=1.5)


def test_small_specks_are_ignored(case, background):
    detector, _, colour = case
    for x in range(50, 600, 60):
        cv2.circle(background, (x, 450), 3, colour, -1)
    assert detector.detect(background).best is None


def test_larger_of_two_balls_is_best(case, background):
    detector, ball, _ = case
    image = ball(background, (150, 150), 20)
    image = ball(image, (450, 300), 45)
    result = detector.detect(image)
    assert len(result.candidates) == 2
    assert result.best.cx == pytest.approx(450, abs=1.5)


def test_ball_partly_out_of_frame_is_still_found(case, background):
    detector, ball, _ = case
    result = detector.detect(ball(background, (630, 240), 40))   # 3/4 off the right edge
    assert result.best is not None
    assert result.best.cx > 600


def test_mask_marks_the_ball(case, background):
    detector, ball, _ = case
    image = ball(background, (320, 240), 40)
    mask = detector.detect(image).mask
    assert mask.shape == image.shape[:2]
    assert mask[250, 300] == 255                   # inside the ball
    assert mask[20, 20] == 0


def test_runs_well_inside_the_frame_time(case, background):
    detector, ball, _ = case
    image = ball(background, (320, 240), 40)
    times = [detector.detect(image).elapsed_ms for _ in range(30)]
    assert statistics.median(times) < 20.0         # 33 ms per frame at 30 FPS


# ------------------------------------------------- orange ping-pong ball only
def test_small_distant_ball_is_found(ping_pong, background):
    # 40 mm ball about 2.5 m from the C270: roughly 12 px across.
    result = ping_pong.detect(draw_ball(background, (300, 200), 6, logo=False))
    assert result.best is not None
    assert result.best.cx == pytest.approx(300, abs=1.5)


@pytest.mark.parametrize("skin", [SKIN_MEDIUM_BGR, SKIN_TAN_BGR, SKIN_DARK_BGR],
                         ids=["medium", "tan", "dark"])
def test_hand_holding_the_ball_is_not_detected(ping_pong, background, skin):
    # Skin has the same hue as the orange ball. Saturation excludes medium and
    # tan skin; the value floor excludes dark skin, whose saturation is close
    # to the ball's. If the hand got through it would merge with the ball and
    # pull the centre about 30 px towards the palm.
    image = draw_ball(background, (320, 220), 30)
    image = draw_hand(image, (320, 220), 30, colour=skin)
    image = draw_ball(image, (320, 220), 30)       # ball in front of the fingers
    result = ping_pong.detect(image)
    assert len(result.candidates) == 1
    assert result.best.cx == pytest.approx(320, abs=2.0)
    assert result.best.cy == pytest.approx(220, abs=2.0)


def test_skin_and_red_clutter_are_not_detected(ping_pong, background):
    # The background has a skin-tone disc and a red box: both near-misses.
    assert ping_pong.detect(background).best is None


# --------------------------------------------------------- other profiles
def test_hue_range_can_wrap_for_red_objects():
    # Plain background: the clutter's red box and skin-tone disc are red too.
    profile = ColourProfile(hsv_low=(170, 120, 70), hsv_high=(10, 255, 255),
                            min_circularity=0.6)
    image = draw_ball(make_background(clutter=False), (300, 250), 35,
                      colour=(20, 20, 220), logo=False)
    result = ColourBlobDetector(profile).detect(image)
    assert result.best is not None
    assert result.best.cx == pytest.approx(300, abs=1.5)
