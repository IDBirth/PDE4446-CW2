"""Tests for the YOLO detector (Object C, the phone).

Most tests give the detector a fake network that returns scripted outputs,
so the box mapping, class filter and hysteresis are checked exactly. They
use the ``phone_coco`` profile (a COCO-trained model, "cell phone" = class
67). The last tests run both real models on frames of the test dataset.
"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from pantilt.config import YoloProfile, load_config
from pantilt.detection import YoloDetector, make_detector
from pantilt.detection.yolo import COCO_NAMES, letterbox, parse_output

PHONE = COCO_NAMES.index("cell phone")
BALL = COCO_NAMES.index("sports ball")
FRAME = np.zeros((480, 640, 3), np.uint8)
# A 640x480 frame letterboxed into 320x320: scale 0.5, 40 px of padding on top.
SCALE, LEFT, TOP = 0.5, 0, 40


class FakeNet:
    """Stands in for cv2.dnn.Net: returns the scripted outputs in turn."""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.inputs = []

    def setInput(self, blob):
        self.inputs.append(blob)

    def forward(self):
        return self.outputs.pop(0)


def end2end(*boxes):
    """A YOLO26 output holding frame-pixel boxes (x, y, w, h, score, class)."""
    rows = [[x * SCALE + LEFT, y * SCALE + TOP, (x + w) * SCALE + LEFT, (y + h) * SCALE + TOP,
             score, cls] for x, y, w, h, score, cls in boxes]
    rows += [[0, 0, 0, 0, 0.0, 0]] * (300 - len(rows))          # the unused slots
    return np.array([rows], np.float32)


def detector(outputs, **changes):
    settings = {**load_config(tuned_path=None)["objects"]["phone_coco"], **changes}
    return YoloDetector(YoloProfile.from_dict(settings), net=FakeNet(outputs))


def phone(x, y, score, w=100, h=180):
    return (x, y, w, h, score, PHONE)


# --------------------------------------------------------------------------
# Input and output of the network
# --------------------------------------------------------------------------

def test_letterbox_keeps_the_aspect_ratio():
    frame = np.full((480, 640, 3), 200, np.uint8)
    square, scale, left, top = letterbox(frame, 320)
    assert square.shape == (320, 320, 3)
    assert (scale, left, top) == (SCALE, LEFT, TOP)
    assert (square[:TOP] == 114).all() and (square[-TOP:] == 114).all()    # grey bands
    assert (square[TOP:-TOP] == 200).all()


def test_end_to_end_boxes_map_back_to_frame_pixels():
    out = end2end((100, 60, 120, 200, 0.8, PHONE), (400, 300, 50, 50, 0.04, PHONE))
    boxes = parse_output(out, SCALE, LEFT, TOP, min_score=0.1)
    assert len(boxes) == 1                                        # 0.04 is below 0.1
    x, y, w, h, score, cls = boxes[0]
    assert (x, y, w, h) == pytest.approx((100, 60, 120, 200), abs=0.01)
    assert (score, cls) == (pytest.approx(0.8), PHONE)
    assert all(type(v) is float for v in boxes[0][:5])            # no numpy scalars


def test_raw_output_of_older_models_needs_and_gets_nms():
    # (1, 84, anchors): cx, cy, w, h then 80 class scores, in network pixels.
    anchors = np.zeros((84, 3), np.float32)
    anchors[:4, 0] = [100, 120, 40, 80]
    anchors[:4, 1] = [102, 121, 40, 80]          # the same phone, a weaker duplicate
    anchors[:4, 2] = [250, 200, 30, 30]          # a ball elsewhere
    anchors[4 + PHONE, :2] = [0.9, 0.6]
    anchors[4 + BALL, 2] = 0.7
    boxes = parse_output(anchors[None], SCALE, LEFT, TOP, min_score=0.25)
    assert sorted((b[5], round(b[4], 1)) for b in boxes) == [(BALL, 0.7), (PHONE, 0.9)]
    phone_box = next(b for b in boxes if b[5] == PHONE)
    assert phone_box[:4] == pytest.approx((160, 80, 80, 160))


def test_unexpected_output_shape_is_an_error():
    with pytest.raises(ValueError, match="shape"):
        parse_output(np.zeros((1, 3)), SCALE, LEFT, TOP, 0.1)


# --------------------------------------------------------------------------
# Choosing the phone
# --------------------------------------------------------------------------

def test_finds_the_phone_and_reports_its_centre_and_box():
    result = detector([end2end(phone(200, 100, 0.8))]).detect(FRAME)
    best = result.best
    assert best is not None and best.label == "cell phone"
    assert (best.cx, best.cy) == pytest.approx((250, 190), abs=0.01)
    assert best.bbox == (200, 100, 100, 180)
    assert best.confidence == pytest.approx(0.8)


def test_other_classes_are_ignored():
    out = end2end((300, 200, 60, 60, 0.95, BALL), phone(50, 50, 0.3))
    result = detector([out]).detect(FRAME)
    assert result.best is None                    # the ball is not a phone, 0.3 < acquire
    assert [c.label for c in result.candidates] == ["cell phone"]


def frame_with_dark_share(dark_rows: int) -> np.ndarray:
    """White frame; the top ``dark_rows`` rows of the box at (200, 100, 100x180) are black."""
    frame = np.full((480, 640, 3), 230, np.uint8)
    frame[100:100 + dark_rows, 200:300] = 20
    return frame


def test_a_white_object_called_a_phone_is_rejected():
    # The network calls the white stress ball a phone; the case is black.
    det = detector([end2end(phone(200, 100, 0.9))])
    assert det.detect(frame_with_dark_share(0)).best is None


@pytest.mark.parametrize("dark_rows, min_dark, found", [
    (72, 0.30, True),        # 40% dark
    (72, 0.50, False),
    (180, 0.30, True),       # all dark
    (0, 0.0, True),          # check turned off
])
def test_dark_share_check(dark_rows, min_dark, found):
    det = detector([end2end(phone(200, 100, 0.9))], min_dark_frac=min_dark)
    assert (det.detect(frame_with_dark_share(dark_rows)).best is not None) == found


def test_dark_level_is_configurable_and_strict():
    frame = np.full((480, 640, 3), 100, np.uint8)           # grey: V 100
    assert detector([end2end(phone(200, 100, 0.9))], dark_v=100).detect(frame).best is None
    assert detector([end2end(phone(200, 100, 0.9))], dark_v=101).detect(frame).best is not None


def test_a_case_shown_dark_grey_still_counts_as_dark():
    # Live on a MacBook camera the black case showed grey (its darkest
    # quarter about V 60-100); the default level must still accept it.
    frame = np.full((480, 640, 3), 230, np.uint8)
    frame[100:280, 200:300] = 100
    assert detector([end2end(phone(200, 100, 0.9))]).detect(frame).best is not None


def test_a_saturated_colour_is_not_dark():
    # HSV value is the brightest channel: deep blue (B 200) is bright, even
    # though its red and green are low.
    frame = np.zeros((480, 640, 3), np.uint8)
    frame[..., 0] = 200
    assert detector([end2end(phone(200, 100, 0.9))]).detect(frame).best is None


def test_a_new_phone_needs_the_acquire_score():
    det = detector([end2end(phone(200, 100, 0.39)), end2end(phone(200, 100, 0.41))])
    assert det.detect(FRAME).best is None
    assert det.detect(FRAME).best is not None


def test_near_the_last_phone_the_keep_score_is_enough():
    det = detector([end2end(phone(200, 100, 0.8)),
                    end2end(phone(230, 120, 0.2)),        # moved a little, weaker
                    end2end(phone(240, 130, 0.16))])
    assert all(det.detect(FRAME).best is not None for _ in range(3))


def test_a_weak_box_far_from_the_last_phone_is_not_kept():
    det = detector([end2end(phone(50, 50, 0.8)), end2end(phone(450, 250, 0.3))])
    det.detect(FRAME)
    assert det.detect(FRAME).best is None


def test_the_nearest_weak_box_wins_over_a_strong_one_elsewhere():
    # While locked, a box near the last position is preferred: a second,
    # stronger phone elsewhere does not pull the rig away.
    det = detector([end2end(phone(50, 50, 0.8)),
                    end2end(phone(60, 55, 0.3), phone(450, 250, 0.9))])
    det.detect(FRAME)
    best = det.detect(FRAME).best
    assert best.cx == pytest.approx(110, abs=0.01)


def test_the_keep_score_lapses_after_keep_frames_misses():
    keep_frames = 3
    outputs = [end2end(phone(200, 100, 0.8))] + [end2end()] * keep_frames
    outputs.append(end2end(phone(200, 100, 0.2)))
    det = detector(outputs, keep_frames=keep_frames)
    det.detect(FRAME)
    for _ in range(keep_frames):
        assert det.detect(FRAME).best is None
    assert det.detect(FRAME).best is None          # too long since the last phone


def test_the_keep_score_still_holds_on_the_last_frame_of_the_window():
    keep_frames = 3
    outputs = [end2end(phone(200, 100, 0.8))] + [end2end()] * (keep_frames - 1)
    outputs.append(end2end(phone(200, 100, 0.2)))
    det = detector(outputs, keep_frames=keep_frames)
    for _ in range(keep_frames):
        det.detect(FRAME)
    assert det.detect(FRAME).best is not None


def test_each_detection_restarts_the_keep_window():
    keep_frames = 3
    outputs = ([end2end(phone(200, 100, 0.8))] + [end2end()] * 2
               + [end2end(phone(200, 100, 0.2))]     # kept, 3 frames after the first
               + [end2end()] + [end2end(phone(200, 100, 0.2))])
    det = detector(outputs, keep_frames=keep_frames)
    results = [det.detect(FRAME).best is not None for _ in outputs]
    assert results == [True, False, False, True, False, True]


def test_network_gets_rgb_scaled_to_0_1():
    frame = np.zeros((480, 640, 3), np.uint8)
    frame[..., 0] = 255                          # pure blue in OpenCV's BGR order
    net = FakeNet([end2end()])
    YoloDetector(YoloProfile(), net=net).detect(frame)
    blob = net.inputs[0]
    assert blob.shape == (1, 3, 320, 320)
    centre = blob[0, :, 160, 160]
    assert centre == pytest.approx([0.0, 0.0, 1.0])     # R, G, B


def test_reset_forgets_the_last_phone():
    det = detector([end2end(phone(200, 100, 0.8)), end2end(phone(200, 100, 0.2))])
    det.detect(FRAME)
    det.reset()
    assert det.detect(FRAME).best is None


def test_box_is_clipped_to_the_frame():
    best = detector([end2end((600, 400, 100, 120, 0.9, PHONE))]).detect(FRAME).best
    assert best.bbox == (600, 400, 40, 80)
    assert best.area == 40 * 80


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

def test_profile_rejects_bad_values():
    with pytest.raises(ValueError):
        YoloProfile(acquire_conf=0.2, keep_conf=0.3)
    with pytest.raises(ValueError):
        YoloProfile(input_size=300)
    with pytest.raises(ValueError):
        YoloProfile(min_dark_frac=1.5)
    with pytest.raises(ValueError, match="not COCO"):
        YoloDetector(YoloProfile(classes=("phone",)), net=FakeNet([]))


def test_missing_model_file_says_where_to_look(tmp_path):
    with pytest.raises(FileNotFoundError, match="models/README.md"):
        YoloDetector(YoloProfile(model=str(tmp_path / "none.onnx")))


def test_profile_round_trips_through_a_dict():
    for name in ("phone", "phone_coco"):
        profile = YoloProfile.from_dict(load_config(tuned_path=None)["objects"][name])
        data = profile.to_dict()
        assert isinstance(data["classes"], list)              # lists, so YAML can save them
        assert isinstance(data["names"], list)
        assert YoloProfile.from_dict(data) == profile


# --------------------------------------------------------------------------
# A model trained on its own classes
# --------------------------------------------------------------------------

def custom(outputs, **changes):
    """A detector for a one-class model whose class 0 is "Phone"."""
    settings = {"names": ["Phone"], "classes": ["Phone"], "min_dark_frac": 0.0, **changes}
    return YoloDetector(YoloProfile.from_dict(settings), net=FakeNet(outputs))


def raw(*boxes, classes=1, anchors=50):
    """A raw (not end-to-end) output: (1, 4 + classes, anchors), centre boxes."""
    out = np.zeros((1, 4 + classes, anchors), np.float32)
    for i, (x, y, w, h, score, cls) in enumerate(boxes):
        out[0, :4, i] = [(x + w / 2) * SCALE + LEFT, (y + h / 2) * SCALE + TOP, w * SCALE, h * SCALE]
        out[0, 4 + cls, i] = score
    return out


def test_a_custom_model_uses_its_own_class_names():
    best = custom([raw((200, 100, 100, 180, 0.9, 0))]).detect(FRAME).best
    assert best is not None and best.label == "Phone"       # class 0 is not "person" here
    assert (best.cx, best.cy) == pytest.approx((250, 190), abs=0.5)


def test_a_class_the_model_does_not_have_is_an_error():
    with pytest.raises(ValueError, match="not the model's classes: cell phone"):
        custom([], classes=["cell phone"])


def test_the_phone_object_uses_the_phone_model_without_the_dark_check():
    # The phone-trained model finds the phone itself; the dark check (made
    # for the COCO model's stress-ball mistakes) is off for it.
    profile = YoloProfile.from_dict(load_config(tuned_path=None)["objects"]["phone"])
    assert profile.names == ("Phone",) and profile.classes == ("Phone",)
    assert profile.min_dark_frac == 0.0
    frame = np.full((480, 640, 3), 230, np.uint8)            # a white "phone"
    det = YoloDetector(profile, net=FakeNet([raw((200, 100, 100, 180, 0.9, 0))]))
    assert det.detect(frame).best is not None


# --------------------------------------------------------------------------
# The real model on recorded frames
# --------------------------------------------------------------------------

REPO = Path(__file__).resolve().parent.parent


def clip_frame(name: str, index: int) -> np.ndarray:
    cap = cv2.VideoCapture(str(REPO / "data" / "dataset" / "out_of_lab" / "clips" / name))
    for _ in range(index + 1):
        ok, frame = cap.read()
        assert ok
    return frame


@pytest.fixture(scope="module", params=["phone", "phone_coco"])
def phone_detector(request):
    profile, det = make_detector(load_config(tuned_path=None)["objects"][request.param])
    if not profile.model_path().exists():
        pytest.skip("model file not present")
    return det


def test_real_model_finds_the_phone_on_the_desk(phone_detector):
    # C_phone_02, frame 84: the phone in its case lies on the desk, roughly
    # x 150-410, y 100-400 (checked on the contact sheet).
    phone_detector.reset()
    best = phone_detector.detect(clip_frame("C_phone_02.mp4", 84)).best
    assert best is not None and best.label in ("Phone", "cell phone")
    assert 150 < best.cx < 410 and 100 < best.cy < 400


def test_real_model_finds_nothing_on_the_empty_wall(phone_detector):
    phone_detector.reset()
    assert phone_detector.detect(clip_frame("N_no_object_01.mp4", 50)).best is None
