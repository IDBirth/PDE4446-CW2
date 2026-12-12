"""Kalman prediction of where the object will be when a command takes effect.

A command shows in the image about a quarter of a second after it is sent
(measured from the recorded runs: delay plus servo lag). Steering to where
the object IS therefore always arrives late, and raising the gain makes the
rig swing, because it keeps correcting for movement it has already ordered.

Two things fix that, and both need to know where the camera points:

* ``RigModel`` works out where the camera points now from the commands sent:
  each command acts ``delay_s`` later, through a first-order lag ``lag_s``.
* ``AimFilter`` is a Kalman filter on the object's WORLD angle: the image
  error plus the camera's angle. The rig's own turning drops out of that sum,
  so the velocity it estimates is the object's and not the rig's.

Every frame:  aim = predicted world angle at (now + delay + lag)
              error to steer by = aim - command

The second line also removes the overshoot: what has been commanded counts
at once, before the image shows it. If the model is a little wrong, the rig
still settles on the object: at rest the modelled angle equals the command,
so the error to steer by is just the image error.

The filter is a constant-velocity Kalman filter per axis, written out because
it is two states. The predicted movement is multiplied by ``lead_share``:
a hand reverses, and on the recorded runs the full constant-velocity lead was
worse than a shortened one. Speeds below ``still_deg_s`` count as zero (and
larger ones lose that much), so the noise on a still object does not move the
rig.

A detection far from the prediction is ignored once (a false detection), and
believed when the next frame agrees with it. Missed frames are bridged with
the prediction for at most ``coast_s``, then the rig holds.

Other estimators (Singer, constant acceleration, alpha-beta, Holt, line fit,
IMM) can replace the filter: ``estimator`` in the config, or Predictor.use.
They are in pantilt/estimators.py.
"""

from __future__ import annotations

import math
from collections import deque
import copy
from dataclasses import dataclass, field

import numpy as np

from pantilt.config import _from_dict


# Settings of the other estimators, tuned on the recorded runs of 25 Nov by
# pantilt/tools/estimator_study.py (docs/estimators.md). "cv" uses
# accel_noise, measure_deg and lead_share of the config itself.
ESTIMATOR_SETTINGS = {
    "cv": {},
    "singer": {"tau": 0.3, "sigma": 100.0, "r": 0.3, "lead_share": 1.0},
    "ca": {"q": 300.0, "r": 0.6, "lead_share": 0.6},
    "alpha_beta": {"alpha": 0.5, "beta": 0.3, "lead_share": 1.0},
    "holt": {"alpha": 0.9, "beta": 0.5, "lead_share": 1.0},
    "line": {"n": 4, "lead_share": 1.0},
    "imm": {"q_still": 10.0, "q_move": 250.0, "switch": 0.1, "r": 0.3, "lead_share": 1.0},
}
AT_MOST_ONE = {"lead_share", "alpha", "beta", "switch"}


@dataclass
class PredictionConfig:
    """The ``prediction`` section. Degrees and seconds."""

    enabled: bool = True
    kp_per_s: float = 6.0
    accel_noise: float = 100.0
    measure_deg: float = 0.6
    lead_share: float = 0.8
    still_deg_s: float = 4.0
    coast_s: float = 0.15
    gate_deg: float = 10.0
    reset_gap_s: float = 0.4
    # When the object is lost, once coast_s has passed:
    #   "hold"    freeze the command;
    #   "follow"  go on along the predicted path for up to follow_s more,
    #             slowing down with time constant follow_decay_s, then hold;
    #   "edge"    follow only if it was last seen beyond edge_deg from the
    #             centre and moving outwards (it left the view), else hold.
    lost: str = "edge"
    follow_s: float = 0.6
    follow_decay_s: float = 0.3
    edge_deg: tuple[float, float] = (15.8, 12.1)
    # Follow only an object seen in this many frames in a row, up to its last
    # sighting: a few frames give no trustworthy speed. On the rig a ball
    # tossed in the air, seen for 4 frames, flung the rig 36 deg up to the
    # ceiling, where it held. 0 follows after any sighting.
    follow_min_frames: int = 15
    # Which estimator predicts, and the settings of each (merged over
    # ESTIMATOR_SETTINGS, so the file need only list what it changes).
    estimator: str = "cv"
    estimators: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.estimator not in ESTIMATOR_SETTINGS:
            raise ValueError(f"estimator must be one of {', '.join(ESTIMATOR_SETTINGS)}, "
                             f"got {self.estimator!r}")
        merged = copy.deepcopy(ESTIMATOR_SETTINGS)
        for name, given in (self.estimators or {}).items():
            if name not in merged:
                raise ValueError(f"unknown estimator in estimators: {name!r}")
            unknown = set(given or {}) - set(merged[name])
            if unknown:
                raise ValueError(f"unknown setting(s) for {name}: {', '.join(sorted(unknown))}")
            for key, value in (given or {}).items():
                ok = isinstance(value, (int, float)) and math.isfinite(value) and value > 0
                ok = ok and (key not in AT_MOST_ONE or value <= 1) and (key != "n" or value >= 3)
                if not ok and not (key == "lead_share" and value == 0):
                    raise ValueError(f"bad {name}.{key}: {value!r}")
                merged[name][key] = int(value) if key == "n" else float(value)
        self.estimators = merged
        for name in ("kp_per_s", "accel_noise", "measure_deg", "gate_deg", "reset_gap_s"):
            value = getattr(self, name)
            if not (math.isfinite(value) and value > 0):
                raise ValueError(f"{name} must be a positive number, got {value!r}")
        if self.lost not in ("hold", "follow", "edge"):
            raise ValueError(f"lost must be 'hold', 'follow' or 'edge', got {self.lost!r}")
        if not (0 <= self.follow_s <= 2 and self.follow_decay_s > 0):
            raise ValueError("need follow_s in 0..2 and follow_decay_s > 0")
        if isinstance(self.follow_min_frames, bool) or not (
                isinstance(self.follow_min_frames, int) and 0 <= self.follow_min_frames <= 300):
            raise ValueError("follow_min_frames must be a whole number of frames, 0..300")
        self.edge_deg = tuple(float(v) for v in self.edge_deg)
        if len(self.edge_deg) != 2 or min(self.edge_deg) <= 0:
            raise ValueError("edge_deg needs two positive angles (pan, tilt)")
        if self.reset_gap_s < self.coast_s:
            raise ValueError("reset_gap_s must cover coast_s")
        if not 0 <= self.lead_share <= 1 or not 0 <= self.coast_s <= 0.5 \
                or not 0 <= self.still_deg_s:
            raise ValueError("need lead_share in 0..1, coast_s in 0..0.5, still_deg_s >= 0")

    @classmethod
    def from_dict(cls, data: dict) -> "PredictionConfig":
        return _from_dict(cls, data, "prediction")


class AxisModel:
    """Where one axis points, from its commands: a pure delay, then a lag."""

    def __init__(self, delay_s: float, lag_s: float) -> None:
        self.delay_s = delay_s
        self.lag_s = lag_s
        self.reset()

    def reset(self, angle: float = 0.0) -> None:
        self.angle = angle          # at time _t
        self._input = angle         # the command acting at time _t
        self._t: float | None = None
        self._waiting: deque = deque()      # (time it starts to act, command)

    def sent(self, t: float, command: float) -> None:
        self._waiting.append((t + self.delay_s, command))

    def at(self, t: float) -> float:
        """The angle at time t. Times must not go backwards (earlier ones are ignored)."""
        if self._t is None:
            self._t = t
        while self._waiting and self._waiting[0][0] <= t:
            start, command = self._waiting.popleft()
            self._advance(start)
            self._input = command
        self._advance(t)
        return self.angle

    def _advance(self, t: float) -> None:
        if t > self._t:
            share = 1 - math.exp(-(t - self._t) / self.lag_s) if self.lag_s > 0 else 1.0
            self.angle += (self._input - self.angle) * share
            self._t = t
        elif self.lag_s <= 0:
            self.angle = self._input


class AxisFilter:
    """Constant-velocity Kalman filter on one world angle.

    Any estimator with the same five members can replace it (Predictor's
    ``make_filter``): start, advance, correct, damp and lead, plus the angle
    and velocity properties. pantilt/tools/estimator_study.py compares
    several.
    """

    name = "cv"

    def __init__(self, cfg: PredictionConfig) -> None:
        self.cfg = cfg
        self.x = np.zeros(2)                # angle, angular velocity
        self.p = np.eye(2)

    def start(self, angle: float) -> None:
        r = self.cfg.measure_deg
        self.x = np.array([angle, 0.0])
        self.p = np.diag([r * r, 30.0 ** 2])        # a hand moves at up to ~30 deg/s

    def advance(self, dt: float) -> None:
        f = np.array([[1.0, dt], [0.0, 1.0]])
        q = self.cfg.accel_noise ** 2 * np.array([[dt ** 3 / 3, dt ** 2 / 2],
                                                  [dt ** 2 / 2, dt]])
        self.x = f @ self.x
        self.p = f @ self.p @ f.T + q

    def correct(self, angle: float) -> None:
        s = self.p[0, 0] + self.cfg.measure_deg ** 2
        k = self.p[:, 0] / s
        self.x = self.x + k * (angle - self.x[0])
        self.p = self.p - np.outer(k, self.p[0])

    def damp(self, share: float) -> None:
        """Keep only ``share`` of the velocity (used while following a lost object)."""
        self.x[1] *= share

    def lead(self, seconds: float) -> float:
        """How far the angle is expected to move in ``seconds``."""
        return float(self.x[1] * seconds)

    @property
    def angle(self) -> float:
        return float(self.x[0])

    @property
    def velocity(self) -> float:
        return float(self.x[1])


@dataclass
class Aim:
    """The prediction for one frame, in degrees from home (right, up)."""

    angle: tuple[float, float]          # filtered world angle now
    velocity: tuple[float, float]       # deg/s
    target: tuple[float, float]         # predicted world angle to point at
    fresh: bool                         # from a detection on this frame
    rejected: bool = False              # a detection was ignored as an outlier
    following: bool = False             # lost: going on along the predicted path

#KAlMEN Filter
class Predictor:
    """The rig model and the filter for both axes."""

    def __init__(self, cfg: PredictionConfig, delays: tuple[float, float],
                 lags: tuple[float, float], make_filter=None) -> None:
        self.cfg = cfg
        self.axes = tuple(AxisModel(d, l) for d, l in zip(delays, lags))
        if make_filter is None:
            self.use(cfg.estimator)
        else:
            self._use(make_filter, getattr(make_filter, "name", "custom"))

    def use(self, name: str) -> None:
        """Switch to estimator ``name`` (pantilt/estimators.py). The object is forgotten."""
        from pantilt.estimators import factory      # it imports this module
        self._use(factory(name), name)

    def _use(self, make_filter, name: str) -> None:
        self.estimator = name
        self.filters = (make_filter(self.cfg), make_filter(self.cfg))
        self.forget()

    # ------------------------------------------------------------- the rig
    def sent(self, t: float, pan_deg: float, tilt_deg: float) -> None:
        """A command was sent (degrees from home)."""
        self.axes[0].sent(t, pan_deg)
        self.axes[1].sent(t, tilt_deg)

    def rig_at_home(self) -> None:
        """The board restarted: it is at home and knows no commands."""
        for axis in self.axes:
            axis.reset()
        self.forget()

    def pose(self, t: float) -> tuple[float, float]:
        return self.axes[0].at(t), self.axes[1].at(t)

    # ---------------------------------------------------------- the object
    def forget(self) -> None:
        """Forget the object (another one was selected, or it was lost)."""
        self._seen_t: float | None = None   # last accepted detection
        self._t: float | None = None        # time the filters are at
        self._odd: tuple[float, float] | None = None
        self._last_error: tuple[float, float] | None = None
        self._leaving = False             # last seen at the edge, moving outwards
        self._run = 0                     # accepted detections in a row, up to the last
        self._gap = False                 # a frame without one since the last

    def update(self, t: float, error_deg: tuple[float, float] | None) -> Aim | None:
        """One frame. None when there is nothing to steer by (hold)."""
        cfg = self.cfg
        pose = self.pose(t)
        keep = cfg.reset_gap_s + (cfg.follow_s if self._leaving and self._trusted() else 0.0)
        if self._seen_t is not None and t - self._seen_t > keep:
            self.forget()
        world = None if error_deg is None else tuple(e + p for e, p in zip(error_deg, pose))
        if self._t is None:
            if world is None:
                return None
            self._start(t, world)
            return self._aim(True)

        dt = max(t - self._t, 0.0)
        self._t = t
        for f in self.filters:
            f.advance(dt)
        rejected = False
        if world is not None:
            miss = math.hypot(*(w - f.angle for w, f in zip(world, self.filters)))
            if miss <= cfg.gate_deg:
                self._odd = None
                self._seen_t = t
                self._run = 1 if self._gap else self._run + 1
                self._gap = False
                for w, f in zip(world, self.filters):
                    f.correct(w)
                self._note_edge(error_deg)
                return self._aim(True)
            if self._odd is not None and math.dist(world, self._odd) <= cfg.gate_deg:
                self._start(t, world)           # twice in the same place: believe it
                return self._aim(True)
            self._odd = world
            rejected = True
        self._gap = True                        # no accepted detection this frame
        lost_for = t - self._seen_t
        if lost_for <= cfg.coast_s:
            return self._aim(False, rejected)
        follow = cfg.lost == "follow" or (cfg.lost == "edge" and self._leaving)
        if follow and self._trusted() and lost_for <= cfg.coast_s + cfg.follow_s:
            share = math.exp(-dt / cfg.follow_decay_s)
            for f in self.filters:
                f.damp(share)
            return self._aim(False, rejected, following=True)
        return None

    def _trusted(self) -> bool:
        """Seen long enough in a row before it went for its speed to be followed."""
        return self._run >= self.cfg.follow_min_frames

    def _note_edge(self, error_deg: tuple[float, float]) -> None:
        """Was the object at the edge of the view and on its way out?"""
        self._leaving = any(abs(e) >= edge and e * f.velocity > 0
                            for e, edge, f in zip(error_deg, self.cfg.edge_deg, self.filters))

    def _start(self, t: float, world: tuple[float, float]) -> None:
        self._t = self._seen_t = t
        self._odd = None
        self._leaving = False
        self._run, self._gap = 1, False
        for w, f in zip(world, self.filters):
            f.start(w)

    def _aim(self, fresh: bool, rejected: bool = False, following: bool = False) -> Aim:
        target = []
        for axis, f in zip(self.axes, self.filters):
            ahead = axis.delay_s + axis.lag_s
            move = f.lead(ahead)
            # Movement slower than still_deg_s counts as standing still.
            move = math.copysign(max(abs(move) - self.cfg.still_deg_s * ahead, 0.0), move)
            target.append(f.angle + move * getattr(f, "lead_share", self.cfg.lead_share))
        return Aim(tuple(f.angle for f in self.filters), tuple(f.velocity for f in self.filters),
                   tuple(target), fresh, rejected, following)
