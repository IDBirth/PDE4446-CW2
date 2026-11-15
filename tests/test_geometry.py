"""Tests for the pinhole camera model."""

import math

import pytest

from pantilt.geometry import CameraModel

CAM = CameraModel(width=640, height=480, hfov_deg=45.2, vfov_deg=34.7)


def test_centre_has_no_error():
    assert CAM.pixel_error(320, 240) == (0, 0)
    assert CAM.angle_error(320, 240) == (0, 0)


def test_signs_right_and_up_are_positive():
    ex, ey = CAM.pixel_error(400, 100)          # right of and above centre
    assert ex > 0 and ey > 0
    yaw, pitch = CAM.angle_error(200, 400)      # left of and below centre
    assert yaw < 0 and pitch < 0


def test_frame_edges_are_half_the_field_of_view():
    assert CAM.angle_error(640, 240)[0] == pytest.approx(45.2 / 2)
    assert CAM.angle_error(0, 240)[0] == pytest.approx(-45.2 / 2)
    assert CAM.angle_error(320, 0)[1] == pytest.approx(34.7 / 2)


def test_normalised_error_is_plus_minus_one_at_edges():
    assert CAM.normalised_error(640, 0) == (1.0, 1.0)
    assert CAM.normalised_error(0, 480) == (-1.0, -1.0)


def test_focal_length():
    assert CAM.fx == pytest.approx(320 / math.tan(math.radians(22.6)))


def test_angle_is_not_linear_in_pixels():
    # Half way to the edge is less than half the half-FOV (atan flattens out).
    half = CAM.angle_error(480, 240)[0]
    assert half < 45.2 / 4 + 0.5 and half > 45.2 / 4 - 1.0
