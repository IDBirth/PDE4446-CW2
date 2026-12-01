"""Tests for the swappable estimators and for testing them against each other on the rig."""

import csv
import math

import numpy as np
import pytest

from pantilt.config import load_config
from pantilt.control import RigConfig
from pantilt.estimators import CLASSES, LABELS, NAMES, factory
from pantilt.prediction import ESTIMATOR_SETTINGS, AxisFilter, PredictionConfig, Predictor
from pantilt.tools import compare, predict_eval, track
from tests.test_prediction import DELAYS, LAGS, Loop, TestPredictEval, sway

DT = 1 / 30


class TestConfig:
    def test_default_file_lists_every_estimator_with_its_study_settings(self):
        config = load_config(tuned_path=None)["prediction"]
        assert set(config["estimators"]) <= set(ESTIMATOR_SETTINGS)
        cfg = PredictionConfig.from_dict(config)
        assert cfg == PredictionConfig() and cfg.estimator == "cv"
        assert cfg.estimators == ESTIMATOR_SETTINGS

    def test_a_partial_section_is_merged_over_the_defaults(self):
        cfg = PredictionConfig(estimator="singer", estimators={"singer": {"tau": 0.5}})
        assert cfg.estimators["singer"] == {**ESTIMATOR_SETTINGS["singer"], "tau": 0.5}
        assert cfg.estimators["holt"] == ESTIMATOR_SETTINGS["holt"]
        assert PredictionConfig(estimators={"line": {"n": 6.0}}).estimators["line"]["n"] == 6

    def test_defaults_are_not_shared_between_configs(self):
        a = PredictionConfig()
        a.estimators["singer"]["tau"] = 9.0
        assert PredictionConfig().estimators["singer"]["tau"] == 0.3
        assert ESTIMATOR_SETTINGS["singer"]["tau"] == 0.3

    @pytest.mark.parametrize("bad", [
        {"estimator": "kalman"}, {"estimators": {"ukf": {}}},
        {"estimators": {"singer": {"q": 1}}}, {"estimators": {"holt": {"alpha": 1.5}}},
        {"estimators": {"imm": {"switch": 0}}}, {"estimators": {"line": {"n": 2}}},
        {"estimators": {"ca": {"r": math.nan}}}, {"estimators": {"singer": {"tau": "x"}}},
        {"estimators": {"ca": {"lead_share": 1.2}}}])
    def test_bad_values(self, bad):
        with pytest.raises(ValueError):
            PredictionConfig.from_dict(bad)

    def test_lead_share_zero_is_allowed(self):
        assert PredictionConfig(estimators={"ca": {"lead_share": 0}}).estimators["ca"][
            "lead_share"] == 0

    def test_the_names_agree(self):
        assert set(NAMES) == set(CLASSES) == set(LABELS) == set(ESTIMATOR_SETTINGS)
        assert NAMES[0] == "cv" and CLASSES["cv"] is AxisFilter
        with pytest.raises(ValueError):
            factory("ukf")


@pytest.mark.parametrize("name", NAMES)
class TestEachEstimator:
    def filter(self, name):
        cfg = PredictionConfig()
        f = factory(name)(cfg)
        f.start(0.0)
        return f

    def test_follows_a_steady_sweep(self, name):
        f, rng = self.filter(name), np.random.default_rng(3)
        for i in range(1, 61):
            f.advance(DT)
            f.correct(20 * i * DT + rng.normal(0, 0.05))
        assert f.angle == pytest.approx(40, abs=0.6)
        assert f.velocity == pytest.approx(20, rel=0.15)
        assert f.lead(0.28) == pytest.approx(5.6, rel=0.2)

    def test_damp_slows_it(self, name):
        f = self.filter(name)
        for i in range(1, 61):                   # speeding up: 10 t^2, so 40 deg/s at the end
            f.advance(DT)
            f.correct(10 * (i * DT) ** 2)
        before = f.lead(0.28)
        f.damp(0.5)
        assert abs(f.velocity) == pytest.approx(20, rel=0.2)
        assert f.lead(0.28) == pytest.approx(0.5 * before, rel=0.01)   # acceleration too

    def test_a_still_object_is_not_led(self, name):
        p = Predictor(PredictionConfig(estimator=name), DELAYS, LAGS)
        rng = np.random.default_rng(1)
        leads = []
        for i in range(150):
            aim = p.update(i * DT, tuple(rng.normal(0, 0.06, 2)))
            leads.append(math.dist(aim.target, aim.angle))
        assert max(leads[10:]) < 0.75             # the deadband: the rig stays put

    def test_a_zero_time_step_does_no_harm(self, name):
        f = self.filter(name)
        for i in range(1, 30):
            f.advance(DT)
            f.correct(i * 0.5)
        f.advance(0.0)
        f.correct(15.2)
        assert math.isfinite(f.velocity) and abs(f.velocity) < 40

    def test_tracks_in_the_closed_loop(self, name):
        rig, cfg = RigConfig(pan_sign=-1, tilt_sign=1), PredictionConfig(estimator=name)
        paths = TestPredictEval().paths()
        p = predict_eval.closed_loop(paths, rig, None, 2.0, False)
        k = predict_eval.closed_loop(paths, rig, cfg, cfg.kp_per_s, False,
                                     make_filter=factory(name))
        assert k["rms"] < 0.8 * p["rms"] and k["lost_pct"] == 0

    def test_the_engine_runs_it_and_logs_its_name(self, name, tmp_path):
        from pantilt.runlog import RunLog
        loop = Loop(sway, estimator=name)
        log = RunLog("x", {}, tmp_path)
        for _ in range(240):
            result = loop.step()
            log.write(result, "x", loop.link.stats, 1.0)
        log.close()
        assert result.estimator == name and result.mode == "TRACKING"
        plain = Loop(sway, predicting=False)
        plain.step(240)
        rms = [np.sqrt(np.mean(np.square(x.errors[90:]))) for x in (loop, plain)]
        assert rms[0] < 0.7 * rms[1]
        assert log.rows[-1]["estimator"] == name
        loop.engine.predicting = False
        assert loop.step().estimator == ""


class TestPredictor:
    def test_use_switches_and_forgets(self):
        p = Predictor(PredictionConfig(), DELAYS, LAGS)
        assert p.estimator == "cv" and isinstance(p.filters[0], AxisFilter)
        for i in range(10):
            p.update(i * DT, (i * 0.5, 0.0))
        p.use("singer")
        assert p.estimator == "singer" and type(p.filters[0]).__name__ == "Singer"
        assert p.filters[0] is not p.filters[1]
        assert p.update(11 * DT, None) is None          # the object was forgotten

    def test_custom_filters_still_work(self):
        p = Predictor(PredictionConfig(), DELAYS, LAGS, make_filter=AxisFilter)
        assert p.estimator == "cv"
        p = Predictor(PredictionConfig(), DELAYS, LAGS, make_filter=lambda cfg: AxisFilter(cfg))
        assert p.estimator == "custom"

    def lead(self, **settings):
        p = Predictor(PredictionConfig(estimator="ca", estimators={"ca": settings}), DELAYS, LAGS)
        for i in range(60):
            aim = p.update(i * DT, (20 * i * DT, 0.0))
        return aim.target[0] - aim.angle[0]

    def test_an_estimators_own_lead_share_is_used(self):
        full, none = self.lead(lead_share=1.0), self.lead(lead_share=0.0)
        assert none == 0 and full > 3
        assert self.lead() == pytest.approx(0.6 * full, rel=0.05)

    def test_the_predictors_lead_share_applies_to_cv(self):
        def lead(share):
            p = Predictor(PredictionConfig(lead_share=share), DELAYS, LAGS)
            for i in range(60):
                aim = p.update(i * DT, (20 * i * DT, 0.0))
            return aim.target[0] - aim.angle[0]
        assert lead(0.5) == pytest.approx(0.5 * lead(1.0), rel=0.05)


class TestTracker:
    def test_e_key_cycles_through_every_estimator(self, tmp_path):
        from pantilt.runlog import RunLog
        loop = Loop(sway)
        log = RunLog("x", {}, tmp_path)
        slots = track.Slots(load_config(tuned_path=None), "ping_pong_ball", "stress_ball")
        seen = []
        for _ in NAMES:
            reply = track.handle_key(ord("e"), loop.engine, slots, log)
            seen.append(loop.engine.predictor.estimator)
            assert LABELS[seen[-1]] in reply and "off" not in reply
        assert seen == [*NAMES[1:], NAMES[0]]
        track.handle_key(ord("k"), loop.engine, slots, log)
        assert "prediction is off" in track.handle_key(ord("e"), loop.engine, slots, log)
        log.close()
        assert "estimator singer" in (log.folder / "events.csv").read_text()

    def test_gain_text_names_the_estimator(self):
        loop = Loop(sway, estimator="holt")
        result = loop.step(5)
        assert track.gain_text(loop.engine, result).startswith("holt gain 6")
        loop.engine.predicting = False
        assert track.gain_text(loop.engine, result).startswith("P gain")

    def test_parse_conditions(self):
        assert track.parse_conditions("all") == ["off", *NAMES]
        assert track.parse_conditions(" off, singer ,cv") == ["off", "singer", "cv"]
        assert track.parse_conditions("singer,ca") == ["singer", "ca"]
        for bad in ("off", "cv,cv", "off,ukf", ""):
            with pytest.raises(ValueError):
                track.parse_conditions(bad)

    def test_the_command_line_checks_the_list(self, capsys):
        with pytest.raises(SystemExit):
            track.main(["--dry-run", "--estimators", "all"])
        assert "needs --ab" in capsys.readouterr().err
        with pytest.raises(SystemExit):
            track.main(["--dry-run", "--ab", "10", "--estimators", "off,ukf"])
        assert "ukf" in capsys.readouterr().err

    def test_rotation_visits_each_condition_for_the_same_armed_time(self, tmp_path):
        from pantilt.runlog import RunLog
        loop = Loop(sway)
        log = RunLog("x", {}, tmp_path)
        ab = track.AbSwitch(5.0, ["off", "singer", "imm"])
        assert ab.start(loop.engine, log) == "A/B: prediction off"
        assert not loop.engine.predicting
        loop.engine.disarm()
        for i in range(300):                            # disarmed time does not count
            assert ab.update(loop.engine, i * DT, log) is None
        loop.engine.arm()
        order, at = [], []
        for i in range(300, 1300):
            if ab.update(loop.engine, i * DT, log):
                order.append(loop.engine.predictor.estimator if loop.engine.predicting else "off")
                at.append(i)
        assert order == ["singer", "imm", "off", "singer", "imm", "off"]
        assert all(148 <= b - a <= 151 for a, b in zip(at, at[1:]))
        log.close()
        events = (log.folder / "events.csv").read_text()
        assert "A/B: singer (Singer model)" in events and "A/B: imm" in events

    def test_rotation_keeps_the_estimator_when_it_does_not_change(self):
        loop = Loop(sway)
        ab = track.AbSwitch(5.0, ["cv", "off"])
        ab.start(loop.engine)
        before = loop.engine.predictor.filters
        loop.step(30)
        ab._index = 1
        ab._apply(loop.engine, None)
        ab._index = 0
        ab._apply(loop.engine, None)
        assert loop.engine.predictor.filters is before and loop.engine.predicting


class TestCompare:
    def run(self, tmp_path, conditions, period=5.0, frames=1500):
        from pantilt.runlog import RunLog
        loop = Loop(sway)
        log = RunLog("x", {}, tmp_path)
        ab = track.AbSwitch(period, conditions)
        ab.start(loop.engine, log)
        for i in range(frames):
            ab.update(loop.engine, i * DT, log)
            result = loop.step()
            log.write(result, "x", loop.link.stats, 1.0)
        log.close()
        return log.folder

    def table(self, out):
        lines = [line for line in out.splitlines() if line.strip()]
        names = lines[0].split()
        rows = {line[:22].strip(): line[22:].split() for line in lines[1:] if line[:22].strip()}
        return names, rows

    def test_one_column_per_condition(self, tmp_path, capsys):
        folder = self.run(tmp_path, ["off", "singer", "holt"], frames=1350)
        assert compare.main([str(folder)]) == 0
        names, rows = self.table(capsys.readouterr().out)
        assert names == ["without", "singer", "holt"]
        time = list(map(float, rows["armed time (s)"]))
        # 45 s: three 5 s blocks each, the first 0.5 s of each left out.
        assert all(13 <= t <= 14 for t in time)
        rms = list(map(float, rows["error RMS (deg)"]))
        assert rms[1] < 0.8 * rms[0] and rms[2] < 0.8 * rms[0]
        assert (folder / "comparison.png").exists()

    def test_the_first_moments_after_a_switch_are_left_out(self):
        def row(t, on, name="", armed="1"):
            return {"t_s": f"{t:.3f}", "armed": armed, "predicting": "1" if on else "0",
                    "estimator": name}
        rows = [row(i * DT, i >= 30, "ca" if i >= 30 else "") for i in range(60)]
        sides = compare.side_rows(rows)
        assert len(sides["without"]) == 15 and len(sides["ca"]) == 15
        rows = ([row(i * DT, False) for i in range(30)]
                + [row(1 + i * DT, False, armed="0") for i in range(10)]
                + [row(2 + i * DT, False) for i in range(30)])
        assert len(compare.side_rows(rows)["without"]) == 30     # arming counts as a switch

    def test_older_logs_without_the_column_count_as_cv(self):
        assert compare.side_of({"predicting": "1"}) == "cv"
        assert compare.side_of({"predicting": "1", "estimator": ""}) == "cv"
        assert compare.side_of({"predicting": "0", "estimator": ""}) == "without"
        assert compare.ordered({"imm", "without", "zz", "cv"}) == ["without", "cv", "imm", "zz"]

    def test_an_older_log_still_compares(self, tmp_path, capsys):
        folder = self.run(tmp_path, ["off", "cv"], frames=600)
        path = folder / "frames.csv"
        with open(path, newline="") as fh:
            rows = list(csv.DictReader(fh))
        with open(path, "w", newline="") as fh:
            fields = [f for f in rows[0] if f != "estimator"]
            writer = csv.DictWriter(fh, fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        assert compare.main([str(folder)]) == 0
        assert self.table(capsys.readouterr().out)[0] == ["without", "cv"]
