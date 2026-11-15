"""Smoke tests for the overlay drawing and the FPS meter."""

import numpy as np
import pytest

from pantilt.detection.base import Detection, DetectionResult
from pantilt.geometry import CameraModel
from pantilt.metrics import FpsMeter
from pantilt.overlay import draw_overlay, mask_inset

CAM = CameraModel(640, 480, 45.2, 34.7)


def test_overlay_draws_on_a_copy():
    frame = np.zeros((480, 640, 3), np.uint8)
    det = Detection(cx=400, cy=200, bbox=(370, 170, 60, 60), area=2800,
                    confidence=0.9, radius=30)
    out = draw_overlay(frame, CAM, DetectionResult(best=det, candidates=[det]), fps=30.0)
    assert out.shape == frame.shape
    assert frame.sum() == 0                     # original untouched
    assert out.sum() > 0
    assert tuple(out[200, 400]) == (0, 0, 255)  # red dot at the object centre


def test_overlay_without_detection():
    frame = np.zeros((480, 640, 3), np.uint8)
    out = draw_overlay(frame, CAM, DetectionResult(best=None))
    assert out[240, 320].any()                  # centre cross still drawn


def test_mask_inset_keeps_frame_size():
    frame = np.zeros((480, 640, 3), np.uint8)
    mask = np.full((480, 640), 255, np.uint8)
    out = mask_inset(frame, mask)
    assert out.shape == frame.shape
    assert out[470 - 60, 630 - 80].all()        # inside the inset


def test_fps_meter_converges():
    meter = FpsMeter(alpha=0.5)
    for i in range(20):
        meter.tick(now=i / 25.0)
    assert meter.fps == pytest.approx(25.0)
