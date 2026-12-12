"""Track an object live with the pan-tilt rig.

    python -m pantilt.tools.track --dry-run               # no rig: nothing is sent
    python -m pantilt.tools.track                         # the rig, starts disarmed
    python -m pantilt.tools.track --c phone_coco          # Object C = another profile
    python -m pantilt.tools.track --dry-run --source clip.mp4
    python -m pantilt.tools.track --ab 20      # prediction on and off every 20 s
    python -m pantilt.tools.track --estimator singer
    python -m pantilt.tools.track --ab 15 --estimators all   # off, then each estimator

Compare them afterwards with: python -m pantilt.tools.compare data/logs/<run>
The estimators are listed in pantilt/estimators.py.

Measure the axis signs first: python -m pantilt.tools.rig_steptest --save

Keys:
    a         arm the motors / disarm them (the rig holds)
    space     STOP: disarm at once and hold
    h         ramp home, then disarm
    1  2  3   switch to Object A, B or C (ping-pong ball, stress ball, phone)
    -  =      lower / raise the gain
    k         prediction on or off
    e         next estimator (cv, singer, ca, alpha_beta, holt, line, imm)
    z         size-based gain on or off (near objects get more gain)
    w         pause or resume the recording of the camera's video
    m         show or hide the detection mask
    q / Esc   ramp home and quit

Opening the port restarts the board, which moves the rig to its home position.
Every run is recorded under data/logs/: the camera's video, every command and
every reply on one clock (see pantilt/bag.py). Look at it afterwards with

    python -m pantilt.tools.bag info        (or delay, or play)

The video takes roughly 100 MB a minute; --no-video leaves it out.
"""

from __future__ import annotations

import argparse
import math
import time
from dataclasses import asdict

import cv2

from pantilt.camera import open_source
from pantilt.config import CameraConfig, load_config
from pantilt.control import ControlConfig, Controller, RigConfig
from pantilt.detection import make_detector
from pantilt.engine import Engine
from pantilt.estimators import LABELS, NAMES
from pantilt.geometry import CameraModel
from pantilt.metrics import FpsMeter
from pantilt.overlay import draw_overlay, mask_inset, put_text
from pantilt.prediction import PredictionConfig, Predictor
from pantilt.runlog import RunLog
from pantilt.serial_link import DryRunLink, RigLink, RigLinkError

WINDOW = "Tracking"
# The gain keys stop at 8. On the rig (9 Dec run) the prediction gain was
# raised to 12 for two minutes: the commands then swung about 3.6 deg three
# times a second, at the speed limit on 9 frames in 10. At 6 they did not.
KP_MIN, KP_MAX = 0.5, 8.0
CAMERA_TIMEOUT_S = 3.0
AMBER, RED, GREEN = (0, 180, 255), (0, 0, 255), (0, 220, 0)
MAGENTA = (255, 0, 255)


SLOT_KEYS = {ord("1"): "A", ord("2"): "B", ord("3"): "C"}


class Slots:
    """Objects A, B and C, with one detector each.

    A detector is built when its object is first used; ``main`` builds all
    three at start, so a missing model file or a bad setting shows before
    the run rather than at a switch, and switching is instant (the phone's
    network takes a moment to load). An object whose detector cannot be
    built is reported and refused; the others still work.
    """

    def __init__(self, config: dict, a: str, b: str, c: str = "phone") -> None:
        self.config = config
        self.names = {"A": a, "B": b, "C": c}
        self._made: dict = {}
        self._errors: dict[str, str] = {}
        self.active = "A"

    def problem(self, slot: str) -> str | None:
        """Build the slot's detector if needed. Returns why it cannot be used, if so."""
        if slot not in self._made and slot not in self._errors:
            try:
                self._made[slot] = make_detector(self.config["objects"][self.names[slot]])
            except (OSError, ValueError, KeyError, cv2.error) as exc:
                self._errors[slot] = str(exc) or type(exc).__name__
        return self._errors.get(slot)

    def select(self, slot: str):
        problem = self.problem(slot)
        if problem:
            raise ValueError(f"object {slot} ({self.names[slot]}): {problem}")
        self.active = slot
        return self._made[slot][1]

    def describe(self, slot: str) -> str:
        """The slot's key, object and detector, for the start-up listing."""
        problem = self.problem(slot)
        key = "ABC".index(slot) + 1
        if problem:
            return f"  {key}  {slot}: {self.names[slot]}  UNAVAILABLE: {problem}"
        return f"  {key}  {self._made[slot][0].label}  [{self.names[slot]}]"

    @property
    def name(self) -> str:
        return self.names[self.active]

    @property
    def label(self) -> str:
        return self._made[self.active][0].label


def handle_key(key: int, engine: Engine, slots: Slots, log: RunLog) -> str | None:
    """Apply one key press. Returns a message for the user, if any."""
    if key == ord("a"):
        if engine.armed or engine.homing:
            engine.disarm()
            return "disarmed, holding"
        refused = engine.arm()
        return f"cannot arm: {refused}" if refused else "ARMED"
    if key == ord(" "):
        engine.disarm("stop key")
        return "STOPPED, holding"
    if key == ord("h"):
        engine.home()
        return "going home"
    if key in SLOT_KEYS:
        slot = SLOT_KEYS[key]
        problem = slots.problem(slot)
        if problem:
            return f"object {slot} ({slots.names[slot]}) is unavailable: {problem}"
        engine.set_detector(slots.select(slot))
        log.event(f"object {slot}: {slots.name}")
        return f"object {slot}: {slots.name}"
    if key in (ord("-"), ord("=")):
        step = 0.5 if key == ord("=") else -0.5
        if engine.predicting:
            p = engine.predictor.cfg
            old, p.kp_per_s = p.kp_per_s, min(KP_MAX, max(KP_MIN, p.kp_per_s + step))
            log.event(f"prediction kp_per_s {old:g} -> {p.kp_per_s:g}")
            return f"prediction gain {p.kp_per_s:g}"
        cfg = engine.controller.cfg
        old = cfg.kp_per_s
        cfg.kp_per_s = min(KP_MAX, max(KP_MIN, old + step))
        # The per-frame cap follows the gain, or raising it would do nothing.
        cfg.alpha_max *= cfg.kp_per_s / old
        log.event(f"kp_per_s {old:g} -> {cfg.kp_per_s:g}, alpha_max {cfg.alpha_max:.3f}")
        return f"gain {cfg.kp_per_s:g}"
    if key == ord("k"):
        if engine.predictor is None:
            return "no predictor"
        engine.predicting = not engine.predicting
        log.event(f"prediction {'on' if engine.predicting else 'off'}")
        return f"prediction {'on' if engine.predicting else 'off'}"
    if key == ord("e"):
        if engine.predictor is None:
            return "no predictor"
        name = NAMES[(NAMES.index(engine.predictor.estimator) + 1) % len(NAMES)] \
            if engine.predictor.estimator in NAMES else NAMES[0]
        engine.predictor.use(name)
        log.event(f"estimator {name}")
        off = "" if engine.predicting else " (prediction is off: k)"
        return f"estimator {name}: {LABELS[name]}{off}"
    if key == ord("z"):
        cfg = engine.controller.cfg
        cfg.size_gain = not cfg.size_gain
        log.event(f"size gain {'on' if cfg.size_gain else 'off'}")
        return f"size gain {'on' if cfg.size_gain else 'off'}"
    if key == ord("w"):
        log.recording = not log.recording
        log.event(f"recording {'on' if log.recording else 'off'}")
        return f"recording {'on' if log.recording else 'off'}"
    return None


def gain_text(engine: Engine, result) -> str:
    cfg = engine.controller.cfg
    kp = engine.predictor.cfg.kp_per_s if engine.predicting else cfg.kp_per_s
    mode = engine.predictor.estimator if engine.predicting else "P"
    size = f"size {100 * result.size:.0f}%" if result.size else "size -"
    if not cfg.size_gain:
        return f"{mode} gain {kp:g} (size gain off)   {size}"
    scale = engine.controller.size_gain.scale
    return f"{mode} gain {kp:g} x {scale:.2f} = {kp * scale:.1f}   {size}"


def draw_prediction(view, camera: CameraModel, result) -> None:
    """Mark where the object is expected to be when a command takes effect."""
    if not result.predicting or result.aim is None:
        return
    centre, focal = camera.centre, (camera.fx, camera.fy)
    off = [math.radians(max(-60.0, min(60.0, a - p)))
           for a, p in zip(result.aim.target, result.pose)]
    x = int(round(centre[0] + focal[0] * math.tan(off[0])))
    y = int(round(centre[1] - focal[1] * math.tan(off[1])))
    cv2.drawMarker(view, (x, y), MAGENTA, cv2.MARKER_TILTED_CROSS, 18, 2, cv2.LINE_AA)


def draw(result, camera, slots: Slots, engine: Engine, stats, fps: float, log: RunLog,
         message: str, show_mask: bool):
    pan, tilt = result.command
    flags = result.control.flags if result.control else ""
    rtt = f"{stats.last_rtt_s * 1000:.0f} ms" if stats.last_rtt_s else "-"
    view = draw_overlay(
        result.frame.image, camera, result.detection,
        title=f"[{slots.active}] {slots.label}", fps=fps,
        extra_lines=[
            f"cmd  pan {pan:+.3f}  tilt {tilt:+.3f}   {result.mode} {flags}",
            f"link {result.link_state}  sent {stats.sent}  OK {stats.acked}  "
            f"missed {stats.timeouts}  reply {rtt}",
            gain_text(engine, result),
        ])
    draw_prediction(view, camera, result)
    h, w = view.shape[:2]
    state, colour = ("HOMING", AMBER) if engine.homing else (
        ("ARMED", RED) if engine.armed else ("DISARMED", GREEN))
    if result.link_state == "dry-run":
        state += " (DRY RUN)"
    put_text(view, state, (w - 190, 24), colour, 0.6)
    if log.recording:
        put_text(view, "REC", (w - 190, 48), RED, 0.6)
    if message:
        put_text(view, message, (10, h - 34), AMBER)
    put_text(view, "a arm  space STOP  h home  1/2/3 object  -/= gain  k predict  e estimator  "
             "z size  w rec  q quit", (10, h - 12), scale=0.42)
    if show_mask and result.detection.mask is not None:
        view = mask_inset(view, result.detection.mask)
    return view


OFF = "off"


def parse_conditions(text: str) -> list[str]:
    """``all`` or a comma list of ``off`` and estimator names, for --estimators."""
    names = [OFF, *NAMES] if text.strip() == "all" else [
        n.strip() for n in text.split(",") if n.strip()]
    bad = [n for n in names if n != OFF and n not in NAMES]
    if bad:
        raise ValueError(f"unknown: {', '.join(bad)} (use off, all or {', '.join(NAMES)})")
    if len(names) < 2 or len(set(names)) != len(names):
        raise ValueError("give at least two different conditions")
    return names


class AbSwitch:
    """Moves to the next condition every ``period_s`` of armed time.

    A condition is ``off`` (plain P control) or an estimator's name. Without
    a list it switches the prediction on and off.
    """

    def __init__(self, period_s: float, conditions: list[str] | None = None) -> None:
        self.period_s = period_s
        self.conditions = conditions
        self._index = 0
        self._armed_s = 0.0
        self._last: float | None = None

    def start(self, engine: Engine, log: RunLog | None = None) -> str | None:
        """Apply the first condition."""
        if not self.conditions or engine.predictor is None:
            return None
        self._index = 0
        return self._apply(engine, log)

    def update(self, engine: Engine, t: float, log: RunLog) -> str | None:
        dt = 0.0 if self._last is None else min(max(t - self._last, 0.0), 0.2)
        self._last = t
        if not engine.armed or engine.predictor is None:
            return None
        self._armed_s += dt
        if self._armed_s < self.period_s:
            return None
        self._armed_s = 0.0
        if not self.conditions:
            engine.predicting = not engine.predicting
            text = f"A/B: prediction {'on' if engine.predicting else 'off'}"
            log.event(text)
            return text
        self._index = (self._index + 1) % len(self.conditions)
        return self._apply(engine, log)

    def _apply(self, engine: Engine, log: RunLog | None) -> str:
        name = self.conditions[self._index]
        if name == OFF:
            engine.predicting = False
            text = "A/B: prediction off"
        else:
            if engine.predictor.estimator != name:
                engine.predictor.use(name)
            engine.predicting = True
            text = f"A/B: {name} ({LABELS[name]})"
        if log is not None:
            log.event(text)
        return text


def run(source, engine: Engine, slots: Slots, log: RunLog, show: bool = True,
        max_frames: int | None = None, ab: AbSwitch | None = None) -> None:
    """The main loop: one engine step per frame, then draw and handle keys."""
    fps = FpsMeter()
    show_mask, message, message_until = False, "", 0.0
    frames, last_frame_at = 0, time.monotonic()
    if show:
        cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)
    while max_frames is None or frames < max_frames:
        frame = source.read(timeout=0.2) if source.live else source.read()
        now = time.monotonic()
        if frame is None:
            engine.idle()                # the rig holds
            if not source.live or now - last_frame_at > CAMERA_TIMEOUT_S:
                print("End of video." if not source.live else "The camera stopped.")
                return
            # Keys must still work while the camera is stalled.
            if show and (cv2.waitKey(1) & 0xFF) == ord(" "):
                engine.disarm("stop key")
            continue
        last_frame_at = now
        frames += 1
        start = time.perf_counter()
        if ab is not None:
            switched = ab.update(engine, frame.t, log)
            if switched:
                print(switched)
                message, message_until = switched, now + 2.5
        result = engine.step(frame)
        stats = engine.link.stats
        log.write(result, slots.name, stats, (time.perf_counter() - start) * 1000,
                  time.monotonic() if source.live else None)
        for event in result.events:
            print(f"  {event}")
        if not show:
            continue
        if now > message_until:
            message = ""
        cv2.imshow(WINDOW, draw(result, engine.camera, slots, engine, stats, fps.tick(), log,
                                message, show_mask))
        key = cv2.waitKey(1) & 0xFF
        if key in (ord("q"), 27):
            return
        if key == ord("m"):
            show_mask = not show_mask
        elif key != 255:
            reply = handle_key(key, engine, slots, log)
            if reply:
                print(reply)
                message, message_until = reply, now + 2.5


def main(argv: list[str] | None = None) -> int:
    config = load_config()
    objects = list(config["objects"])
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="do not open the serial port")
    parser.add_argument("--port", help="serial port (default: auto-detect)")
    parser.add_argument("--source", help="camera index, 'auto' or a video file")
    parser.add_argument("--a", default="ping_pong_ball", choices=objects, help="Object A")
    parser.add_argument("--b", default="stress_ball", choices=objects, help="Object B")
    parser.add_argument("--c", default="phone", choices=objects, help="Object C")
    parser.add_argument("--kp", type=float, help="starting gain without prediction (default: from config)")
    parser.add_argument("--predict-kp", type=float, help="starting gain while predicting")
    parser.add_argument("--no-predict", action="store_true",
                        help="start with the Kalman prediction off (plain P control)")
    parser.add_argument("--estimator", choices=NAMES,
                        help="estimator that predicts (default: from config, cv)")
    parser.add_argument("--ab", type=float, metavar="SECONDS",
                        help="switch the prediction on and off every SECONDS of armed time")
    parser.add_argument("--estimators", metavar="LIST",
                        help="with --ab: rotate through these instead, e.g. 'all' or "
                             "'off,cv,singer' (off is plain P control)")
    parser.add_argument("--no-size-gain", action="store_true",
                        help="start with the size-based gain off")
    parser.add_argument("--no-tuned", action="store_true",
                        help="ignore tuned colours (the rig's measured signs are kept)")
    parser.add_argument("--no-video", action="store_true", help="do not record the video")
    parser.add_argument("--keepalive", type=float,
                        help="seconds between resends of an unchanged target")
    parser.add_argument("--dither", type=float,
                        help="nudge resends by this much so the servos stay powered (try 0.002)")
    parser.add_argument("--no-window", action="store_true", help="run without a display")
    parser.add_argument("--frames", type=int, help="stop after this many frames")
    args = parser.parse_args(argv)
    if args.no_tuned:
        config["objects"] = load_config(tuned_path=None)["objects"]

    cam_cfg = CameraConfig.from_dict(config["camera"])
    control = ControlConfig.from_dict(config.get("control", {}))
    rig = RigConfig.from_dict(config.get("rig", {}))
    if args.kp is not None:
        if not KP_MIN <= args.kp <= KP_MAX:
            parser.error(f"--kp must be between {KP_MIN} and {KP_MAX}")
        control.alpha_max *= args.kp / control.kp_per_s
        control.kp_per_s = args.kp

    prediction = PredictionConfig.from_dict(config.get("prediction", {}))
    if args.predict_kp is not None:
        if not KP_MIN <= args.predict_kp <= KP_MAX:
            parser.error(f"--predict-kp must be between {KP_MIN} and {KP_MAX}")
        prediction.kp_per_s = args.predict_kp
    if args.no_predict:
        prediction.enabled = False
    if args.estimator:
        prediction.estimator = args.estimator
    conditions = None
    if args.estimators is not None:
        if args.ab is None:
            parser.error("--estimators needs --ab SECONDS")
        try:
            conditions = parse_conditions(args.estimators)
        except ValueError as exc:
            parser.error(f"--estimators: {exc}")
    if args.no_size_gain:
        control.size_gain = False

    source_name = args.source if args.source is not None else cam_cfg.source
    source = open_source(source_name, cam_cfg.width, cam_cfg.height, cam_cfg.fps,
                         realtime=not args.no_window)
    if not source.live and not args.dry_run:
        source.close()
        parser.error("a video file cannot steer the rig: add --dry-run")
    print(f"Source: {getattr(source, 'name', source_name)} "
          f"{source.width}x{source.height} at {source.fps:.0f} FPS")

    if args.dry_run:
        link = DryRunLink()
    else:
        if args.keepalive is not None:
            rig.keepalive_s = args.keepalive
        if args.dither is not None:
            rig.hold_dither = args.dither
        link = RigLink(args.port, keepalive_s=rig.keepalive_s, hold_dither=rig.hold_dither,
                       tap=lambda *a, **k: log.bag.write(*a, **k) if log else None)
        print("Opening the port. The board restarts and the rig goes to its home position.")
    log = None
    try:
        link.open()
    except RigLinkError as exc:
        print(exc)
        source.close()
        return 1

    camera = CameraModel(source.width, source.height, cam_cfg.hfov_deg, cam_cfg.vfov_deg)
    predictor = Predictor(prediction, (rig.pan_delay_s, rig.tilt_delay_s),
                          (rig.pan_lag_s, rig.tilt_lag_s))
    engine = Engine(camera, Controller(control, rig), link, predictor)
    slots = Slots(config, args.a, args.b, args.c)
    print("Objects (switch with the number keys):")
    for slot in slots.names:
        print(slots.describe(slot))
    if slots.problem("A"):
        print("Object A must work to start.")
        link.close()
        source.close()
        return 1
    try:
        engine.set_detector(slots.select("A"))
        log = RunLog(slots.name, {
            "link": "dry-run" if args.dry_run else link.stats.port,
            "source": str(source_name), "control": asdict(control), "rig": asdict(rig),
            "prediction": asdict(prediction),
            "objects": {s: config["objects"][n] for s, n in slots.names.items()},
            "tuned_colours": not args.no_tuned})
        log.recording = source.live and not args.no_video
        ab = None
        if args.ab is not None:
            if args.ab < 5:
                parser.error("--ab needs at least 5 seconds")
            ab = AbSwitch(args.ab, conditions)
            if conditions:
                ab.start(engine, log)
                print(f"A/B test: {', '.join(conditions)}, the next every {args.ab:g} s "
                      "while armed.")
            else:
                print(f"A/B test: prediction switches every {args.ab:g} s while armed.")
        print(f"Prediction ({predictor.estimator}: {LABELS[predictor.estimator]}) "
              f"{'on, gain' if engine.predicting else 'off; P gain'} "
              f"{prediction.kp_per_s if engine.predicting else control.kp_per_s:g} "
              "(k switches it, e changes the estimator)")
        if not rig.signs_known:
            print("The axis signs are not measured yet, so the rig cannot be armed. "
                  "Run: python -m pantilt.tools.rig_steptest --save")
        run(source, engine, slots, log, show=not args.no_window, max_frames=args.frames, ab=ab)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        try:
            engine.shutdown()
        finally:
            link.close()
            source.close()
            cv2.destroyAllWindows()
            if log is not None:
                summary = log.close()
                print(f"\nLog: {log.folder}")
                for name, value in summary.items():
                    print(f"  {name}: {value}")
                print(f"Compare the conditions: "
                      f"python -m pantilt.tools.compare {log.folder}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
