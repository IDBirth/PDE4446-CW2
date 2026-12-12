"""Tests for the controller, the engine, the run log and the step test."""

import json
import math
import os
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from pantilt.camera import Frame
from pantilt.config import load_config
from pantilt.control import (AxisController, ControlConfig, Controller, RigConfig, SizeGain,
                             object_size)
from pantilt.detection.base import Detection, DetectionResult
from pantilt.engine import ACQUIRING, HOLDING, HOMING, SEARCHING, TRACKING, Engine
from pantilt.geometry import CameraModel
from pantilt.mock_board import MockBoard
from pantilt.runlog import RunLog, summarise
from pantilt.serial_link import DryRunLink, LinkStats, RigLink
from pantilt.tools import rig_steptest as st
from pantilt.tools import track

DT = 1 / 30
CAMERA = CameraModel(640, 480, 45.2, 34.7)
KNOWN = dict(pan_sign=1, tilt_sign=1)


def simulate(target, cfg=None, delay=4, frames=200, sign=1.0, limit=80.0, dt=DT):
    """One axis chasing target(i) when a command shows ``delay`` frames later."""
    axis = AxisController(cfg or ControlConfig(), limit)
    history = [0.0] * (delay + 1)
    errors = []
    for i in range(frames):
        error = target(i) - sign * history[-1 - delay]
        errors.append(error)
        axis.step(error, dt)
        history.append(axis.command_deg)
    return errors, axis, history


class TestAxis:
    @pytest.mark.parametrize("dt,delay", [(1 / 30, 4), (1 / 15, 2)])
    def test_settles_without_overshoot(self, dt, delay):
        errors, axis, _ = simulate(lambda i: 10.0, dt=dt, delay=delay, frames=300)
        assert min(errors) > -0.5
        assert abs(errors[-1]) < 0.3

    def test_follows_a_slow_target(self):
        errors, _, _ = simulate(lambda i: 5.0 * i * DT, frames=240)   # 5 deg/s
        assert abs(errors[-1]) < 4.0

    def test_reversed_sign_runs_to_the_limit_and_no_further(self):
        _, axis, _ = simulate(lambda i: 5.0, sign=-1.0, frames=600, limit=30.0)
        assert axis.command_deg == 30.0

    def test_leaves_the_limit_at_once(self):
        _, axis, _ = simulate(lambda i: 500.0, frames=300, limit=30.0)
        axis.step(-5.0, DT)
        assert axis.command_deg < 30.0           # no wind-up

    def test_deadband_has_two_thresholds(self):
        axis = AxisController(ControlConfig(), 80)
        assert axis.step(0.6, DT).in_deadband
        assert not axis.step(0.9, DT).in_deadband
        assert not axis.step(0.6, DT).in_deadband    # still moving
        assert axis.step(0.2, DT).in_deadband
        assert axis.step(0.6, DT).in_deadband        # at rest again

    def test_still_object_with_jitter_does_not_hunt(self):
        rng = np.random.default_rng(1)
        axis = AxisController(ControlConfig(), 80)
        for _ in range(300):
            axis.step(float(rng.normal(0, 0.15)), DT)
        assert axis.command_deg == 0.0

    def test_speed_and_speeding_up_are_limited(self):
        _, _, h = simulate(lambda i: 60.0, cfg=ControlConfig(alpha_max=1.0, kp_per_s=12))
        steps = np.diff(h)
        assert steps.max() <= 60.0 * DT + 1e-9
        assert np.diff(steps).max() <= 1.3 + 1e-9
        assert steps.max() > 1.9                     # the limit is reached

    def test_reversing_starts_from_rest(self):
        axis = AxisController(ControlConfig(kp_per_s=12, alpha_max=1.0), 80)
        for _ in range(5):
            axis.step(20.0, DT)
        assert abs(axis.step(-20.0, DT).step_deg) <= 1.3 + 1e-9

    def test_long_gap_cannot_make_a_big_step(self):
        axis = AxisController(ControlConfig(), 80)
        assert axis.step(20.0, 100.0).step_deg <= 1.3

    def test_repeated_long_gaps_stay_inside_the_rate_limit(self):
        axis = AxisController(ControlConfig(kp_per_s=12, alpha_max=1.0), 1e6)
        steps = [axis.step(60.0, 100.0).step_deg for _ in range(20)]
        assert max(steps) == pytest.approx(60.0 * 0.2)

    @pytest.mark.parametrize("bad", [math.nan, math.inf])
    def test_bad_numbers_are_refused_and_change_nothing(self, bad):
        c = Controller(ControlConfig(), RigConfig(**KNOWN))
        with pytest.raises(ValueError):
            c.step(5.0, bad, DT)
        assert c.command == (0.0, 0.0)


class TestConfig:
    def test_default_file_loads_and_signs_start_unknown(self):
        config = load_config(tuned_path=None)
        assert ControlConfig.from_dict(config["control"]) == ControlConfig()
        rig = RigConfig.from_dict(config["rig"])
        assert rig == RigConfig() and not rig.signs_known

    @pytest.mark.parametrize("cls,bad", [
        (ControlConfig, {"kp": 3}), (ControlConfig, {"kp_per_s": 0}),
        (ControlConfig, {"deadband_out_deg": 2}), (ControlConfig, {"alpha_max": 2}),
        (ControlConfig, {"size_far": 0.3}), (ControlConfig, {"gain_near": 0}),
        (RigConfig, {"pan_sign": 2}), (RigConfig, {"pan_limit": 1.5})])
    def test_bad_values_are_refused(self, cls, bad):
        with pytest.raises(ValueError):
            cls.from_dict(bad)

    def test_signs_and_scale(self):
        c = Controller(ControlConfig(), RigConfig(pan_sign=-1, tilt_sign=1,
                                                  pan_deg_per_unit=50, tilt_deg_per_unit=25))
        c.pan.command_deg, c.tilt.command_deg = 5.0, 5.0
        assert c.command == pytest.approx((-0.1, 0.2))


class TestSizeGain:
    def settled(self, size, **kw):
        return SizeGain(ControlConfig(**kw)).update(size, DT)

    @pytest.mark.parametrize("size,expected", [
        (0.02, 1.0), (0.08, 1.0), (0.14, 1.25), (0.20, 1.5), (0.9, 1.5)])
    def test_grows_with_size_between_its_limits(self, size, expected):
        assert self.settled(size) == pytest.approx(expected)

    def test_direction_can_be_reversed(self):
        assert self.settled(0.2, gain_far=1.5, gain_near=0.8) == pytest.approx(0.8)

    def test_a_new_object_starts_neutral_until_its_size_is_known(self):
        gain = SizeGain(ControlConfig())
        assert gain.update(0.3, DT) == pytest.approx(1.5)
        gain.reset()
        assert gain.update(None, DT) == 1.0           # the old object's 1.5 is not kept

    def test_changes_slowly(self):
        g = SizeGain(ControlConfig())
        g.update(0.08, DT)
        assert g.update(0.5, DT) == pytest.approx(1 + 0.5 * DT)      # one bad size
        assert g.update(0.5, 100) <= 1 + 0.5 * DT + 0.5 * 0.2        # or a long gap
        for _ in range(60):
            g.update(0.5, DT)
        assert g.scale == pytest.approx(1.5)
        assert g.update(0.02, DT) == pytest.approx(1.5 - 0.5 * DT)   # shrinking too

    @pytest.mark.parametrize("bad", [None, math.nan, 0.0, -1.0])
    def test_an_unknown_size_keeps_the_last_gain(self, bad):
        g = SizeGain(ControlConfig())
        g.update(0.2, DT)
        assert g.update(bad, DT) == pytest.approx(1.5)

    def test_off_means_exactly_one(self):
        g = SizeGain(ControlConfig())
        g.update(0.2, DT)
        g.cfg.size_gain = False
        assert g.update(0.2, DT) == 1.0

    def test_reset_starts_from_the_new_size(self):
        g = SizeGain(ControlConfig())
        g.update(0.2, DT)
        g.reset()
        assert g.update(0.05, DT) == 1.0

    def test_object_size(self):
        assert object_size((0, 0, 10, 10), 640, 480, 48) == pytest.approx(0.2)
        assert object_size((5, 5, 320, 48), 640, 480) == pytest.approx(0.5)
        assert object_size((5, 5, 64, 240), 640, 480) == pytest.approx(0.5)

    def first_step(self, size, kp=2.0):
        c = Controller(ControlConfig(kp_per_s=kp, alpha_max=0.08), RigConfig(**KNOWN))
        return c.step(8.0, 8.0, DT, size)

    def test_a_near_object_is_followed_faster_on_both_axes(self):
        far, near = self.first_step(0.05), self.first_step(0.3)
        for axis in ("pan", "tilt"):
            ratio = getattr(near, axis).step_deg / getattr(far, axis).step_deg
            assert 1.4 < ratio < 1.5
        assert (far.gain_scale, near.gain_scale) == (1.0, 1.5)

    def test_the_cap_scales_too(self):
        a = AxisController(ControlConfig(kp_per_s=12, alpha_max=0.05, max_speedup_deg=9), 80)
        b = AxisController(ControlConfig(kp_per_s=12, alpha_max=0.05, max_speedup_deg=9), 80)
        assert b.step(8, DT, 1.5).step_deg == pytest.approx(1.5 * a.step(8, DT).step_deg)

    def test_gain_never_exceeds_one_whole_error(self):
        a = AxisController(ControlConfig(kp_per_s=1000, alpha_max=1.0, max_speedup_deg=99,
                                         max_rate_deg_s=9999), 80)
        assert a.step(8, DT, 1.5).step_deg <= 8

    def test_the_largest_default_gain_does_not_swing_at_the_measured_delay(self):
        # 8 frames is about the 260 ms measured on the rig; kp 2 x 1.5.
        cfg = ControlConfig(kp_per_s=2 * 1.5, alpha_max=0.08 * 1.5)
        errors, _, _ = simulate(lambda i: 10.0, cfg=cfg, delay=8, frames=400)
        assert max(abs(e) for e in errors[-60:]) < 1.0


class FakeDetector:
    """Reports the object at ``at`` (pixels), or nothing when it is None."""

    def __init__(self, at=(320, 240)):
        self.at = at
        self.radius = 5.0

    def detect(self, image):
        best = None
        if self.at:
            best = Detection(self.at[0], self.at[1], (0, 0, 5, 5), 20, 0.9, self.radius)
        return DetectionResult(best, [best] if best else [])


class FakeLink:
    def __init__(self, state="ready"):
        self.state, self.targets = state, []

    def set_target(self, pan, tilt):
        self.targets.append((pan, tilt))

    @property
    def stats(self):
        return LinkStats(state=self.state)


class Rig:
    """An engine with fakes around it and a clock that ticks once per step."""

    def __init__(self, at=(420, 140), link=None, rig=None):
        self.link = link or FakeLink()
        self.detector = FakeDetector(at)
        self.engine = Engine(CAMERA, Controller(ControlConfig(), rig or RigConfig(**KNOWN)),
                             self.link)
        self.engine.set_detector(self.detector)
        self.i = 0

    def step(self, n=1):
        for _ in range(n):
            frame = Frame(np.zeros((480, 640, 3), np.uint8), self.i, self.i * DT)
            result = self.engine.step(frame)
            self.i += 1
        return result


class TestEngine:
    def test_sends_nothing_until_armed(self):
        rig = Rig()
        assert rig.step(10).mode == TRACKING
        assert rig.link.targets == []
        assert rig.engine.arm() is None
        rig.step(3)
        assert rig.link.targets

    def test_moves_towards_the_object(self):
        rig = Rig(at=(420, 140))                 # right of centre and above it
        rig.engine.arm()
        pan, tilt = rig.step(10).command
        assert pan > 0 and tilt > 0

    def test_the_size_reaches_the_controller_and_a_switch_forgets_it(self):
        rig = Rig()                              # FakeDetector's radius of 5 px is far
        rig.engine.arm()
        result = rig.step(5)
        assert result.size == pytest.approx(10 / 480) and result.control.gain_scale == 1.0
        rig.detector.radius = 60
        assert 1.0 < rig.step(2).control.gain_scale < 1.1
        near = FakeDetector((420, 140))
        near.radius = 60
        rig.engine.set_detector(near)
        assert rig.step(2).control.gain_scale == 1.5

    def test_waits_for_consecutive_detections(self):
        rig = Rig()
        rig.engine.arm()
        assert rig.step().mode == ACQUIRING and not rig.link.targets
        assert rig.step().mode == TRACKING and rig.link.targets

    def test_a_lost_object_freezes_the_command(self):
        rig = Rig()
        rig.engine.arm()
        last = rig.step(20).command
        rig.detector.at = None
        for _ in range(30):
            result = rig.step()
            assert result.command == last and result.mode == HOLDING
        assert rig.link.targets[-1] == last

    def test_never_seen_is_searching(self):
        rig = Rig(at=None)
        rig.engine.arm()
        assert rig.step(5).mode == SEARCHING and not rig.link.targets

    def test_switching_object_does_not_move_the_rig(self):
        rig = Rig()
        rig.engine.arm()
        before = rig.step(20).command
        rig.engine.set_detector(FakeDetector(None))
        assert rig.step(10).command == before

    def test_an_object_whose_size_is_no_distance_cue_gets_no_size_gain(self):
        # The phone filled about 24% of the frame and so always got the
        # largest gain; its box also changes with how it is held.
        class Boxy(FakeDetector):
            size_cue = False

        rig, phone = Rig(), Boxy((420, 140))
        phone.radius = 60
        rig.engine.set_detector(phone)
        rig.engine.arm()
        result = rig.step(5)
        assert result.size == pytest.approx(0.25) and result.control.gain_scale == 1.0
        assert type(track.Slots(load_config(tuned_path=None), "ping_pong_ball", "stress_ball")
                    .select("C")).size_cue is False

    def test_switching_object_clears_the_detectors_memory(self):
        # A detector remembers where it last saw its object (to keep a weak
        # detection nearby); after time on another object that is stale.
        class Remembering(FakeDetector):
            def __init__(self):
                super().__init__()
                self.resets = 0

            def reset(self):
                self.resets += 1

        rig, detector = Rig(), Remembering()
        rig.engine.set_detector(detector)
        rig.engine.set_detector(FakeDetector())
        rig.engine.set_detector(detector)
        assert detector.resets == 2

    def test_will_not_arm_without_signs(self):
        rig = Rig(rig=RigConfig(pan_sign=1, tilt_sign=0))
        assert "signs" in rig.engine.arm()
        rig.step(10)
        assert not rig.engine.armed and not rig.link.targets

    def test_will_not_arm_while_the_link_is_down(self):
        assert "booting" in Rig(link=FakeLink("booting")).engine.arm()

    def test_link_loss_disarms_and_replaces_the_old_target(self):
        rig = Rig()
        rig.engine.arm()
        rig.step(20)
        assert rig.link.targets[-1] != (0.0, 0.0)
        rig.link.state = "reconnecting"
        rig.step()
        assert not rig.engine.armed and rig.link.targets[-1] == (0.0, 0.0)
        rig.link.state = "ready"
        n = len(rig.link.targets)
        rig.step(10)
        assert len(rig.link.targets) == n        # stays disarmed

    def test_link_loss_is_noticed_without_frames(self):
        rig = Rig()
        rig.engine.arm()
        rig.step(20)
        rig.link.state = "reconnecting"
        rig.engine.idle()
        assert not rig.engine.armed and rig.link.targets[-1] == (0.0, 0.0)

    def test_stop_holds_at_the_current_command(self):
        rig = Rig()
        rig.engine.arm()
        before = rig.step(20).command
        rig.engine.disarm()
        n = len(rig.link.targets)
        assert rig.step(20).command == before and len(rig.link.targets) == n

    def test_home_ramps_and_disarms(self):
        rig = Rig()
        rig.engine.arm()
        rig.step(60)
        start = len(rig.link.targets)
        rig.engine.home()
        assert rig.step().mode == HOMING
        rig.step(100)
        pans = np.array([t[0] for t in rig.link.targets[start - 1:]]) * 90.0
        assert pans[-1] == 0 and np.abs(np.diff(pans)).max() <= 30 * DT + 1e-6
        assert not rig.engine.armed and not rig.engine.homing

    def test_shutdown_ramps_home(self):
        rig = Rig()
        rig.engine.arm()
        rig.step(60)
        start = len(rig.link.targets)
        rig.engine.shutdown(sleep=lambda s: None)
        pans = np.array([t[0] for t in rig.link.targets[start - 1:]]) * 90.0
        assert pans[-1] == 0 and len(pans) > 5
        assert np.abs(np.diff(pans)).max() <= 30 * DT + 1e-6

    def test_non_finite_detection_counts_as_lost(self):
        rig = Rig()
        rig.engine.arm()
        last = rig.step(20).command
        rig.detector.at = (math.nan, 100)
        assert rig.step(5).command == last


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs pseudo-terminals")
def test_engine_drives_the_mock_board_over_serial():
    with MockBoard() as board, RigLink(board.port, boot_wait_s=0.05) as link:
        rig = Rig(link=link)
        assert rig.engine.arm() is None
        for _ in range(30):
            rig.step()
            time.sleep(0.01)
        expected = rig.engine.controller.command
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and (
                not board.last() or abs(board.last().pan - expected[0]) > 0.001):
            time.sleep(0.01)
        assert board.last().pan == pytest.approx(expected[0], abs=0.001)
        assert board.last().tilt == pytest.approx(expected[1], abs=0.001)
        assert link.stats.acked > 5 and board.rejected_lines == 0


class TestRunLog:
    def test_rows_summary_and_video(self, tmp_path):
        rig = Rig(link=DryRunLink())
        log = RunLog("ball", {"link": "dry-run"}, base=tmp_path)
        rig.engine.arm()
        log.recording = True
        for _ in range(30):
            log.write(rig.step(), "ball", rig.link.stats, 1.0)
        rig.detector.at = None
        for _ in range(10):
            log.write(rig.step(), "ball", rig.link.stats, 1.0)
        log.close()
        s = json.loads((log.folder / "summary.json").read_text())
        assert s["frames"] == 40 and s["fps"] == pytest.approx(30, abs=0.1)
        assert s["found_pct"] == 75.0
        assert s["mode_pct"][HOLDING] == 25.0
        assert s["error_px"]["frames"] == 29         # the first frame is ACQUIRING
        assert s["error_px"]["median"] == pytest.approx(math.hypot(100, 100), abs=0.1)
        assert "armed" in (log.folder / "events.csv").read_text()
        cap = cv2.VideoCapture(str(log.folder / "video.avi"))
        assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 40

    def test_disarmed_frames_are_not_scored(self, tmp_path):
        rig = Rig()
        log = RunLog("ball", {}, base=tmp_path)
        for _ in range(10):
            log.write(rig.step(), "ball", rig.link.stats, 1.0)
        assert "error_px" not in log.close()

    def test_two_runs_in_one_second_keep_separate_folders(self, tmp_path):
        a, b = RunLog("x", {}, tmp_path), RunLog("x", {}, tmp_path)
        assert a.folder != b.folder
        a.close(), b.close()

    def test_empty(self):
        assert summarise([]) == {"frames": 0}


class TestKeys:
    def make(self, tmp_path):
        rig = Rig()
        slots = track.Slots(load_config(tuned_path=None), "ping_pong_ball", "stress_ball")
        rig.engine.set_detector(slots.select("A"))
        return rig, slots, RunLog("x", {}, tmp_path)

    def test_arm_stop_and_switch(self, tmp_path):
        rig, slots, log = self.make(tmp_path)

        def press(k):
            return track.handle_key(ord(k), rig.engine, slots, log)
        press("a")
        assert rig.engine.armed
        press(" ")
        assert not rig.engine.armed
        first = rig.engine.detector
        press("2")
        assert slots.name == "stress_ball" and rig.engine.detector is not first
        press("1")
        assert rig.engine.detector is first
        assert press("3") == "object C: phone"
        assert slots.active == "C" and slots.label.startswith("C: phone")
        assert type(rig.engine.detector).__name__ == "YoloDetector"
        press("1")
        assert rig.engine.detector is first
        log.close()
        assert "object C: phone" in (log.folder / "events.csv").read_text()

    def test_an_object_that_cannot_load_is_refused_and_the_others_work(self, tmp_path):
        config = load_config(tuned_path=None)
        config["objects"]["phone"] = {**config["objects"]["phone"], "model": "models/none.onnx"}
        rig = Rig()
        slots = track.Slots(config, "ping_pong_ball", "stress_ball")
        rig.engine.set_detector(slots.select("A"))
        first, log = rig.engine.detector, RunLog("x", {}, tmp_path)
        reply = track.handle_key(ord("3"), rig.engine, slots, log)
        assert "object C (phone) is unavailable" in reply and "models/README.md" in reply
        assert rig.engine.detector is first and slots.active == "A"
        assert "UNAVAILABLE" in slots.describe("C") and "UNAVAILABLE" not in slots.describe("A")
        with pytest.raises(ValueError, match="object C"):
            slots.select("C")
        assert track.handle_key(ord("2"), rig.engine, slots, log) == "object B: stress_ball"
        log.close()

    def test_start_lists_the_objects_and_needs_object_a(self, monkeypatch, capsys):
        config = load_config(tuned_path=None)
        config["objects"]["ping_pong_ball"] = {**config["objects"]["phone"],
                                               "model": "models/none.onnx"}
        monkeypatch.setattr(track, "load_config", lambda *a, **k: config)
        clip = str(Path(__file__).resolve().parent.parent
                   / "data" / "dataset" / "out_of_lab" / "clips" / "N_no_object_01.mp4")
        assert track.main(["--dry-run", "--source", clip, "--no-window", "--no-video"]) == 1
        out = capsys.readouterr().out
        assert "1  A: ping_pong_ball  UNAVAILABLE" in out
        assert "2  B: football-pattern stress ball  [stress_ball]" in out
        assert "3  C: phone in a black folio case  [phone]" in out
        assert "Object A must work to start." in out

    def test_size_gain_key(self, tmp_path):
        rig, slots, log = self.make(tmp_path)
        cfg = rig.engine.controller.cfg
        assert "off" in track.handle_key(ord("z"), rig.engine, slots, log) and not cfg.size_gain
        assert "on" in track.handle_key(ord("z"), rig.engine, slots, log) and cfg.size_gain
        log.close()

    def test_the_gain_keys_stop_at_8(self):
        # At 12 the commands swung about 3.6 deg three times a second on the
        # rig (9 Dec run); at 6 they did not.
        assert track.KP_MAX == 8.0

    def test_gain_keys_change_the_response_and_stay_in_range(self, tmp_path):
        rig, slots, log = self.make(tmp_path)
        cfg = rig.engine.controller.cfg
        cap = cfg.alpha_max
        for _ in range(40):
            track.handle_key(ord("="), rig.engine, slots, log)
        assert cfg.kp_per_s == track.KP_MAX and cfg.alpha_max > cap
        for _ in range(60):
            track.handle_key(ord("-"), rig.engine, slots, log)
        assert cfg.kp_per_s == track.KP_MIN and cfg.alpha_max < cap
        log.close()


def shift(before, after):
    return st.picture_shift(st.features(st.to_grey(before)), st.features(st.to_grey(after)))


def scene():
    rng = np.random.default_rng(3)
    small = rng.integers(0, 255, (80, 100), np.uint8)
    return cv2.GaussianBlur(cv2.resize(small, (800, 640)), (0, 0), 2)


def look(pan_px, tilt_px):
    """The view when the camera has turned right and up by these many pixels."""
    x, y = 80 + pan_px, 80 - tilt_px
    return cv2.cvtColor(scene()[y:y + 480, x:x + 640], cv2.COLOR_GRAY2BGR)


class TestStepTest:
    @pytest.mark.parametrize("right,up", [(40, 0), (-40, 0), (0, 40), (0, -40)])
    def test_turn_direction_comes_from_the_picture(self, right, up):
        dx, dy, matches = shift(look(0, 0), look(right, up))
        yaw, pitch = st.camera_turn(dx, dy, CAMERA)
        assert yaw == pytest.approx(math.degrees(math.atan2(right, CAMERA.fx)), abs=0.1)
        assert pitch == pytest.approx(math.degrees(math.atan2(up, CAMERA.fy)), abs=0.1)
        assert matches >= st.MIN_MATCHES

    def test_someone_moving_and_a_change_of_light_are_outvoted(self):
        before, after = look(0, 0), look(60, 0)
        after[:, 200:400] = np.roll(before, 25, axis=0)[:, 200:400]      # a "person"
        after = cv2.convertScaleAbs(after, alpha=0.8, beta=20)
        dx, dy, matches = shift(before, after)
        assert (dx, dy) == (pytest.approx(-60, abs=1), pytest.approx(0, abs=1))
        assert matches >= st.MIN_MATCHES

    def test_a_blank_wall_gives_no_match(self):
        wall = np.full((480, 640, 3), 128, np.uint8)
        assert shift(wall, wall)[2] == 0

    def test_the_error_agrees_with_the_controller(self):
        # A thing right of centre must get closer when the camera turns right.
        yaw, _ = CAMERA.angle_error(400, 240)
        assert yaw > 0 and st.camera_turn(-40, 0, CAMERA)[0] > 0

    def test_delay_and_rise(self):
        times = [i * DT for i in range(30)]
        turns = [0.0 if i < 4 else min(5.0, (i - 3) * 1.0) for i in range(30)]
        s = st.analyse_step(0.06, times, turns, [0.0] * 30, 50)
        assert s.delta_deg == 5.0
        assert s.delay_s == pytest.approx(4 * DT) and s.rise_s == pytest.approx(4 * DT)

    def steps(self, scales, matches=50):
        return [st.StepResult(0.06, 0.06 * k, 0.0, matches, 0.1, 0.1) for k in scales]

    def test_fit(self):
        fit = st.fit_axis(self.steps([-84, -85, -86, -85]))
        assert fit.sign == -1 and fit.deg_per_unit == pytest.approx(85) and not fit.problem

    @pytest.mark.parametrize("scales,matches", [
        ([85, 85, -85, 85], 50), ([1, 1, 1, 1], 50), ([85] * 4, 5)])
    def test_unclear_steps_give_no_sign(self, scales, matches):
        fit = st.fit_axis(self.steps(scales, matches))
        assert fit.sign == 0 and fit.problem

    def test_one_stray_step_in_eight_is_ignored(self):
        fit = st.fit_axis(self.steps([-85] * 7 + [60]))
        assert fit.sign == -1 and fit.deg_per_unit == pytest.approx(85)

    @pytest.mark.parametrize("answers,expected", [
        (["", "l", "", "u"], {"pan_sign": -1, "tilt_sign": 1}),
        (["", "R", "", "down"], {"pan_sign": 1, "tilt_sign": -1}),
        (["", "?", "", "u"], None), (["", "r", "", ""], None)])
    def test_by_eye(self, answers, expected):
        link, queue = FakeLink(), iter(answers)
        assert st.ask_by_eye(link, lambda q: next(queue), lambda s: None) == expected
        assert link.targets[-1] == (0.0, 0.0)            # always ends at home
        assert max(max(abs(p), abs(t)) for p, t in link.targets) <= st.BY_EYE_MOVE + 1e-9

    def test_save_keeps_the_colours(self, tmp_path):
        path = tmp_path / "tuned.yaml"
        path.write_text("objects:\n  ping_pong_ball:\n    hsv_low: [1, 2, 3]\n")
        st.save_rig({"pan_sign": -1, "tilt_sign": 1}, path)
        config = load_config(tuned_path=path)
        assert config["objects"]["ping_pong_ball"]["hsv_low"] == [1, 2, 3]
        assert RigConfig.from_dict(config["rig"]).signs_known
        with pytest.raises(ValueError):
            st.save_rig({"pan_sign": 7}, path)
        assert load_config(tuned_path=path)["rig"]["pan_sign"] == -1
