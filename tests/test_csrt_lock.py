"""Tests for the CSRT lock (pantilt/detection/csrt.py) and its keys in the tracker."""

import csv

import cv2
import numpy as np
import pytest

from pantilt.camera import Frame
from pantilt.config import load_config
from pantilt.detection import csrt
from pantilt.detection.base import Detection, DetectionResult
from pantilt.detection.csrt import (LOCKED, LOST, SEEKING, WAITING, CsrtLock, LockConfig, close,
                                    detection_box, fit_box)
from pantilt.runlog import RunLog
from pantilt.tools import evaluate, track
from tests.test_tracking_control import Rig

H, W, SIDE = 240, 320, 40
_rng = np.random.default_rng(1)
_yy, _xx = np.mgrid[0:H, 0:W]
BACKGROUND = np.dstack([60 + 0.2 * _xx, 90 + 0.15 * _yy, np.full((H, W), 110.0)]).astype(np.uint8)
_cells = cv2.resize((_rng.integers(0, 2, (8, 8)) * 200 + 30).astype(np.uint8), (SIDE, SIDE),
                    interpolation=cv2.INTER_NEAREST)
PATCH = np.dstack([_cells, 255 - _cells, _cells // 2])     # a chequered object


def scene(at=None):
    """The background with the object's top-left corner at ``at``, or without it."""
    frame = BACKGROUND.copy()
    if at is not None:
        x, y = at
        frame[y:y + SIDE, x:x + SIDE] = PATCH
    return frame


def path(i):
    """Where the object is in frame ``i``: moving right 3 px a frame, and bobbing."""
    return 40 + 3 * i, 100 + (i % 10)


def centre(at):
    return at[0] + SIDE / 2, at[1] + SIDE / 2


class Seed:
    """A detector that finds the object where ``where(i)`` says, or not when it says None."""

    def __init__(self, where, size_cue=None):
        self.where = where
        self.calls = self.resets = 0
        if size_cue is not None:
            self.size_cue = size_cue

    def reset(self):
        self.resets += 1

    def detect(self, frame):
        at = self.where(self.calls)
        self.calls += 1
        if at is None:
            return DetectionResult(None)
        cx, cy = centre(at)
        best = Detection(cx, cy, (at[0], at[1], SIDE, SIDE), SIDE * SIDE, 0.9, radius=SIDE / 2)
        return DetectionResult(best, [best])


def off_by(result, at):
    cx, cy = centre(at)
    return max(abs(result.best.cx - cx), abs(result.best.cy - cy))


class TestLock:
    def test_without_a_detector_it_waits_for_a_box_then_follows_it(self):
        lock = CsrtLock(None, label="D")
        result = lock.detect(scene(path(0)))
        assert result.best is None and lock.lock_state == WAITING and not lock.locked
        lock.aim((*path(0), SIDE, SIDE))
        for i in range(40):
            result = lock.detect(scene(path(i)))
            assert lock.lock_state == LOCKED and off_by(result, path(i)) <= 3
        assert result.best.label == "D" and result.best.radius is None

    def test_once_found_only_csrt_follows_it(self):
        # The detector finds the object in the first three frames only.
        seed = Seed(lambda i: path(i) if i < 3 else None)
        lock = CsrtLock(seed, LockConfig(after_frames=3))
        for i in range(2):
            result = lock.detect(scene(path(i)))
            assert lock.lock_state == SEEKING and result.best.radius == SIDE / 2
        lock.detect(scene(path(2)))
        assert lock.lock_state == LOCKED and lock.box == (*path(2), SIDE, SIDE)
        for i in range(3, 40):
            result = lock.detect(scene(path(i)))
            assert off_by(result, path(i)) <= 3
        assert seed.calls == 3                    # the detector no longer runs

    def test_the_detections_in_a_row_must_be_of_one_object(self):
        far = [(40, 40), (240, 160)]
        seed = Seed(lambda i: far[i % 2])         # two things, found by turns
        lock = CsrtLock(seed, LockConfig(after_frames=3))
        for i in range(10):
            lock.detect(scene(far[i % 2]))
        assert lock.lock_state == SEEKING

    @pytest.mark.parametrize("hits, locks", [("11011", False), ("110111", True), ("111", True)])
    def test_a_miss_starts_the_count_again(self, hits, locks):
        seed = Seed(lambda i: path(i) if hits[i] == "1" else None)
        lock = CsrtLock(seed, LockConfig(after_frames=3))
        for i in range(len(hits)):
            lock.detect(scene(path(i)))
        assert lock.locked == locks

    def test_reset_drops_the_lock_and_looks_again(self):
        seed = Seed(path)
        lock = CsrtLock(seed, LockConfig(after_frames=1))
        lock.detect(scene(path(0)))
        assert lock.locked and seed.calls == 1
        lock.reset()
        assert not lock.locked and lock.lock_state == SEEKING and lock.box is None
        assert seed.resets == 1
        lock.detect(scene(path(1)))
        assert seed.calls == 2 and lock.locked

    def test_lost_then_found_again_where_it_was(self):
        lock = CsrtLock(None)
        lock.aim((100, 100, SIDE, SIDE))
        for _ in range(5):
            lock.detect(scene((100, 100)))
        for _ in range(5):
            result = lock.detect(scene())              # the object has gone
            assert result.best is None and lock.lock_state == LOST
        result = lock.detect(scene((106, 104)))         # back, near where it went
        assert lock.lock_state == LOCKED and off_by(result, (106, 104)) <= 3

    def test_the_threshold_decides_how_clear_a_match_must_be(self):
        # Asked for a near-perfect match, CSRT soon calls the moving square lost.
        for psr, lost in ((0.08, False), (0.9, True)):
            lock = CsrtLock(None, LockConfig(psr_threshold=psr))
            lock.aim((*path(0), SIDE, SIDE))
            states = [(lock.detect(scene(path(i))), lock.lock_state)[1] for i in range(20)]
            assert (LOST in states) == lost

    def test_a_box_that_is_not_in_the_frame_is_not_followed(self):
        lock = CsrtLock(None)
        lock.aim((W + 50, 10, 30, 30))
        assert lock.detect(scene(path(0))).best is None and lock.lock_state == WAITING

    def test_the_size_cue_comes_from_the_detector(self):
        assert CsrtLock(Seed(path)).size_cue is True
        assert CsrtLock(Seed(path, size_cue=False)).size_cue is False
        assert CsrtLock(None).size_cue is False       # a drawn box could be anything

    def test_without_csrt_it_says_how_to_install_it(self, monkeypatch):
        monkeypatch.setattr(csrt, "csrt_available", lambda: False)
        with pytest.raises(RuntimeError, match="opencv-contrib-python"):
            CsrtLock(None)


class TestBoxes:
    def test_a_ball_locks_on_the_square_round_its_circle(self):
        ball = Detection(50, 60, (0, 0, 1, 1), 1, 1.0, radius=10)
        assert detection_box(ball) == (40, 50, 20, 20)
        phone = Detection(50, 60, (30, 20, 40, 80), 1, 1.0)
        assert detection_box(phone) == (30, 20, 40, 80)

    @pytest.mark.parametrize("box, fitted", [
        ((10, 20, 30, 40), (10, 20, 30, 40)),
        ((-10, 20, 30, 40), (0, 20, 20, 40)),            # cut at the left edge
        ((300, 220, 40, 40), (300, 220, 20, 20)),        # and at the bottom right
        ((100, 100, 4, 6), (96, 97, 12, 12)),            # widened about its centre
        ((140, 140, -40, -30), (100, 110, 40, 30)),      # dragged up and to the left
        ((400, 10, 30, 30), None),                       # outside the frame
        ((-20, 10, 25, 30), None),                       # too little of it inside
    ])
    def test_a_box_is_kept_in_the_frame_and_made_big_enough(self, box, fitted):
        assert fit_box(box, (H, W, 3), 12) == fitted

    def test_close_means_moved_less_than_its_own_size(self):
        a = Detection(100, 100, (90, 90, 20, 20), 1, 1.0)
        assert close(a, Detection(119, 100, (0, 0, 1, 1), 1, 1.0))
        assert not close(a, Detection(115, 115, (0, 0, 1, 1), 1, 1.0))


class TestSettings:
    def test_the_config_file_sets_the_defaults(self):
        assert LockConfig.from_dict(load_config(tuned_path=None)["lock"]) == LockConfig(3, 12, 0.08)

    @pytest.mark.parametrize("bad", [{"after_frames": 0}, {"after_frames": 1.5},
                                     {"after_frames": True}, {"min_box_px": 3},
                                     {"psr_threshold": 0}, {"psr_threshold": 1},
                                     {"psr_threshold": "0.1"}, {"after_frame": 3}])
    def test_bad_settings_are_refused(self, bad):
        with pytest.raises(ValueError):
            LockConfig.from_dict(bad)


class TestTrackerKeys:
    def make(self, tmp_path):
        rig = Rig()
        slots = track.Slots(load_config(tuned_path=None), "ping_pong_ball", "stress_ball")
        rig.engine.set_detector(slots.select("A"))
        return rig, slots, RunLog("x", {}, tmp_path)

    def press(self, k, rig, slots, log):
        return track.handle_key(ord(k), rig.engine, slots, log)

    def test_l_locks_the_object_with_csrt_and_unlocks_it(self, tmp_path):
        rig, slots, log = self.make(tmp_path)
        self.press("2", rig, slots, log)
        plain = rig.engine.detector
        assert "CSRT lock on for B" in self.press("l", rig, slots, log)
        lock = rig.engine.detector
        assert isinstance(lock, CsrtLock) and lock.seed is plain
        assert "+ CSRT lock" in slots.describe("B") and "+ CSRT" not in slots.describe("A")
        self.press("1", rig, slots, log)
        assert rig.engine.detector is not lock          # A is not locked
        assert self.press("2", rig, slots, log) == "object B: stress_ball, CSRT lock: finding it"
        assert rig.engine.detector is lock
        assert "lock off" in self.press("l", rig, slots, log)
        assert rig.engine.detector is plain
        log.close()
        assert "CSRT lock on: object B" in (log.folder / "events.csv").read_text()

    def test_the_objects_key_again_drops_the_lock(self, tmp_path):
        rig, slots, log = self.make(tmp_path)
        self.press("l", rig, slots, log)
        lock = rig.engine.detector
        lock.aim((100, 100, 40, 40))
        lock.detect(scene((100, 100)))
        assert lock.locked
        self.press("1", rig, slots, log)
        assert rig.engine.detector is lock and not lock.locked and lock.lock_state == SEEKING
        log.close()

    def test_object_d_follows_a_box_drawn_on_any_object(self, tmp_path):
        rig, slots, log = self.make(tmp_path)
        assert self.press("4", rig, slots, log) == "object D: drag a box round the object to follow"
        assert rig.engine.detector.seed is None and slots.label == track.ANY_LABEL
        assert "always CSRT" in self.press("l", rig, slots, log)
        self.press("3", rig, slots, log)                 # on the phone, a box is drawn
        reply = track.follow_box((100, 100, 40, 40), rig.engine, slots, log)
        assert reply == "object D: following the 40x40 px box" and slots.active == "D"
        result = rig.engine.step(Frame(scene((100, 100)), 0, 0.0))
        assert result.lock == LOCKED and result.detection.best.cx == 120
        assert "  4  D: anything" in slots.describe("D")
        log.close()
        assert "object D: box 100 100 40 40" in (log.folder / "events.csv").read_text()

    def test_without_csrt_the_l_key_says_how_to_install_it(self, tmp_path, monkeypatch):
        rig, slots, log = self.make(tmp_path)
        monkeypatch.setattr(track, "csrt_available", lambda: False)
        assert "opencv-contrib-python" in self.press("l", rig, slots, log)
        assert not slots.locked
        log.close()

    def test_lock_option(self):
        slots = track.Slots(load_config(tuned_path=None), "ping_pong_ball", "stress_ball",
                            locked="B")
        assert isinstance(slots.select("B"), CsrtLock) and not isinstance(slots.select("A"),
                                                                          CsrtLock)
        with pytest.raises(SystemExit):
            track.main(["--dry-run", "--lock", "BE"])

    def test_the_lock_state_is_logged_per_frame(self, tmp_path):
        rig = Rig()
        lock = CsrtLock(None)
        rig.engine.set_detector(lock)
        log = RunLog("x", {}, tmp_path)
        log.write(rig.engine.step(Frame(scene(), 0, 0.0)), "x", rig.link.stats, 1.0)
        lock.aim((100, 100, 40, 40))
        log.write(rig.engine.step(Frame(scene((100, 100)), 1, 0.033)), "x", rig.link.stats, 1.0)
        log.close()
        rows = list(csv.DictReader(open(log.folder / "frames.csv", encoding="utf-8")))
        assert [r["lock"] for r in rows] == [WAITING, LOCKED]
        assert Rig().step().lock == ""                    # an ordinary detector


class Clip:
    """A video source of ``frames``: not live, so the loop reads it to the end."""

    live = False

    def __init__(self, frames):
        self.frames = list(frames)
        self.i = 0

    def read(self):
        if self.i >= len(self.frames):
            return None
        self.i += 1
        return Frame(self.frames[self.i - 1], self.i - 1, (self.i - 1) / 30)


def test_the_loop_logs_when_the_lock_takes_hold(tmp_path):
    rig = Rig()
    slots = track.Slots(load_config(tuned_path=None), "ping_pong_ball", "stress_ball")
    rig.engine.set_detector(slots.select("D"))
    rig.engine.detector.aim((100, 100, 40, 40))       # on the first frame
    log = RunLog("x", {}, tmp_path)
    track.run(Clip(scene((100, 100)) for _ in range(5)), rig.engine, slots, log, show=False)
    log.close()
    events = (log.folder / "events.csv").read_text()
    assert events.count("CSRT locked on: box 100 100 40 40") == 1


class TestBoxDrag:
    def test_a_drag_gives_a_box_once(self):
        drag = track.BoxDrag()
        drag.on_mouse(cv2.EVENT_MOUSEMOVE, 5, 5)          # no button: nothing
        assert not drag.dragging
        drag.on_mouse(cv2.EVENT_LBUTTONDOWN, 50, 60)
        drag.on_mouse(cv2.EVENT_MOUSEMOVE, 30, 20)
        assert drag.dragging and drag.box() == (30, 20, 20, 40) and drag.take() is None
        drag.on_mouse(cv2.EVENT_LBUTTONUP, 20, 10)
        assert drag.take() == (20, 10, 30, 50) and drag.take() is None

    def test_a_click_is_not_a_box(self):
        drag = track.BoxDrag()
        drag.on_mouse(cv2.EVENT_LBUTTONDOWN, 50, 60)
        drag.on_mouse(cv2.EVENT_LBUTTONUP, 53, 90)
        assert drag.take() is None


class TestEvaluate:
    def test_the_check_counts_whether_csrt_stays_on_the_object(self):
        # CSRT locks on in frame 0; the check finds the object where it is
        # for frames 0-9, then 100 px away (as if CSRT had slid off it).
        frames = [scene(path(i)) for i in range(20)]
        lock = CsrtLock(Seed(path), LockConfig(after_frames=1))
        check = Seed(lambda i: path(i) if i < 10 else (path(i)[0] - 100, path(i)[1]))
        score = evaluate.score_clip(lock, frames, [True] * 20,
                                    evaluate.ClipScore("s", "B_1", True), check)
        assert score.found == 20 and score.checked == 19 and score.on_object == 9
