"""Tests for the Kalman prediction, the rig model and how the engine uses them."""

import math
import os

import numpy as np
import pytest

from pantilt.camera import Frame
from pantilt.config import load_config
from pantilt.control import ControlConfig, Controller, RigConfig
from pantilt.engine import (ACQUIRING, COASTING, HOLDING, SEARCHING, TRACKING, Engine)
from pantilt.prediction import AxisModel, PredictionConfig, Predictor
from pantilt.serial_link import DryRunLink
from pantilt.tools import predict_eval, track
from tests.test_tracking_control import CAMERA, DT, FakeDetector, FakeLink

DELAYS, LAGS = (0.20, 0.20), (0.08, 0.11)


def predictor(**kw):
    return Predictor(PredictionConfig(**kw), DELAYS, LAGS)


class TestConfig:
    def test_default_file(self):
        config = load_config(tuned_path=None)
        assert PredictionConfig.from_dict(config["prediction"]) == PredictionConfig()
        assert RigConfig.from_dict(config["rig"]) == RigConfig()

    @pytest.mark.parametrize("bad", [{"kp_per_s": 0}, {"lead_share": 1.5}, {"coast_s": 2},
                                     {"lost": "search"}, {"edge_deg": [10]},
                                     {"follow_decay_s": 0}, {"reset_gap_s": 0.1},
                                     {"follow_min_frames": -1}, {"follow_min_frames": 1.5},
                                     {"follow_min_frames": True},
                                     {"gate": 1}, {"still_deg_s": -1},
                                     {"measure_deg": math.nan}])
    def test_bad_values(self, bad):
        with pytest.raises(ValueError):
            PredictionConfig.from_dict(bad)

    @pytest.mark.parametrize("bad", [-0.1, 2.0, math.nan])
    def test_bad_delay(self, bad):
        with pytest.raises(ValueError):
            RigConfig(pan_delay_s=bad)


class TestAxisModel:
    def test_waits_for_the_delay_then_follows_the_lag(self):
        m = AxisModel(0.2, 0.1)
        assert m.at(0.0) == 0.0
        m.sent(0.0, 10.0)
        assert m.at(0.19) == 0.0
        assert m.at(0.3) == pytest.approx(10 * (1 - math.exp(-1)), rel=1e-6)
        assert m.at(3.0) == pytest.approx(10.0)

    def test_the_answer_does_not_depend_on_how_often_it_is_asked(self):
        a, b = AxisModel(0.2, 0.1), AxisModel(0.2, 0.1)
        a.at(0), b.at(0)
        for k in range(20):
            a.sent(k / 30, k), b.sent(k / 30, k)
        for t in np.arange(0, 1.0, 0.003):
            a.at(t)
        assert a.at(1.0) == pytest.approx(b.at(1.0), rel=1e-9)

    def test_no_lag(self):
        m = AxisModel(0.1, 0.0)
        m.at(0)
        m.sent(0.0, 5.0)
        assert m.at(0.05) == 0.0 and m.at(0.11) == 5.0

    def test_going_back_in_time_changes_nothing(self):
        m = AxisModel(0.0, 0.1)
        m.at(0)
        m.sent(0.0, 5.0)
        now = m.at(0.5)
        assert m.at(0.2) == now


class TestPredictor:
    def feed(self, p, f, frames=40):
        for i in range(frames):
            aim = p.update(i * DT, f(i * DT))
        return aim, (frames - 1) * DT

    def test_still_object_with_noise_gives_no_lead(self):
        rng = np.random.default_rng(1)
        p, targets = predictor(), []
        for i in range(200):
            aim = p.update(i * DT, tuple(rng.normal(0, 0.06, 2)))
            targets.append(aim.target)
        assert np.abs(targets[10:]).max() < 0.5       # inside the deadband, once settled

    def test_moving_object_is_led_by_the_delay(self):
        aim, t = self.feed(predictor(lead_share=1.0, still_deg_s=0.0),
                           lambda t: (20 * t, -10 * t))
        assert aim.velocity == pytest.approx((20, -10), abs=0.1)
        assert aim.target[0] == pytest.approx(20 * (t + 0.28), abs=0.1)
        assert aim.target[1] == pytest.approx(-10 * (t + 0.31), abs=0.1)

    def test_the_rig_turning_is_not_the_object_moving(self):
        # The object stands still at 10 deg; the rig turns to it.
        p = predictor()
        rig = AxisModel(0.2, 0.08)
        for i in range(60):
            t = i * DT
            aim = p.update(t, (10 - rig.at(t), 0.0))
            assert abs(aim.velocity[0]) < 1.0
            assert aim.target[0] == pytest.approx(10, abs=0.2)
            rig.sent(t, min(10, i * 0.5))
            p.sent(t, min(10, i * 0.5), 0.0)

    def test_one_false_detection_is_ignored_two_are_believed(self):
        p = predictor()
        self.feed(p, lambda t: (0.0, 0.0), 20)
        aim = p.update(20 * DT, (15.0, 0.0))
        assert aim.rejected and abs(aim.target[0]) < 0.5
        aim = p.update(21 * DT, (0.0, 0.0))         # it was false: carry on
        assert aim.fresh and not aim.rejected
        p.update(22 * DT, (15.0, 0.0))
        aim = p.update(23 * DT, (15.5, 0.0))        # it stays there: believe it
        assert aim.fresh and aim.target[0] == pytest.approx(15.5, abs=0.5)

    def test_two_different_false_detections_are_both_ignored(self):
        p = predictor()
        self.feed(p, lambda t: (0.0, 0.0), 20)
        assert p.update(20 * DT, (18.0, 0.0)).rejected
        assert p.update(21 * DT, (-18.0, 0.0)).rejected

    def test_bridges_a_gap_then_gives_up(self):
        p = predictor(lost="hold")
        self.feed(p, lambda t: (20 * t, 0.0), 30)
        last = 29 * DT
        aim = p.update(last + 3 * DT, None)
        assert not aim.fresh and aim.angle[0] == pytest.approx(20 * (last + 3 * DT), abs=0.3)
        assert p.update(last + 0.16, None) is None
        aim = p.update(last + 2.0, (3.0, 0.0))          # much later: starts afresh
        assert aim.target[0] == pytest.approx(3.0, abs=0.01) and aim.velocity[0] == 0.0

    def leave(self, p, speed, start=0.0):
        """Moving at ``speed`` deg/s from ``start`` for a second, then gone."""
        self.feed(p, lambda t: (start + speed * t, 0.0), 30)
        return 29 * DT

    def test_leaving_at_the_edge_is_followed_then_held(self):
        p = predictor()
        last = self.leave(p, 20.0)                        # 0 -> 19.3 deg: past 15.8, outwards
        aim = p.update(last + 0.3, None)
        assert aim.following and aim.angle[0] > 20 * last
        later = p.update(last + 0.6, None)
        moved = later.angle[0] - aim.angle[0]
        assert 0 < moved < 20 * 0.3                       # it slows down
        assert p.update(last + 0.76, None) is None        # coast 0.15 + follow 0.6
        assert p.update(last + 0.9, (25.0, 0.0)).fresh    # still remembered: no restart

    def test_moving_inwards_at_the_edge_is_held(self):
        p = predictor()
        last = self.leave(p, -5.0, start=25.0)            # ends at 20.2 deg, coming back in
        assert p.update(last + 0.3, None) is None

    def test_lost_in_the_middle_is_held(self):
        p = predictor()
        last = self.leave(p, 10.0)                        # ends at 9.7 deg
        assert p.update(last + 0.3, None) is None

    def test_follow_everywhere(self):
        p = predictor(lost="follow")
        last = self.leave(p, 10.0)
        assert p.update(last + 0.3, None).following

    def test_hold_never_follows(self):
        p = predictor(lost="hold")
        last = self.leave(p, 20.0)
        assert p.update(last + 0.3, None) is None

    def test_tilt_edge_too(self):
        p = predictor()
        self.feed(p, lambda t: (0.0, -15 * t), 30)        # down past -12.1 deg
        assert p.update(29 * DT + 0.3, None).following

    def test_nothing_before_the_first_detection(self):
        assert predictor().update(0.0, None) is None

    @pytest.mark.parametrize("frames, follows", [(14, False), (15, True)])
    def test_only_an_object_seen_long_enough_is_followed(self, frames, follows):
        # A ball tossed in the air was seen for 4 frames; following its speed
        # flung the rig 36 deg up to the ceiling, where it held (9 Dec run).
        p = predictor()
        _, last = self.feed(p, lambda t: (16.0 + 20 * t, 0.0), frames)    # past the edge, outwards
        aim = p.update(last + 0.3, None)
        assert (aim is not None and aim.following) == follows
        # Only a followed object is remembered past reset_gap_s (0.4 s).
        back = p.update(last + 0.5, (30.0, 0.0))
        assert (back.velocity[0] != 0.0) == follows

    def test_the_frames_must_be_in_a_row(self):
        p = predictor()
        for i in range(30):
            p.update(i * DT, None if i == 20 else (16.0 + 20 * i * DT, 0.0))
        assert p.update(29 * DT + 0.3, None) is None     # 9 in a row since the gap
        p = predictor()
        for i in range(30):
            p.update(i * DT, None if i == 12 else (16.0 + 20 * i * DT, 0.0))
        assert p.update(29 * DT + 0.3, None).following   # 17 in a row since the gap

    def test_follow_everywhere_also_needs_a_long_sighting(self):
        p = predictor(lost="follow")
        _, last = self.feed(p, lambda t: (20 * t, 0.0), 10)
        assert p.update(last + 0.3, None) is None
        p = predictor(lost="follow", follow_min_frames=0)
        _, last = self.feed(p, lambda t: (20 * t, 0.0), 10)
        assert p.update(last + 0.3, None).following

    def test_forget_keeps_the_rig(self):
        p = predictor()
        p.update(0.0, (1.0, 1.0))
        p.sent(0.0, 30.0, 0.0)
        p.forget()
        assert p.update(1.0, None) is None
        assert p.pose(3.0)[0] == pytest.approx(30.0, abs=0.01)
        p.rig_at_home()
        assert p.pose(3.1) == (0.0, 0.0)


class Loop:
    """The real engine with a simulated rig, camera and object."""

    def __init__(self, path, rig_delay=0.20, rig_lag=0.08, moves=1.0, predicting=True,
                 link=None, **kw):
        self.rig = RigConfig(pan_sign=-1, tilt_sign=1, pan_limit=1.0, tilt_limit=1.0)
        self.link = link or FakeLink()
        self.detector = FakeDetector()
        self.engine = Engine(CAMERA, Controller(ControlConfig(size_gain=False), self.rig),
                             self.link, Predictor(PredictionConfig(**kw), DELAYS, LAGS))
        self.engine.predicting = predicting
        self.engine.set_detector(self.detector)
        self.engine.arm()
        self.path = path
        self.axes = (AxisModel(rig_delay, rig_lag), AxisModel(rig_delay, rig_lag))
        self.moves = moves
        self.i = 0
        self.hidden = False
        self.errors = []

    def step(self, n=1):
        for _ in range(n):
            t = self.i * DT
            obj = self.path(t)
            cam = [a.at(t) for a in self.axes]
            err = [o - c for o, c in zip(obj, cam)]
            self.errors.append(math.hypot(*err))
            outside = abs(err[0]) > CAMERA.hfov_deg / 2 or abs(err[1]) > CAMERA.vfov_deg / 2
            self.detector.at = None if self.hidden or outside else (
                320 + CAMERA.fx * math.tan(math.radians(err[0])),
                240 - CAMERA.fy * math.tan(math.radians(err[1])))
            before = len(self.link.targets)
            result = self.engine.step(Frame(np.zeros((480, 640, 3), np.uint8), self.i, t))
            if len(self.link.targets) > before:
                pan, tilt = self.link.targets[-1]
                self.axes[0].sent(t, self.moves * pan * self.rig.pan_sign * 90.0)
                self.axes[1].sent(t, self.moves * tilt * self.rig.tilt_sign * 52.0)
            self.i += 1
        return result


def sway(t):
    return 12 * math.sin(2 * math.pi * 0.4 * t), 6 * math.sin(2 * math.pi * 0.3 * t)


class TestEngineWithPrediction:
    def rms(self, **kw):
        loop = Loop(sway, **kw)
        loop.step(240)
        return float(np.sqrt(np.mean(np.square(loop.errors[60:]))))

    def test_follows_a_moving_object_much_better_than_p_control(self):
        assert self.rms() < 0.7 * self.rms(predicting=False)

    @pytest.mark.parametrize("rig", [dict(rig_delay=0.26), dict(rig_delay=0.14),
                                     dict(moves=1.2), dict(moves=0.8), dict(rig_lag=0.16)])
    def test_a_wrong_rig_model_is_still_stable(self, rig):
        loop = Loop(lambda t: (10.0, 5.0), **rig)
        loop.step(240)
        assert max(loop.errors[-60:]) < 1.5
        assert self.rms(**rig) < 0.8 * self.rms(predicting=False, **rig)

    def test_settles_on_a_jump_without_overshoot(self):
        loop = Loop(lambda t: (10.0 if t > 0.5 else 0.0, 0.0))
        cam = []
        for _ in range(150):
            loop.step()
            cam.append(loop.axes[0].angle)
        assert max(cam) < 10.5 and cam[-1] == pytest.approx(10, abs=0.8)

    def test_bridges_a_short_gap_then_holds(self):
        loop = Loop(lambda t: (8 * t, 0.0))
        loop.step(60)
        loop.hidden = True
        assert loop.step(2).mode == COASTING
        result = loop.step(6)
        assert result.mode == HOLDING
        sent = len(loop.link.targets)
        assert loop.step(60).command == result.command and len(loop.link.targets) == sent

    def test_a_fast_exit_is_followed_back_into_view(self):
        # 120 deg/s for half a second, then the hand stops outside the view.
        loop = Loop(lambda t: (120 * min(max(t - 0.5, 0), 0.5), 0.0))
        modes = [loop.step().mode for _ in range(150)]
        assert "FOLLOWING" in modes
        assert loop.errors[-1] < 1.0
        held = Loop(lambda t: (120 * min(max(t - 0.5, 0), 0.5), 0.0), lost="hold")
        held.step(150)
        assert held.errors[-1] > 20

    def test_a_single_false_detection_does_not_steer(self):
        loop = Loop(lambda t: (0.0, 0.0))
        loop.step(30)
        loop.path = lambda t: (18.0, 0.0)
        result = loop.step()
        assert result.mode == COASTING and abs(result.command[0]) < 0.002

    def test_starting_still_needs_two_detections_and_arming(self):
        loop = Loop(lambda t: (5.0, 0.0))
        assert loop.step().mode == ACQUIRING and not loop.link.targets
        assert loop.step().mode == TRACKING and loop.link.targets
        loop.engine.disarm()
        n = len(loop.link.targets)
        loop.step(5)
        loop.hidden = True
        assert loop.step().mode == SEARCHING and len(loop.link.targets) == n

    def test_link_loss_resets_the_model(self):
        loop = Loop(lambda t: (10.0, 0.0))
        loop.step(60)
        assert loop.engine.predictor.pose(60 * DT)[0] > 5
        loop.link.state = "reconnecting"
        loop.step()
        assert loop.engine.predictor.pose(62 * DT) == (0.0, 0.0)

    def test_dry_run_knows_the_camera_does_not_move(self):
        loop = Loop(lambda t: (10.0, 0.0), link=type("L", (DryRunLink,), {"targets": []})())
        loop.step(90)
        assert loop.engine.predictor.pose(3.0) == (0.0, 0.0)
        assert loop.engine.controller.pan.command_deg == pytest.approx(10, abs=0.8)

    def test_homing_is_modelled(self):
        loop = Loop(lambda t: (20.0, 0.0))
        loop.step(90)
        loop.engine.home()
        loop.step(90)
        assert loop.engine.predictor.pose(180 * DT)[0] == pytest.approx(0, abs=0.1)


class TestKeysAndLog:
    def test_k_and_the_gain_keys(self, tmp_path):
        from pantilt.runlog import RunLog
        loop = Loop(sway)
        log = RunLog("x", {}, tmp_path)
        slots = track.Slots(load_config(tuned_path=None), "ping_pong_ball", "stress_ball")

        def press(key):
            return track.handle_key(ord(key), loop.engine, slots, log)
        kp = loop.engine.controller.cfg.kp_per_s
        press("=")
        assert loop.engine.predictor.cfg.kp_per_s == 6.5
        assert loop.engine.controller.cfg.kp_per_s == kp
        assert "off" in press("k") and not loop.engine.predicting
        press("=")
        assert loop.engine.controller.cfg.kp_per_s == kp + 0.5
        assert "on" in press("k")
        for _ in range(5):
            result = loop.step()
            log.write(result, "x", loop.link.stats, 1.0)
        view = track.draw(result, CAMERA, type("S", (), {"active": "A", "label": "x"})(),
                          loop.engine, loop.link.stats, 30.0, log, "", False)
        assert (view == track.MAGENTA).all(axis=2).any()
        log.close()
        from pantilt.bag import Bag
        seen = Bag(log.folder).topic("/prediction")
        assert len(seen) == 5 and seen[-1]["steering"] and seen[-1]["target"]
        assert log.rows[-1]["predicting"] == 1 and log.rows[-1]["aim_x_deg"] != ""


class TestPredictEval:
    def paths(self):
        t = np.arange(0, 8, DT)
        cam = 10 * np.sin(1.5 * t)          # the real camera turned; the object sways too
        obj = np.array([sway(x) for x in t])
        return [np.column_stack([t, obj[:, 0] - cam, obj[:, 1], 0 * t + 0.12, cam, 0 * t])]

    def test_prediction_beats_p_control_on_the_recorded_path(self):
        rig, cfg = RigConfig(pan_sign=-1, tilt_sign=1), PredictionConfig()
        p = predict_eval.closed_loop(self.paths(), rig, None, 2.0, False)
        k = predict_eval.closed_loop(self.paths(), rig, cfg, cfg.kp_per_s, False)
        assert k["rms"] < 0.8 * p["rms"] and k["lost_pct"] == 0

    def test_spoiling_the_rig_matters(self):
        rig, cfg = RigConfig(pan_sign=-1, tilt_sign=1), PredictionConfig()
        base = predict_eval.closed_loop(self.paths(), rig, cfg, 6.0, False)
        slow = predict_eval.closed_loop(self.paths(), rig, cfg, 6.0, False, slower=0.1)
        assert slow["rms"] > base["rms"] * 1.05

    def test_open_loop_on_a_recording_with_known_motion(self):
        # The rig sways as commanded; the object stands still in the world.
        rig = RigConfig(pan_sign=-1, tilt_sign=1)
        t = 100 + np.arange(0, 8, DT)
        axis, tx, rows = AxisModel(rig.pan_delay_s, rig.pan_lag_s), [], []
        for x in t:
            c = 12 * math.sin(2 * (x - 100))
            tx.append({"t": x, "pan": -c / rig.pan_deg_per_unit, "tilt": 0.0})
            axis.sent(x, c)
            rows.append((x, 5 - axis.at(x), 0.0, 0.1, 0.0, 0.0))
        bag = type("B", (), {"topic": lambda self, name: tx})()
        e = predict_eval.open_loop([(bag, [np.array(rows)])], PredictionConfig(), rig)
        assert np.median(e["Kalman prediction"]) < 0.3
        assert np.median(e["assume nothing changes"]) > 2.0


class TestAbAndCompare:
    def test_ab_switch_counts_armed_time_only(self, tmp_path):
        from pantilt.runlog import RunLog
        loop = Loop(sway)
        log = RunLog("x", {}, tmp_path)
        ab = track.AbSwitch(5.0)
        loop.engine.disarm()
        for i in range(300):                      # 10 s disarmed: no switch
            assert ab.update(loop.engine, i * DT, log) is None
        loop.engine.arm()
        switched = [i for i in range(300, 900) if ab.update(loop.engine, i * DT, log)]
        assert len(switched) == 3 and not loop.engine.predicting
        assert 148 <= switched[1] - switched[0] <= 151
        log.close()
        assert "A/B" in (log.folder / "events.csv").read_text()

    def run(self, tmp_path, ab=True):
        from pantilt.runlog import RunLog
        loop = Loop(sway)
        log = RunLog("x", {}, tmp_path)
        switch = track.AbSwitch(5.0) if ab else None
        for i in range(600):
            if switch:
                switch.update(loop.engine, i * DT, log)
            result = loop.step()
            log.write(result, "x", loop.link.stats, 1.0)
        log.close()
        return log.folder

    def test_compare_shows_both_sides(self, tmp_path, capsys):
        from pantilt.tools import compare
        folder = self.run(tmp_path)
        assert compare.main([str(folder)]) == 0
        out = capsys.readouterr().out
        rows = {line[:22].strip(): line[22:].split() for line in out.splitlines()
                if line[:22].strip()}
        off, on = map(float, rows["error RMS (deg)"])
        assert on < 0.8 * off
        assert abs(float(rows["armed time (s)"][0]) - float(rows["armed time (s)"][1])) < 2
        speed = list(map(float, rows["ball speed median"]))
        assert 0.6 < speed[0] / speed[1] < 1.6           # the same task on both sides
        assert (folder / "comparison.png").exists()

    def test_compare_with_one_side_only(self, tmp_path, capsys):
        from pantilt.tools import compare
        folder = self.run(tmp_path, ab=False)
        assert compare.main([str(folder)]) == 0
        assert "under 30 armed frames" in capsys.readouterr().out

    def test_compare_refuses_a_folder_without_frames(self, tmp_path):
        from pantilt.tools import compare
        assert compare.main([str(tmp_path)]) == 1

    def test_compare_finds_the_newest_run_and_rejoins_a_split_path(self, tmp_path):
        from pantilt.tools import compare
        older, newer = tmp_path / "a run", tmp_path / "b run"
        for folder in (older, newer):
            folder.mkdir()
            (folder / "frames.csv").write_text("frame\n")
        os.utime(older / "frames.csv", (1, 1))
        assert compare.run_folders([], base=tmp_path) == [newer]
        # Unquoted, ".../b run" arrives as ".../b" and "run".
        assert compare.run_folders([str(tmp_path / "b"), "run"]) == [newer]
        assert compare.run_folders([str(newer)]) == [newer]
        with pytest.raises(FileNotFoundError):
            compare.run_folders([], base=tmp_path / "empty")
