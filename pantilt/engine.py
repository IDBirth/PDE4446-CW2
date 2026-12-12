"""The tracking loop without any user interface.

``Engine.step(frame)`` runs once per camera frame, on one thread: detect the
object, decide the mode, move the command, send it. It never draws, so the
live tool and the tests drive exactly the same code.

Modes:

    SEARCHING   no object, and none seen since control started or was reset
    ACQUIRING   seen, but not yet on enough consecutive frames to move - 2-3 frames is enough for a ball, but a phone may need 5-10
    TRACKING    following the object
    COASTING    no detection for a moment: following the prediction
    FOLLOWING   lost for longer, and set to go on along the predicted path
    HOLDING     the object was lost: the command is frozen
    HOMING      ramping back to 0 0, then disarming

The engine starts disarmed. While disarmed it detects and reports the error
but sends nothing new; the link keeps resending the last command, so the rig
holds its position.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from pantilt.camera import Frame
from pantilt.control import Controller, ControlStep, object_size
from pantilt.detection.base import DetectionResult
from pantilt.geometry import CameraModel
from pantilt.prediction import Aim, Predictor

SEARCHING, ACQUIRING, TRACKING = "SEARCHING", "ACQUIRING", "TRACKING"
COASTING, FOLLOWING = "COASTING", "FOLLOWING"
HOLDING, HOMING = "HOLDING", "HOMING"


@dataclass
class StepResult:
    """Everything that happened on one frame."""

    frame: Frame
    detection: DetectionResult
    mode: str
    armed: bool
    error_px: tuple[float, float] | None       # (right, up), from the raw detection
    error_deg: tuple[float, float] | None
    command: tuple[float, float]               # command units
    control: ControlStep | None                # None when no step was made
    link_state: str
    events: list[str]
    size: float | None = None                  # share of the frame the object fills
    aim: Aim | None = None                     # the prediction, if there is one
    pose: tuple[float, float] | None = None    # where the model says the camera points
    predicting: bool = False                   # whether the prediction steers
    sent_at: float | None = None               # monotonic time of set_target, if called
    estimator: str = ""                        # the estimator steering, if predicting
    lock: str = ""                             # the CSRT lock's state, if the detector is one


class Engine:
    def __init__(self, camera: CameraModel, controller: Controller, link,
                 predictor: Predictor | None = None) -> None:
        self.camera = camera
        self.controller = controller
        self.link = link
        self.predictor = predictor
        self.predicting = predictor is not None and predictor.cfg.enabled
        self.detector = None
        self._size_cue = True
        self.armed = False
        self.homing = False
        self._seen = 0                  # consecutive frames with a detection
        self._was_tracking = False
        self._last_t: float | None = None
        self._events: list[str] = []
        self._was_up = False

    # ------------------------------------------------------ operator actions 
    def set_detector(self, detector) -> None:
        """Switch object: forget the old target, and leave the rig where it is.

        The detector's own memory (where it last saw its object, which lets
        it keep a weak detection nearby) is cleared too: after time on
        another object it is stale.
        """
        self.detector = detector
        # Whether the object's size in the image tells its distance (a ball's
        # does; a phone's box also changes as it turns), for the size gain.
        self._size_cue = getattr(detector, "size_cue", True)
        reset = getattr(detector, "reset", None)
        if callable(reset):
            reset()
        self.controller.size_gain.reset()
        self._forget()

    def arm(self) -> str | None:
        """Allow motion. Returns the reason if it is refused."""
        state = self.link.stats.state
        if state not in ("ready", "dry-run"):
            return f"the serial link is {state}"
        if state == "ready" and not self.controller.rig.signs_known:
            return "the axis signs are not measured: quit, then run pantilt.tools.rig_steptest --save"
        self._forget()
        self.homing = False
        self.armed = True
        self._events.append("armed")
        return None

    def disarm(self, reason: str = "operator") -> None:
        """Stop moving and hold."""
        if self.armed or self.homing:
            self._events.append(f"disarmed: {reason}")
        self.armed = self.homing = False
        self._forget()

    def home(self) -> None:
        """Ramp home from here, then disarm."""
        if self.link.stats.state in ("ready", "dry-run"):
            self.armed = False
            self.homing = True
            self._forget()
            self._events.append("homing")

    # ------------------------------------------------------------ every frame
    def step(self, frame: Frame) -> StepResult:
        dt = 0.0 if self._last_t is None else frame.t - self._last_t
        self._last_t = frame.t
        started = time.monotonic()
        link_state = self._check_link()

        detection = self.detector.detect(frame.image)
        error_px = error_deg = size = None
        if detection.best is not None:
            x, y = detection.best.cx, detection.best.cy
            if math.isfinite(x) and math.isfinite(y):
                error_px = self.camera.pixel_error(x, y)
                error_deg = self.camera.angle_error(x, y)
                size = object_size(detection.best.bbox, self.camera.width,
                                   self.camera.height, detection.best.radius)

        aim = pose = None
        if self.predictor is not None:
            aim = self.predictor.update(frame.t, error_deg)
            pose = self.predictor.pose(frame.t)
        # A detection the filter ignores does not steer, so it is not "seen".
        seen = error_deg is not None
        if self.predicting and aim is not None and aim.rejected:
            seen = False
        self._seen = self._seen + 1 if seen else 0
        control = sent_at = None
        if self.homing:
            mode = HOMING
            if self.controller.ramp_home(dt):
                self.homing = False
                self._events.append("home")
            sent_at = self._send(frame, started)
        elif not seen:
            if self.predicting and self.armed and self._was_tracking and aim is not None:
                mode = FOLLOWING if aim.following else COASTING
                control, sent_at = self._steer(aim, None, dt, size, frame, started)
            else:
                mode = HOLDING if self._was_tracking else SEARCHING
                self.controller.rest()
        elif self._seen < self.controller.cfg.move_after_frames:
            mode = ACQUIRING
        else:
            mode = TRACKING
            if self.armed:
                self._was_tracking = True
                control, sent_at = self._steer(aim if self.predicting else None, error_deg,
                                               dt, size, frame, started)

        events, self._events = self._events, []
        return StepResult(frame, detection, mode, self.armed, error_px, error_deg,
                          self.controller.command, control, link_state, events, size, aim, pose,
                          self.predicting, sent_at,
                          self.predictor.estimator if self.predicting else "",
                          getattr(self.detector, "lock_state", ""))

    def _steer(self, aim: Aim | None, error_deg, dt: float, size, frame: Frame, started: float):
        """Make one control step and send it: towards the prediction, or the raw error."""
        gain = 1.0
        if aim is not None:
            command = self.controller.pan.command_deg, self.controller.tilt.command_deg
            error_deg = tuple(a - c for a, c in zip(aim.target, command))
            gain = self.predictor.cfg.kp_per_s / self.controller.cfg.kp_per_s
        control = self.controller.step(*error_deg, dt, size if self._size_cue else None, gain)
        return control, self._send(frame, started)

    def _send(self, frame: Frame, started: float) -> float:
        """Send the command and tell the rig model, on the frames' clock."""
        sent_at = time.monotonic()
        self.link.set_target(*self.controller.command)
        # In a dry run the camera does not move, so the model must not either.
        if self.predictor is not None and self.link.stats.state != "dry-run":
            self.predictor.sent(frame.t + sent_at - started, self.controller.pan.command_deg,
                                self.controller.tilt.command_deg)
        return sent_at

    def idle(self) -> None:
        """Call when no frame arrived, so that a dropped link is still noticed."""
        self._check_link()
        self.controller.rest()
        self._seen = 0

    def _check_link(self) -> str:
        """Disarm when the link drops. The board restarts at home on reconnecting."""
        state = self.link.stats.state
        up = state in ("ready", "dry-run")
        if self._was_up and not up:
            self.disarm(f"serial link {state}")
            self.controller.at_home()
            if self.predictor is not None:
                self.predictor.rig_at_home()
            # Replaces the old target, which the link would otherwise resend
            # (one full-speed jump) as soon as the board is back.
            self.link.set_target(*self.controller.command)
        self._was_up = up
        return state

    def _forget(self) -> None:
        self._seen = 0
        self._was_tracking = False
        self.controller.rest()
        if self.predictor is not None:
            self.predictor.forget()

    def shutdown(self, period_s: float = 1 / 30, sleep=time.sleep) -> None:
        """Ramp home (blocking) so that closing the link does not jump there."""
        self.armed = self.homing = False
        while self.link.stats.state in ("ready", "dry-run"):
            done = self.controller.ramp_home(period_s)
            self.link.set_target(*self.controller.command)
            if done:
                return
            sleep(period_s)
