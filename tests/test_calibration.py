"""Tests for colour calibration (pantilt.calibration and pantilt.tools.calibrate).

The fitting tests use pixel samples drawn from known distributions, so the
right answer is known. The tool tests use synthetic videos: the ball held over
the target, then hands moving with no ball.
"""

import csv

import cv2
import numpy as np
import pytest
import yaml

from pantilt.calibration import (
    calibrate,
    check_fit,
    disc_pixels,
    fit_hsv_range,
    in_hue_window,
)
from pantilt.config import ColourProfile, load_config
from pantilt.tools import calibrate as calibrate_tool
from pantilt.tools.calibrate import Calibrator, append_log
from tests.scenes import (
    SKIN_HIGHLIGHT_BGR,
    SKIN_MEASURED_BGR,
    SKIN_SHADOW_BGR,
    draw_ball,
    draw_hand,
    make_background,
)

RNG = np.random.default_rng(1)


def pixels(n, h, s, v):
    """n HSV pixels; each of h, s, v is (low, high) for a uniform spread."""
    return np.stack([RNG.uniform(*h, n), RNG.uniform(*s, n), RNG.uniform(*v, n)],
                    axis=1).round().astype(np.uint8)


BALL = pixels(20000, (17, 20), (100, 140), (170, 230))
SKIN = pixels(200000, (5, 19), (25, 95), (60, 200))      # below the ball in saturation
WALL = pixels(200000, (0, 179), (0, 20), (120, 180))


def profile():
    return ColourProfile.from_dict(load_config(tuned_path=None)["objects"]["ping_pong_ball"])


# --------------------------------------------------------------------------
# Fitting
# --------------------------------------------------------------------------

def test_separable_object_and_background_give_a_good_fit():
    fit = fit_hsv_range(BALL, np.concatenate([SKIN, WALL]))
    assert fit.quality == "good"
    assert fit.object_kept >= 0.95
    assert fit.background_passed <= 0.0005
    assert fit.hsv_low[0] <= 17 and fit.hsv_high[0] >= 20      # covers the ball's hues


def test_floors_are_set_by_the_background_not_the_sample():
    # With only a grey wall to reject, the background needs no floors at all,
    # so they sit at the minimums plus margin (S >= 35, V >= 60), well below
    # the ball's own palest and darkest pixels (S ~101, V ~171).
    fit = fit_hsv_range(BALL, WALL)
    assert fit.object_kept >= 0.97
    assert 33 <= fit.hsv_low[1] <= 37
    assert 58 <= fit.hsv_low[2] <= 62


def test_floors_rise_only_as_far_as_the_background_needs():
    # Skin in the ball's hue at S < 95 forces the saturation floor just above it.
    fit = fit_hsv_range(BALL, np.concatenate([SKIN, WALL]))
    assert 95 <= fit.hsv_low[1] <= 101


def test_a_ball_sampled_close_to_the_light_is_still_found_further_away():
    # The real failure: a ball sampled near the light (V 225-255) gave
    # V >= 233, and the same ball further from the light (V ~150) was lost.
    # The scene as measured in that recording: the hand was pinkish (hue
    # ~170) and the wall grey, so nothing in the background shared the ball's
    # hue, and the background did not call for a high floor.
    bright_ball = pixels(20000, (17, 20), (60, 140), (225, 255))
    pink_hand = pixels(100000, (163, 176), (15, 40), (120, 230))
    fit = fit_hsv_range(bright_ball, np.concatenate([pink_hand, WALL]))
    assert fit.hsv_low[2] <= 150
    further = pixels(5000, (17, 20), (60, 140), (150, 200))
    lo, hi = fit.hsv_low, fit.hsv_high
    inside = (in_hue_window(further[:, 0], lo[0], hi[0]) & (further[:, 1] >= lo[1])
              & (further[:, 2] >= lo[2]))
    assert inside.mean() > 0.9


def test_saturation_floor_never_goes_below_30():
    # A pale ball (S 30-60) with nothing of its hue in the background: halfway
    # to the background would give S ~15, where hue no longer means much.
    pale = pixels(20000, (17, 20), (30, 60), (170, 230))
    assert fit_hsv_range(pale, WALL).hsv_low[1] >= 30


def test_the_narrowest_adequate_hue_window_is_chosen():
    # A few stray pixels (compression artefacts) at green hues must not widen
    # the window to take in yellow and green.
    stray = pixels(150, (40, 85), (90, 140), (170, 230))
    fit = fit_hsv_range(np.concatenate([BALL, stray]), WALL)
    assert fit.hsv_high[0] <= 30


def test_object_the_same_colour_as_the_background_is_poor():
    fit = fit_hsv_range(SKIN[:20000], SKIN[20000:])
    assert fit.quality == "poor"


def test_red_object_gets_a_wrapping_hue_window():
    red = pixels(20000, (0, 4), (150, 250), (100, 250))
    red[: len(red) // 2, 0] = 177 + red[: len(red) // 2, 0] % 3          # half at 177-179
    fit = fit_hsv_range(red, WALL)
    assert fit.hsv_low[0] > fit.hsv_high[0]                           # wraps past 179
    assert in_hue_window(np.array([178, 0, 2]), fit.hsv_low[0], fit.hsv_high[0]).all()
    assert fit.quality == "good"


def test_hue_window_test_matches_the_detector():
    assert in_hue_window(np.array([5, 10, 15]), 5, 15).all()
    assert not in_hue_window(np.array([4, 16]), 5, 15).any()
    assert in_hue_window(np.array([175, 179, 0, 3]), 175, 3).all()
    assert not in_hue_window(np.array([90]), 175, 3).any()


def test_fit_needs_both_samples():
    with pytest.raises(ValueError):
        fit_hsv_range(BALL, np.zeros((0, 3)))


def test_grey_highlights_and_logo_do_not_widen_the_hue_window():
    # 10% of the sample is the white highlight and dark logo: hue 0, no saturation.
    grey = pixels(2000, (0, 1), (0, 10), (20, 255))
    fit = fit_hsv_range(np.concatenate([BALL, grey]), WALL)
    assert fit.hsv_low[0] <= fit.hsv_high[0]                     # no wrap past red
    assert fit.hsv_high[0] - fit.hsv_low[0] <= 10


def test_a_grey_object_sample_is_refused():
    with pytest.raises(ValueError, match="nearly grey"):
        fit_hsv_range(WALL[:5000], SKIN)


def test_disc_pixels_takes_only_the_disc():
    image = np.zeros((100, 100, 3), np.uint8)
    cv2.circle(image, (50, 50), 10, (1, 2, 3), -1)
    disc = disc_pixels(image, (50, 50), 8)
    assert len(disc) == pytest.approx(np.pi * 64, rel=0.15)
    assert (disc == (1, 2, 3)).all()


# --------------------------------------------------------------------------
# Checking on frames, and tightening
# --------------------------------------------------------------------------

def ball_frame(seed, centre=(320, 240), radius=40):
    image = make_background(seed=seed, clutter=False)
    return draw_ball(image, centre, radius)


def hand_frame(seed, colour):
    image = make_background(seed=seed, clutter=False)
    x = 150 + 40 * (seed % 8)
    return draw_hand(image, (x, 200), 40, colour=colour)


def hsv(image):
    return cv2.cvtColor(cv2.GaussianBlur(image, (5, 5), 0), cv2.COLOR_BGR2HSV)


def test_tightening_removes_a_blob_the_pixel_fit_lets_through():
    # Background frames hold a small round decoy whose colour lies inside the
    # ball's range, at 0.05% of the pixels: under the first pixel limit, but
    # detected as a blob. Calibration must raise the floors above it.
    ball_frames = [ball_frame(i) for i in range(10)]
    background = []
    for i in range(10):
        image = make_background(seed=100 + i, clutter=False)
        decoy = cv2.cvtColor(np.uint8([[[18, 108, 215]]]), cv2.COLOR_HSV2BGR)[0, 0]
        cv2.circle(image, (100 + 30 * i, 380), 7, tuple(int(c) for c in decoy), -1)
        background.append(image)
    obj = np.concatenate([disc_pixels(hsv(f), (320, 240), 30) for f in ball_frames])
    bg = np.concatenate([hsv(f).reshape(-1, 3) for f in background])

    first = fit_hsv_range(obj, bg)
    loose = ColourProfile(**{**profile().to_dict(), "hsv_low": first.hsv_low,
                             "hsv_high": first.hsv_high})
    assert check_fit(loose, ball_frames, background).false_detections > 0

    fit, check, tightened = calibrate(profile(), obj, bg, ball_frames, background,
                                      target=(320, 240), target_radius=60)
    assert check.false_detections == 0
    assert check.object_found == len(ball_frames)
    assert fit.quality in ("good", "marginal")
    assert tightened.hsv_low[1] > first.hsv_low[1] or tightened.hsv_low[2] > first.hsv_low[2]


def test_check_does_not_carry_the_object_into_the_background_frames():
    # The last object frame leaves the ball's position in the detector's
    # memory; a fresh start for the background frames means a faded patch
    # there is not counted as a false detection.
    import dataclasses
    prof = dataclasses.replace(profile(), local_leniency=True)
    ball = [ball_frame(i) for i in range(3)]
    patch = make_background(seed=50, clutter=False)
    faded = cv2.cvtColor(np.uint8([[[18, 60, 150]]]), cv2.COLOR_HSV2BGR)[0, 0]
    cv2.circle(patch, (320, 240), 40, tuple(int(c) for c in faded), -1)
    assert check_fit(prof, ball, [patch]).false_detections == 0


def test_check_only_counts_the_object_near_the_target():
    frames = [ball_frame(1, centre=(100, 100))]       # ball far from the target
    check = check_fit(profile(), frames, [], target=(320, 240), target_radius=60)
    assert check.object_found == 0
    assert check_fit(profile(), frames, []).object_found == 1


# --------------------------------------------------------------------------
# The step-by-step sampler
# --------------------------------------------------------------------------

def test_calibrator_steps_through_object_then_background():
    # A 1 s step at 30 fps samples the 30 frames at t = 0, 1/30, ..., 29/30.
    cal = Calibrator((640, 480), object_s=1.0, background_s=1.0, frame_step=1)
    cal.frame(ball_frame(0), 0.0)
    assert cal.state == "ready_object"                    # waits for Space
    cal.press("space", 1.0)
    for k in range(35):
        cal.frame(ball_frame(k), 1.0 + k / 30)
    assert cal.state == "ready_background"
    cal.press("space", 3.0)
    for k in range(35):
        cal.frame(hand_frame(k, SKIN_MEASURED_BGR), 3.0 + k / 30)
    assert cal.done
    obj, bg = cal.samples()
    assert len(cal.object_frames) == 30 and len(cal.background_frames) == 30
    assert np.median(obj[:, 0]) == pytest.approx(18, abs=1)         # the ball's hue
    assert len(bg) == 30 * (480 // 4) * (640 // 4)


def test_frames_with_the_target_on_the_wall_are_skipped():
    cal = Calibrator((640, 480), object_s=1.0, autostart=True)     # no wait
    for k in range(10):
        cal.frame(make_background(seed=k, clutter=False), k / 30)   # no ball yet
    for k in range(10, 40):
        cal.frame(ball_frame(k), k / 30)
    assert cal.skipped == 10
    assert len(cal.object_pixels) == 20                 # frames 10-29 of the 1 s step


def test_autostart_waits_between_steps():
    cal = Calibrator((640, 480), object_s=0.5, background_s=0.5, autostart=True,
                     auto_wait_s=1.0)
    states = []
    for k in range(120):
        cal.frame(ball_frame(k) if k < 60 else hand_frame(k, SKIN_MEASURED_BGR), k / 30)
        states.append(cal.state)
    # 1 s wait, 0.5 s of ball, 1 s wait (ball put away), 0.5 s of background.
    assert states[29] == "ready_object" and states[30] == "object"
    assert states[45] == "ready_background" and states[75] == "background"
    assert cal.done and states.index("done") == 90


def test_a_far_ball_is_sampled_too():
    # A ball 2 m away is about 9 px in radius. The sampling disc must fit
    # inside it, or far frames are skipped and only the near ball (whose
    # colour differs) is sampled.
    cal = Calibrator((640, 480), object_s=1.0, autostart=True)
    for k in range(30):
        cal.frame(ball_frame(k, centre=(320, 240), radius=9), k / 30)
    assert cal.skipped == 0 and len(cal.object_pixels) == 30
    assert np.median(np.concatenate(cal.object_pixels)[:, 0]) == pytest.approx(18, abs=1)


def test_redo_starts_again():
    cal = Calibrator((640, 480), object_s=0.1, autostart=True)
    for i in range(10):
        cal.frame(ball_frame(i), i / 30)
    cal.press("redo", 1.0)
    assert cal.state == "ready_object" and cal.object_pixels == []


def test_no_object_pixels_is_an_error():
    cal = Calibrator((640, 480))
    with pytest.raises(ValueError, match="never over the circle"):
        cal.samples()


# --------------------------------------------------------------------------
# The tool, end to end
# --------------------------------------------------------------------------

@pytest.fixture
def calibration_video(tmp_path):
    """3.5 s of the ball over the target, then 6.5 s of hands with no ball.

    With the tool's 0.5 s wait before each step, it samples the ball from
    0.5-3.5 s and the hands from 4.0-8.0 s.
    """
    path = tmp_path / "calibration.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 30, (640, 480))
    for i in range(105):
        writer.write(ball_frame(i, centre=(320 + 3 * (i % 5), 240), radius=38 + i % 6))
    skins = [SKIN_MEASURED_BGR, SKIN_HIGHLIGHT_BGR, SKIN_SHADOW_BGR]
    for i in range(195):
        writer.write(hand_frame(i, skins[i % 3]))
    writer.release()
    return path


def test_tool_calibrates_saves_and_logs(calibration_video, tmp_path):
    tuned, log = tmp_path / "tuned.yaml", tmp_path / "calibrations.csv"
    code = calibrate_tool.main(["--source", str(calibration_video), "--auto",
                                "--object-seconds", "3",
                                "--lighting", "in_lab", "--notes", "test",
                                "--tuned", str(tuned), "--log", str(log)])
    assert code == 0
    saved = yaml.safe_load(tuned.read_text())["objects"]["ping_pong_ball"]
    rows = list(csv.DictReader(open(log)))
    assert len(rows) == 1
    row = rows[0]
    assert row["lighting"] == "in_lab" and row["quality"] == "good"
    assert row["hsv_low"] == " ".join(map(str, saved["hsv_low"]))
    assert int(row["false_detections"]) == 0
    assert int(row["object_found"]) >= 0.9 * int(row["object_frames"])

    # The saved range finds a new ball and ignores a new hand.
    from pantilt.detection import ColourBlobDetector
    detector = ColourBlobDetector(ColourProfile.from_dict(saved))
    assert detector.detect(ball_frame(999, centre=(200, 150))).best is not None
    assert detector.detect(hand_frame(999, SKIN_SHADOW_BGR)).best is None


def test_tool_refuses_to_save_a_poor_fit(tmp_path):
    # The "ball" step sees skin, so object and background are the same colour.
    path = tmp_path / "bad.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 30, (640, 480))
    for i in range(300):                               # 10 s: both steps and waits fit
        image = make_background(seed=i, clutter=False)
        cv2.circle(image, (320, 240), 60, SKIN_MEASURED_BGR, -1)
        writer.write(image)
    writer.release()
    tuned = tmp_path / "tuned.yaml"
    code = calibrate_tool.main(["--source", str(path), "--auto", "--object-seconds", "3",
                                "--tuned", str(tuned),
                                "--log", str(tmp_path / "log.csv")])
    assert code == 1
    assert not tuned.exists()


def test_log_gets_a_header_once(tmp_path):
    from pantilt.calibration import Check, Fit
    fit = Fit((15, 85, 120), (25, 255, 255), 0.9, 0.0001, "good")
    check = Check(9, 10, 0, 10)
    path = tmp_path / "log.csv"
    append_log(path, "in_lab", "ping_pong_ball", "C270", fit, check)
    append_log(path, "out_of_lab", "ping_pong_ball", "C270", fit, check)
    lines = path.read_text().splitlines()
    assert lines[0].startswith("time,lighting") and len(lines) == 3
