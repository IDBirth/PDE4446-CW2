"""Tests for the swappable estimators and for testing them against each other on the rig."""

import math

import numpy as np
import pytest

from pantilt.config import load_config
from pantilt.control import RigConfig
from pantilt.estimators import CLASSES, LABELS, NAMES, factory
from pantilt.prediction import ESTIMATOR_SETTINGS, AxisFilter, PredictionConfig, Predictor
from pantilt.tools import predict_eval
from tests.test_prediction import DELAYS, LAGS, TestPredictEval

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
