"""Estimators that can replace the constant-velocity Kalman filter in the predictor.

Each one follows one world angle and predicts it ahead. They share the
members the Predictor uses: start, advance, correct, damp and lead, plus the
angle and velocity properties. pantilt/tools/estimator_study.py compared them
on the recorded runs (docs/estimators.md); this module lets the tracker run
any of them on the rig:

    python -m pantilt.tools.track --estimator singer
    python -m pantilt.tools.track --ab 15 --estimators all

    cv          constant-velocity Kalman filter (pantilt/prediction.py), the default
    singer      Singer model: acceleration that fades with time constant tau
    ca          constant-acceleration Kalman filter
    alpha_beta  alpha-beta filter: fixed gains
    holt        Holt's double exponential smoothing (level and trend)
    line        straight line fitted to the last n measurements
    imm         interacting multiple models: a "still" and a "moving" CV filter

Their settings are in config/default.yaml (prediction.estimators). An
estimator may carry its own ``lead_share``; otherwise the predictor's is used.
"""

from __future__ import annotations

import math

import numpy as np

from pantilt.prediction import ESTIMATOR_SETTINGS, AxisFilter, PredictionConfig

LABELS = {
    "cv": "constant-velocity Kalman",
    "singer": "Singer model",
    "ca": "constant-acceleration Kalman",
    "alpha_beta": "alpha-beta filter",
    "holt": "Holt's smoothing",
    "line": "line fit",
    "imm": "IMM (still and moving)",
}
NAMES = tuple(LABELS)
MIN_DT = 0.005          # a shorter step cannot give a velocity


class Base:
    """Shared members: a state vector whose first entries are angle and velocity."""

    def __init__(self, cfg: PredictionConfig, **params) -> None:
        self.cfg = cfg
        self.lead_share = params.pop("lead_share", cfg.lead_share)
        self.params = params

    def damp(self, share: float) -> None:
        self.x[1] *= share
        if len(self.x) > 2:
            self.x[2:] *= share

    def lead(self, seconds: float) -> float:
        return float(self.x[1] * seconds)

    @property
    def angle(self) -> float:
        return float(self.x[0])

    @property
    def velocity(self) -> float:
        return float(self.x[1])


class Kalman(Base):
    """A linear Kalman filter with the angle measured; subclasses give F and Q."""

    size = 2

    def start(self, angle: float) -> None:
        r = self.params["r"]
        self.x = np.zeros(self.size)
        self.x[0] = angle
        self.p = np.diag([r * r, 30.0 ** 2] + [100.0 ** 2] * (self.size - 2))

    def model(self, dt: float):
        raise NotImplementedError

    def advance(self, dt: float) -> None:
        f, q = self.model(dt)
        self.x = f @ self.x
        self.p = f @ self.p @ f.T + q

    def correct(self, angle: float) -> None:
        s = self.p[0, 0] + self.params["r"] ** 2
        k = self.p[:, 0] / s
        self.x = self.x + k * (angle - self.x[0])
        self.p = self.p - np.outer(k, self.p[0])


class CV(Kalman):
    """Constant velocity, with q and r as parameters (used inside IMM)."""

    def model(self, dt):
        q = self.params["q"] ** 2
        return (np.array([[1, dt], [0, 1]]),
                q * np.array([[dt ** 3 / 3, dt ** 2 / 2], [dt ** 2 / 2, dt]]))


class CA(Kalman):
    """Constant acceleration: the state is angle, velocity and acceleration."""

    size = 3

    def model(self, dt):
        f = np.array([[1, dt, dt * dt / 2], [0, 1, dt], [0, 0, 1]])
        q = self.params["q"] ** 2 * np.array([
            [dt ** 5 / 20, dt ** 4 / 8, dt ** 3 / 6],
            [dt ** 4 / 8, dt ** 3 / 3, dt ** 2 / 2],
            [dt ** 3 / 6, dt ** 2 / 2, dt]])
        return f, q

    def lead(self, seconds):
        return float(self.x[1] * seconds + self.x[2] * seconds ** 2 / 2)


class Singer(Kalman):
    """Singer (1970): acceleration is random but fades with time constant tau."""

    size = 3

    def model(self, dt):
        a = 1 / self.params["tau"]
        e = math.exp(-a * dt)
        f = np.array([[1, dt, (a * dt - 1 + e) / a ** 2], [0, 1, (1 - e) / a], [0, 0, e]])
        # Simple discretisation of the process noise (accurate for small dt).
        g = np.array([[dt * dt / 2], [dt], [1.0]])
        q = 2 * a * self.params["sigma"] ** 2 * dt * (g @ g.T)
        return f, q

    def lead(self, seconds):
        a = 1 / self.params["tau"]
        return float(self.x[1] * seconds + self.x[2] * (a * seconds - 1 + math.exp(-a * seconds))
                     / a ** 2)


class AlphaBeta(Base):
    """Fixed gains alpha and beta: the steady state of the CV filter (Kalata, 1984)."""

    def start(self, angle):
        self.x = np.array([angle, 0.0])
        self.dt = 0.0

    def advance(self, dt):
        self.dt = dt
        self.x[0] += self.x[1] * dt

    def correct(self, angle):
        r = angle - self.x[0]
        self.x[0] += self.params["alpha"] * r
        if self.dt >= MIN_DT:
            self.x[1] += self.params["beta"] * r / self.dt


class Holt(AlphaBeta):
    """Holt's linear trend: smooth the level, then the trend of the level."""

    def correct(self, angle):
        a, b = self.params["alpha"], self.params["beta"]
        level = self.x[0] + a * (angle - self.x[0])          # x[0] already advanced
        if self.dt >= MIN_DT:
            trend = (level - (self.x[0] - self.x[1] * self.dt)) / self.dt
            self.x[1] += b * (trend - self.x[1])
        self.x[0] = level


class Line(Base):
    """Least-squares straight line through the last n measurements."""

    def start(self, angle):
        self.t = 0.0
        self.points = [(0.0, angle)]
        self.x = np.array([angle, 0.0])

    def advance(self, dt):
        self.t += dt
        self.x[0] += self.x[1] * dt

    def correct(self, angle):
        self.points = (self.points + [(self.t, angle)])[-int(self.params["n"]):]
        t, y = np.array(self.points).T
        if len(self.points) < 3 or np.ptp(t) < MIN_DT:
            self.x = np.array([angle, 0.0])
            return
        slope, intercept = np.polyfit(t - self.t, y, 1)
        self.x = np.array([intercept, slope])


class IMM(Base):
    """Interacting multiple models (Blom and Bar-Shalom, 1988): still and moving."""

    def __init__(self, cfg, **params):
        super().__init__(cfg, **params)
        p = self.params["switch"]
        self.trans = np.array([[1 - p, p], [p, 1 - p]])
        r = self.params["r"]
        self.models = [CV(cfg, q=self.params["q_still"], r=r),
                       CV(cfg, q=self.params["q_move"], r=r)]

    def start(self, angle):
        for m in self.models:
            m.start(angle)
        self.mu = np.array([0.5, 0.5])
        self._mix()

    def _mix(self):
        self.x = sum(w * m.x for w, m in zip(self.mu, self.models))

    def advance(self, dt):
        c = self.trans.T @ self.mu
        w = (self.trans * self.mu[:, None]) / c[None, :]       # w[i, j]: from i into j
        xs = [m.x.copy() for m in self.models]
        ps = [m.p.copy() for m in self.models]
        for j, m in enumerate(self.models):
            x = sum(w[i, j] * xs[i] for i in range(2))
            m.p = sum(w[i, j] * (ps[i] + np.outer(xs[i] - x, xs[i] - x)) for i in range(2))
            m.x = x
            m.advance(dt)
        self.mu = c
        self._mix()

    def correct(self, angle):
        like = []
        for m in self.models:
            s = m.p[0, 0] + self.params["r"] ** 2
            like.append(math.exp(-0.5 * (angle - m.x[0]) ** 2 / s) / math.sqrt(2 * math.pi * s))
            m.correct(angle)
        mu = self.mu * np.array(like)
        self.mu = mu / mu.sum() if mu.sum() > 0 else np.array([0.5, 0.5])
        self._mix()

    def damp(self, share):
        for m in self.models:
            m.x[1] *= share
        self._mix()


CLASSES = {"cv": AxisFilter, "singer": Singer, "ca": CA, "alpha_beta": AlphaBeta,
           "holt": Holt, "line": Line, "imm": IMM}
assert set(CLASSES) == set(LABELS) == set(ESTIMATOR_SETTINGS)


def factory(name: str):
    """A make_filter for Predictor: builds estimator ``name`` with the config's settings."""
    if name not in CLASSES:
        raise ValueError(f"unknown estimator {name!r}: choose from {', '.join(NAMES)}")
    cls = CLASSES[name]

    def make(cfg: PredictionConfig):
        if cls is AxisFilter:
            return AxisFilter(cfg)
        return cls(cfg, **cfg.estimators[name])
    make.name = name
    return make
