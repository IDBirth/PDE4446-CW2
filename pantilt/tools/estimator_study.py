"""Compare predictive estimators on recorded runs, inside the real control loop.

    python -m pantilt.tools.estimator_study data/logs/<run> ... [--held-out N]

Every estimator replaces the Kalman filter in pantilt/prediction.py and runs
inside the same Predictor (rig model, gating, coasting) and the same
controller, so only the estimator differs. Each one's settings are tuned on
all runs but the held-out one (the last by default), which then scores it.

The estimators (one angle each; the predictor runs two):

  in_use        the constant-velocity Kalman filter with the settings in
                config/default.yaml, chosen so a still object is not led
  cv_kalman     the same filter, with its settings tuned here
  alpha_beta    alpha-beta filter: fixed gains, the CV filter's steady state
  ca_kalman     constant-acceleration Kalman filter (adds acceleration)
  singer        Singer model: acceleration that fades with time constant tau
  imm           interacting multiple models: a "still" and a "moving" CV filter
  holt          Holt's double exponential smoothing (level and trend)
  regression    straight line fitted to the last N measurements
  smith_only    no prediction of the object, only the rig model (lead 0)
  no_rig_model  CV Kalman on the image error alone: ignores the rig's turning

Scores:
  open loop     error of the predicted image error 0.25 s ahead (recorded)
  closed loop   centring error with the simulated rig, as modelled, and with
                the rig 60 ms slower and moving 20% more than modelled
  still         largest lead on a still object with 0.06 deg noise
  stop          overshoot after a 40 deg/s sweep stops dead
  us            time per update on this computer
"""

from __future__ import annotations

import argparse
import itertools
import math
import time
from dataclasses import replace

import numpy as np

from pantilt.bag import Bag
from pantilt.config import load_config
from pantilt.control import ControlConfig, Controller, RigConfig
from pantilt.prediction import AxisFilter, AxisModel, PredictionConfig, Predictor
from pantilt.tools import predict_eval as pe


class Base:
    """Shared members: a state vector whose first entries are angle and velocity."""

    def __init__(self, cfg: PredictionConfig, **params) -> None:
        self.cfg = cfg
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
    """A linear Kalman filter with angle measured; subclasses give F and Q."""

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
    def model(self, dt):
        q = self.params["q"] ** 2
        return (np.array([[1, dt], [0, 1]]),
                q * np.array([[dt ** 3 / 3, dt ** 2 / 2], [dt ** 2 / 2, dt]]))


class CA(Kalman):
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
    def start(self, angle):
        self.x = np.array([angle, 0.0])

    def advance(self, dt):
        self.dt = max(dt, 1e-3)
        self.x[0] += self.x[1] * dt

    def correct(self, angle):
        r = angle - self.x[0]
        self.x[0] += self.params["alpha"] * r
        self.x[1] += self.params["beta"] * r / self.dt


class Holt(AlphaBeta):
    """Holt's linear trend: smooth the level, then the trend of the level."""

    def correct(self, angle):
        a, b = self.params["alpha"], self.params["beta"]
        level = self.x[0] + a * (angle - self.x[0])          # x[0] already advanced
        trend = (level - (self.x[0] - self.x[1] * self.dt)) / self.dt
        self.x[1] += b * (trend - self.x[1])
        self.x[0] = level


class Regression(Base):
    """Least-squares straight line through the last n measurements."""

    def start(self, angle):
        self.t = 0.0
        self.points = [(0.0, angle)]
        self.x = np.array([angle, 0.0])

    def advance(self, dt):
        self.t += dt
        self.x[0] += self.x[1] * dt

    def correct(self, angle):
        self.points = (self.points + [(self.t, angle)])[-self.params["n"]:]
        if len(self.points) < 3:
            self.x = np.array([angle, 0.0])
            return
        t, y = np.array(self.points).T
        slope, intercept = np.polyfit(t - self.t, y, 1)
        self.x = np.array([intercept, slope])


class IMM(Base):
    """Interacting multiple models (Blom and Bar-Shalom 1988): still and moving."""

    def __init__(self, cfg, **params):
        super().__init__(cfg, **params)
        p = params["switch"]
        self.trans = np.array([[1 - p, p], [p, 1 - p]])
        self.models = [CV(cfg, q=params["q_still"], r=params["r"]),
                       CV(cfg, q=params["q_move"], r=params["r"])]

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


class NoLead(CV):
    def lead(self, seconds):
        return 0.0


class NoRigPredictor(Predictor):
    """The same predictor, but blind to the rig: it never hears of a command."""

    def sent(self, t, pan_deg, tilt_deg):
        pass


def factory(cls, **params):
    def make(cfg):
        return cls(cfg, **params)
    make.params = params
    return make


GRIDS = {
    "in_use": (CV, {"q": [100], "r": [0.6]}),        # config/default.yaml, not tuned here
    "cv_kalman": (CV, {"q": [60, 100, 250, 500], "r": [0.3, 0.6]}),
    "alpha_beta": (AlphaBeta, {"alpha": [0.5, 0.7, 0.9], "beta": [0.05, 0.15, 0.3]}),
    "ca_kalman": (CA, {"q": [300, 1000, 3000, 10000], "r": [0.3, 0.6]}),
    "singer": (Singer, {"tau": [0.1, 0.3, 1.0], "sigma": [100, 300, 1000], "r": [0.3, 0.6]}),
    "imm": (IMM, {"q_still": [2, 10], "q_move": [250, 1000], "switch": [0.02, 0.1],
                  "r": [0.3, 0.6]}),
    "holt": (Holt, {"alpha": [0.5, 0.7, 0.9], "beta": [0.1, 0.3, 0.5]}),
    "regression": (Regression, {"n": [4, 6, 9, 12]}),
    "smith_only": (NoLead, {"q": [100], "r": [0.6]}),
    "no_rig_model": (CV, {"q": [60, 100, 250, 500], "r": [0.3, 0.6]}),
}
SHARES = (0.6, 0.8, 1.0)
SPOILED = {"slower": 0.06, "moves": 1.2}


def closed(segs, rig, cfg, make, name, **spoil):
    if name == "no_rig_model":
        original = pe.make_predictor
        pe.make_predictor = lambda c, r, m=AxisFilter: NoRigPredictor(
            c, (r.pan_delay_s, r.tilt_delay_s), (r.pan_lag_s, r.tilt_lag_s), m)
        try:
            return pe.closed_loop(segs, rig, cfg, cfg.kp_per_s, True, make_filter=make, **spoil)
        finally:
            pe.make_predictor = original
    return pe.closed_loop(segs, rig, cfg, cfg.kp_per_s, True, make_filter=make, **spoil)


def synthetic(cfg, rig, make, path, noise=0.0, seconds=5.0, seed=0):
    """The pan error over time for an object on ``path`` (a function of t)."""
    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, 1 / 30)
    obj = np.array([path(x) for x in t]) + rng.normal(0, noise, len(t))
    seg = np.column_stack([t, obj, rng.normal(0, noise, len(t)), 0 * t + 0.12, 0 * t, 0 * t])
    errors = []
    control = Controller(ControlConfig(kp_per_s=cfg.kp_per_s, alpha_max=0.04 * cfg.kp_per_s,
                                       size_gain=False),
                         replace(rig, pan_sign=1, tilt_sign=1, pan_limit=1, tilt_limit=1,
                                 pan_deg_per_unit=1000, tilt_deg_per_unit=1000))
    p = pe.make_predictor(cfg, rig, make)
    axis = AxisModel(rig.pan_delay_s, rig.pan_lag_s)
    leads = []
    for row in seg:
        err = row[1] - axis.at(row[0])
        errors.append(err)
        aim = p.update(row[0], (err, row[2]))
        leads.append(aim.target[0] - aim.angle[0])
        control.step(aim.target[0] - control.pan.command_deg,
                     aim.target[1] - control.tilt.command_deg, 1 / 30, None)
        axis.sent(row[0] + pe.SEND_S, control.pan.command_deg)
        p.sent(row[0] + pe.SEND_S, control.pan.command_deg, control.tilt.command_deg)
    return np.array(errors), np.array(leads)


def score(segs, rig, cfg, make, name):
    a = closed(segs, rig, cfg, make, name)
    b = closed(segs, rig, cfg, make, name, **SPOILED)
    return a, b, a["rms"] + b["rms"] + 5 * (a["lost_pct"] + b["lost_pct"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+")
    parser.add_argument("--held-out", type=int, default=-1, help="index of the test run")
    parser.add_argument("--only", nargs="*", help="estimators to run (default: all)")
    args = parser.parse_args(argv)
    config = load_config()
    rig = RigConfig.from_dict(config["rig"])
    base = PredictionConfig.from_dict(config["prediction"])
    runs = []
    for folder in args.runs:
        print(f"Measuring the camera's motion in {folder} ...", flush=True)
        bag = Bag(folder)
        runs.append((bag, pe.segments(bag, "ping_pong_ball")))
    test = [runs.pop(args.held_out)]
    train_segs = [s for _, part in runs for s in part]
    test_segs = [s for _, part in test for s in part]
    print(f"tuning on {len(train_segs)} stretches, testing on {len(test_segs)} "
          f"({sum(s[-1, 0] - s[0, 0] for s in test_segs):.0f} s)\n", flush=True)

    rows = []
    for name, (cls, grid) in GRIDS.items():
        if args.only and name not in args.only:
            continue
        best = None
        for values in itertools.product(*grid.values()):
            params = dict(zip(grid, values))
            shares = {"smith_only": (0.0,), "in_use": (base.lead_share,)}.get(name, SHARES)
            for share in shares:
                cfg = replace(base, lead_share=share)
                make = factory(cls, **params)
                total = score(train_segs, rig, cfg, make, name)[2]
                if best is None or total < best[0]:
                    best = (total, params, share)
        _, params, share = best
        cfg, make = replace(base, lead_share=share), factory(cls, **params)
        a, b, _ = score(test_segs, rig, cfg, make, name)
        ol = np.nan
        if name != "no_rig_model":
            e = pe.open_loop(test, cfg, rig, make)["Kalman prediction"]
            ol = float(np.sqrt((e ** 2).mean()))
        _, still = synthetic(cfg, rig, make, lambda t: 0.0, noise=0.06, seed=1)
        stop, _ = synthetic(cfg, rig, make, lambda t: min(40 * max(t - 0.5, 0), 60))
        p = make(cfg)
        p.start(0.0)
        t0 = time.perf_counter()
        for i in range(2000):
            p.advance(1 / 30)
            p.correct(math.sin(i / 10))
            p.lead(0.28)
        us = (time.perf_counter() - t0) / 2000 * 1e6 * 2          # two axes
        rows.append((name, params, share, ol, a, b, float(np.abs(still[10:]).max()),
                     float(max(0.0, -stop[60:].min())), us))
        print(f"{name:<13} lead {share:.1f} {params}", flush=True)

    print("\nHeld-out run. Closed loop: RMS / median / p95 deg, % of frames out of view.")
    print(f"{'estimator':<13} {'open loop':>9}  {'as modelled':<24} {'slower, +20%':<24} "
          f"{'still':>5} {'stop':>5} {'us':>5}")
    for name, params, share, ol, a, b, still, stop, us in rows:
        fmt = lambda r: (f"{r['rms']:4.2f} {r['median']:4.2f} {r['p95']:4.1f} "
                         f"{r['lost_pct']:4.1f}%")
        print(f"{name:<13} {ol:9.2f}  {fmt(a):<24} {fmt(b):<24} {still:5.2f} {stop:5.1f} "
              f"{us:5.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
