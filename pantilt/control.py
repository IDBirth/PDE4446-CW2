"""Stage 1 tracking controller: image error in, absolute aim point out.

The firmware takes absolute positions, so the controller keeps the current
command (in degrees from home) and moves it a fraction of the error on every
frame. The command accumulates, so a still object settles on the centre
without an integral term.

On each axis, every frame:

1. Deadband with two thresholds. The axis starts moving when the error exceeds
   ``deadband_in_deg`` and stops below ``deadband_out_deg``, so detection
   jitter does not make the servos hunt.
2. Proportional step: ``1 - exp(-kp_per_s * dt)`` of the error. Using the
   measured ``dt`` keeps the behaviour the same at 15 and 30 fps. ``alpha_max``
   limits the fraction, because a step bigger than the image delay allows
   overshoots.
3. Soft zone: small errors are corrected more gently than large ones.
4. Rate limit and speed-up limit. The servos jump at full speed to whatever
   they are sent, so the smoothing has to happen here. Slowing down is never
   limited.
5. The command is clamped to the soft limits. Clamping the state itself means
   it cannot wind up beyond them.

The gain can follow the object's size in the image (``SizeGain``).

A step is made only for a fresh detection. With no detection the caller does
not call ``step``, and the command stays exactly where it was.
"""
#Controller
from __future__ import annotations

import math
from dataclasses import dataclass, field

from pantilt.config import _from_dict

DT_MIN_S, DT_MAX_S = 1 / 60, 0.2


def _positive(obj, *names: str) -> None:
    for name in names:
        value = getattr(obj, name)
        if not (math.isfinite(value) and value > 0):
            raise ValueError(f"{name} must be a positive number, got {value!r}")


@dataclass
class ControlConfig:
    """The ``control`` section. Values in degrees and seconds."""

    kp_per_s: float = 3.0
    alpha_max: float = 0.12
    deadband_in_deg: float = 0.75
    deadband_out_deg: float = 0.25
    soft_min: float = 0.3
    soft_zone_deg: float = 3.0
    max_rate_deg_s: float = 60.0
    max_speedup_deg: float = 1.3
    move_after_frames: int = 2
    size_gain: bool = True
    size_far: float = 0.08
    size_near: float = 0.20
    gain_far: float = 1.0
    gain_near: float = 1.5
    size_gain_slew_per_s: float = 0.5
    home_rate_deg_s: float = 30.0

    def __post_init__(self) -> None:
        _positive(self, "kp_per_s", "alpha_max", "deadband_in_deg", "soft_zone_deg",
                  "max_rate_deg_s", "max_speedup_deg", "move_after_frames",
                  "home_rate_deg_s", "size_far", "size_near", "gain_far", "gain_near",
                  "size_gain_slew_per_s")
        if self.size_far >= self.size_near:
            raise ValueError("size_far must be smaller than size_near")
        if not 0 <= self.deadband_out_deg <= self.deadband_in_deg:
            raise ValueError("need 0 <= deadband_out_deg <= deadband_in_deg")
        if not 0 < self.soft_min <= 1 or self.alpha_max > 1:
            raise ValueError("soft_min and alpha_max must be in (0, 1]")

    @classmethod
    def from_dict(cls, data: dict) -> "ControlConfig":
        return _from_dict(cls, data, "control")


@dataclass
class RigConfig:
    """The ``rig`` section: how commands relate to camera angles.

    A sign of +1 means a larger command turns the camera right (pan) or up
    (tilt), -1 the opposite, and 0 that it has not been measured yet.
    """

    pan_sign: int = 0
    tilt_sign: int = 0
    pan_deg_per_unit: float = 90.0
    tilt_deg_per_unit: float = 52.0
    pan_delay_s: float = 0.20
    pan_lag_s: float = 0.08
    tilt_delay_s: float = 0.20
    tilt_lag_s: float = 0.11
    pan_limit: float = 0.9
    tilt_limit: float = 0.6
    keepalive_s: float = 0.25
    hold_dither: float = 0.0

    def __post_init__(self) -> None:
        if self.pan_sign not in (-1, 0, 1) or self.tilt_sign not in (-1, 0, 1):
            raise ValueError("rig signs must be -1, 0 (not measured) or 1")
        _positive(self, "pan_deg_per_unit", "tilt_deg_per_unit", "pan_limit", "tilt_limit")
        for name in ("pan_delay_s", "pan_lag_s", "tilt_delay_s", "tilt_lag_s"):
            value = getattr(self, name)
            if not 0 <= value <= 1:         # also refuses NaN
                raise ValueError(f"{name} must be 0 to 1 s, got {value!r}")
        if self.pan_limit > 1 or self.tilt_limit > 1:
            raise ValueError("rig limits are command units and cannot exceed 1")

    @property
    def signs_known(self) -> bool:
        return self.pan_sign != 0 and self.tilt_sign != 0

    @classmethod
    def from_dict(cls, data: dict) -> "RigConfig":
        return _from_dict(cls, data, "rig")


def object_size(bbox, width: int, height: int, radius: float | None = None) -> float:
    """How much of the frame the object fills: the larger of width and height shares.

    For a round object the fitted circle is used, which does not shrink when a
    finger covers part of the ball.
    """
    w, h = (2 * radius, 2 * radius) if radius else bbox[2:]
    return max(w / width, h / height)


class SizeGain:
    """Scales the gain with the object's size in the image.

    The idea comes from dynamicTrackingGainLocked in the earlier AMDetector
    gimbal project: interpolate between two gains by fill ratio, and limit how
    fast the result changes. Two things differ:

    * The direction. There, small objects first got the HIGHER gain, and a
      field test found that wrong (its app.yaml, V4.6.1.07): small boxes
      jitter more for their size, so the gimbal overshot. On this rig's first
      recorded runs, near balls also moved faster in angle and lagged more at
      a low gain. So near objects get the higher gain here.
    * The sizes. A ping-pong ball filled 8 to 20% of the frame height in those
      runs, so the old 10 to 45% would have left it at one end of the scale.

    A near object also allows more overshoot before its centre leaves the
    middle of its own disc. The delay limits the gain all the same, whatever
    the size: the largest gain must be one that does not swing.
    """

    def __init__(self, cfg: ControlConfig) -> None:
        self.cfg = cfg
        self.scale = 1.0
        self._started = False

    def reset(self) -> None:
        """New object: start from its own size, not the old one's (neutral until then)."""
        self.scale, self._started = 1.0, False

    def update(self, size: float | None, dt: float) -> float:
        cfg = self.cfg
        if not cfg.size_gain:
            self.scale, self._started = 1.0, False
        elif size is not None and math.isfinite(size) and size > 0:
            share = (size - cfg.size_far) / (cfg.size_near - cfg.size_far)
            share = min(max(share, 0.0), 1.0)
            wanted = cfg.gain_far + (cfg.gain_near - cfg.gain_far) * share
            if self._started:
                # A bad size on one frame must not kick the rig.
                most = cfg.size_gain_slew_per_s * min(max(dt, 0.0), DT_MAX_S)
                wanted = self.scale + max(-most, min(most, wanted - self.scale))
            self.scale, self._started = wanted, True
        return self.scale


@dataclass
class AxisStep:
    """What one axis did on one frame (for the overlay and the log)."""

    step_deg: float = 0.0
    in_deadband: bool = False
    rate_limited: bool = False
    at_limit: bool = False


class AxisController:
    """The control law for one axis. ``command_deg`` is its state."""

    def __init__(self, cfg: ControlConfig, limit_deg: float) -> None:
        self.cfg = cfg
        self.limit_deg = limit_deg
        self.command_deg = 0.0
        self._active = False
        self._last_step = 0.0

    def rest(self) -> None:
        """Forget the motion in progress; the command stays where it is."""
        self._active = False
        self._last_step = 0.0

    def step(self, error_deg: float, dt: float, gain: float = 1.0) -> AxisStep:
        """One frame. ``gain`` multiplies the proportional gain and its cap."""
        cfg = self.cfg
        if not math.isfinite(error_deg) or not math.isfinite(dt):
            raise ValueError(f"non-finite control input: error {error_deg!r}, dt {dt!r}")
        dt = min(max(dt, DT_MIN_S), DT_MAX_S)
        size = abs(error_deg)
        if size > cfg.deadband_in_deg:
            self._active = True
        elif size < cfg.deadband_out_deg:
            self._active = False
        info = AxisStep()
        if not self._active:
            info.in_deadband = True
            self._last_step = 0.0
            return info

        alpha = min(1 - math.exp(-cfg.kp_per_s * gain * dt), min(cfg.alpha_max * gain, 1.0))
        soft = cfg.soft_min + (1 - cfg.soft_min) * min(size / cfg.soft_zone_deg, 1.0)
        wanted = alpha * soft * size
        # Speeding up starts from the last step, or from rest after a reversal.
        same_way = self._last_step * error_deg > 0
        allowed = min(cfg.max_rate_deg_s * dt,
                      (abs(self._last_step) if same_way else 0.0) + cfg.max_speedup_deg)
        info.rate_limited = wanted > allowed
        step = math.copysign(min(wanted, allowed), error_deg)

        before = self.command_deg
        self.command_deg = max(-self.limit_deg, min(self.limit_deg, before + step))
        info.at_limit = self.command_deg != before + step
        info.step_deg = self._last_step = self.command_deg - before
        return info


@dataclass
class ControlStep:
    """Both axes for one frame."""

    pan: AxisStep = field(default_factory=AxisStep)
    tilt: AxisStep = field(default_factory=AxisStep)
    gain_scale: float = 1.0

    @property
    def flags(self) -> str:
        names = []
        if self.pan.in_deadband and self.tilt.in_deadband:
            names.append("DEADBAND")
        if self.pan.rate_limited or self.tilt.rate_limited:
            names.append("RATE")
        if self.pan.at_limit or self.tilt.at_limit:
            names.append("LIMIT")
        return "+".join(names)


class Controller:
    """Both axes, and the conversion from degrees to command units."""

    def __init__(self, cfg: ControlConfig, rig: RigConfig) -> None:
        self.cfg = cfg
        self.rig = rig
        self.size_gain = SizeGain(cfg)
        self.pan = AxisController(cfg, rig.pan_limit * rig.pan_deg_per_unit)
        self.tilt = AxisController(cfg, rig.tilt_limit * rig.tilt_deg_per_unit)

    def step(self, yaw_deg: float, pitch_deg: float, dt: float,
             size: float | None = None, gain: float = 1.0) -> ControlStep:
        """Move towards an object ``yaw_deg`` right of and ``pitch_deg`` above centre.

        ``size`` is its share of the frame (see ``object_size``), if known.
        ``gain`` multiplies the configured gain.
        """
        if not (math.isfinite(yaw_deg) and math.isfinite(pitch_deg)):
            raise ValueError("non-finite control error")     # neither axis has moved
        scale = self.size_gain.update(size, dt)
        return ControlStep(self.pan.step(yaw_deg, dt, scale * gain),
                           self.tilt.step(pitch_deg, dt, scale * gain), scale)

    def rest(self) -> None:
        """The object is lost, or control is off: hold the command."""
        self.pan.rest()
        self.tilt.rest()

    def ramp_home(self, dt: float) -> bool:
        """Move one step towards home. Returns True once there."""
        self.rest()
        most = self.cfg.home_rate_deg_s * min(max(dt, 0.0), DT_MAX_S)
        for axis in (self.pan, self.tilt):
            axis.command_deg -= max(-most, min(most, axis.command_deg))
        return self.pan.command_deg == 0.0 and self.tilt.command_deg == 0.0

    def at_home(self) -> None:
        """The board has restarted, so the rig is physically at home."""
        self.rest()
        self.pan.command_deg = self.tilt.command_deg = 0.0

    @property
    def command(self) -> tuple[float, float]:
        """The aim point in command units (-1 .. 1)."""
        rig = self.rig
        # With unmeasured signs, show +1. The engine will not arm a real rig then.
        return ((rig.pan_sign or 1) * self.pan.command_deg / rig.pan_deg_per_unit,
                (rig.tilt_sign or 1) * self.tilt.command_deg / rig.tilt_deg_per_unit)
