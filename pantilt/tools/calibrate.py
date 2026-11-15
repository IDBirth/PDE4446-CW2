"""Calibrate an object's colour range in the current lighting, then save it.

    python -m pantilt.tools.calibrate                       # the C270, ping-pong ball
    python -m pantilt.tools.calibrate --lighting in_lab     # label the record
    python -m pantilt.tools.calibrate --source clip.mp4 --auto   # testing

Run it where the tracker will run, under the light it will run in, then start
the tracker or the detection viewer: both read config/tuned.yaml.

A window guides you through three steps:

1. Object. Hold the ball over the small circle in the middle of the frame
   and press Space. For 6 s keep it over the circle while moving it slowly
   from close to the camera out to arm's length and back, so the ball is
   sampled at every distance it will be tracked at (its colour changes with
   distance: a near ball is over-exposed and looks paler and yellower).
2. Background. Put the ball out of sight and press Space. For 4 s show
   everything that will be in view while tracking: your hand, open and
   closed, moving around the frame.
3. Review. The new range runs live, with its mask in the corner, and the
   window shows how much of the ball it keeps, how much background gets
   through, and how the detector did on the sampled frames. Press s to save,
   r to start again, or q to quit without saving.

Saving writes the range to config/tuned.yaml and adds a line to
data/calibration/calibrations.csv recording when, where and how well each
calibration worked.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from pathlib import Path

import cv2
import numpy as np

from pantilt.calibration import Check, Fit, calibrate, disc_pixels, subsample
from pantilt.camera import open_source
from pantilt.config import CameraConfig, ColourProfile, load_config, save_tuned_object
from pantilt.detection import ColourBlobDetector
from pantilt.geometry import CameraModel
from pantilt.overlay import draw_overlay, mask_inset, put_text

WINDOW = "Calibrate"
REPO_ROOT = Path(__file__).resolve().parents[2]
LOG_PATH = REPO_ROOT / "data" / "calibration" / "calibrations.csv"
LOG_COLUMNS = ["time", "lighting", "object", "camera", "hsv_low", "hsv_high", "object_kept",
               "background_passed", "quality", "object_found", "object_frames",
               "false_detections", "background_frames", "notes"]
GREEN, AMBER, RED, WHITE = (0, 200, 0), (0, 190, 255), (0, 0, 255), (255, 255, 255)

# A disc on the background (grey wall, white desk) has almost no saturation.
# Frames where the target disc looks like that are left out of the object
# sample, because the ball was not over the target.
MIN_OBJECT_SATURATION = 30

# In the check, an object detection counts if its centre is this close to the
# target: the ball was held over the target, at sizes up to ~50 px in radius.
TARGET_RADIUS = 60


class Calibrator:
    """Collects the object and background samples, step by step.

    States: ready_object -> object -> ready_background -> background -> done.
    Space starts each sampling step. With ``autostart`` each step starts by
    itself ``auto_wait_s`` after the previous one ends (for testing with a
    video file, where the wait stands for the time taken to put the ball
    away). ``now`` is a time in seconds.
    """

    def __init__(self, size: tuple[int, int], object_s: float = 6.0,
                 background_s: float = 4.0, target_radius: int | None = None,
                 frame_step: int = 2, pixel_step: int = 4, autostart: bool = False,
                 auto_wait_s: float = 0.0):
        width, height = size
        self.centre = (width / 2, height / 2)
        # 6 px at 640x480. The disc must fit inside the ball at every distance
        # it is sampled at: the 40 mm ball is about 8 px in radius at 2 m. A
        # 17 px disc only fitted a near ball, so far balls were never sampled,
        # and a near, over-exposed ball (hue 23, S 60) set a range that missed
        # the far ball (hue 20, S 100).
        self.radius = target_radius or max(4, round(min(width, height) * 0.0125))
        self.object_s, self.background_s = object_s, background_s
        self.frame_step, self.pixel_step = frame_step, pixel_step
        self.autostart, self.auto_wait_s = autostart, auto_wait_s
        self.reset()

    def reset(self) -> None:
        self.state = "ready_object"
        self.since: float | None = None
        self.object_pixels: list[np.ndarray] = []
        self.background_pixels: list[np.ndarray] = []
        self.object_frames: list[np.ndarray] = []
        self.background_frames: list[np.ndarray] = []
        self.skipped = 0          # object-step frames with the target on the background
        self._count = 0

    @property
    def done(self) -> bool:
        return self.state == "done"

    def press(self, key: str, now: float) -> None:
        if key == "space" and self.state in ("ready_object", "ready_background"):
            self.state, self.since = self.state.replace("ready_", ""), now
        elif key == "redo":
            self.reset()

    def progress(self, now: float) -> float:
        """Fraction of the current sampling step done (0 when not sampling)."""
        if self.state == "object":
            return min(1.0, (now - self.since) / self.object_s)
        if self.state == "background":
            return min(1.0, (now - self.since) / self.background_s)
        return 0.0

    def frame(self, image_bgr: np.ndarray, now: float) -> None:
        if self.since is None:
            self.since = now
        if (self.autostart and self.state.startswith("ready_")
                and now - self.since >= self.auto_wait_s):
            self.press("space", now)
        if self.state not in ("object", "background"):
            return
        # A step of d seconds samples the frames in [start, start + d).
        if self.state == "object" and now - self.since >= self.object_s:
            self.state, self.since = "ready_background", now
            return
        if self.state == "background" and now - self.since >= self.background_s:
            self.state = "done"
            return
        self._count += 1
        hsv = cv2.cvtColor(cv2.GaussianBlur(image_bgr, (5, 5), 0), cv2.COLOR_BGR2HSV)
        keep_frame = self._count % self.frame_step == 0
        if self.state == "object":
            disc = disc_pixels(hsv, self.centre, self.radius)
            if np.median(disc[:, 1]) < MIN_OBJECT_SATURATION:
                self.skipped += 1
            else:
                self.object_pixels.append(disc)
                if keep_frame:
                    self.object_frames.append(image_bgr.copy())
        else:
            self.background_pixels.append(subsample(hsv, self.pixel_step))
            if keep_frame:
                self.background_frames.append(image_bgr.copy())

    def samples(self) -> tuple[np.ndarray, np.ndarray]:
        if not self.object_pixels:
            raise ValueError("no object pixels: the ball was never over the circle")
        if not self.background_pixels:
            raise ValueError("no background pixels: the background step has not run")
        return np.concatenate(self.object_pixels), np.concatenate(self.background_pixels)


INSTRUCTIONS = {
    "ready_object": ["Step 1/2: hold the ball over the small circle and press Space.",
                     "For 6 s move it slowly from close to arm's length and back."],
    "object": ["Sampling the ball: keep it over the small circle while you",
               "move it slowly from close to the camera to arm's length and back."],
    "ready_background": ["Step 2/2: put the ball out of sight.",
                         "Press Space, then show your hand moving around for 4 s."],
    "background": ["Sampling the background: move your hand around the frame,",
                   "open and closed. Keep the ball out of sight."],
}


def draw_step(image: np.ndarray, cal: Calibrator, now: float) -> np.ndarray:
    view = image.copy()
    centre = (int(cal.centre[0]), int(cal.centre[1]))
    if cal.state in ("ready_object", "object"):
        colour = GREEN if cal.state == "object" else AMBER
        cv2.circle(view, centre, cal.radius, colour, 1)
        cv2.circle(view, centre, cal.radius * 6, colour, 1)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):        # aiming marks
            cv2.line(view, (centre[0] + dx * cal.radius * 2, centre[1] + dy * cal.radius * 2),
                     (centre[0] + dx * cal.radius * 5, centre[1] + dy * cal.radius * 5),
                     colour, 1)
    for i, line in enumerate(INSTRUCTIONS.get(cal.state, [])):
        put_text(view, line, (10, 24 + 22 * i), AMBER if cal.state.startswith("ready") else WHITE)
    progress = cal.progress(now)
    if progress:
        h, w = view.shape[:2]
        cv2.rectangle(view, (10, h - 18), (10 + int((w - 20) * progress), h - 8), GREEN, -1)
    if cal.state == "object" and cal.skipped:
        put_text(view, f"{cal.skipped} frames skipped: the circle was not on the ball",
                 (10, 70), RED)
    return view


def append_log(path: Path, lighting: str, object_name: str, camera: str, fit: Fit,
               check: Check, notes: str = "", now: dt.datetime | None = None) -> Path:
    """Add one calibration to the CSV log, creating it with a header if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new:
            writer.writerow(LOG_COLUMNS)
        writer.writerow([(now or dt.datetime.now()).isoformat(timespec="seconds"), lighting,
                         object_name, camera, " ".join(map(str, fit.hsv_low)),
                         " ".join(map(str, fit.hsv_high)), f"{fit.object_kept:.4f}",
                         f"{fit.background_passed:.6f}", fit.quality, check.object_found,
                         check.object_frames, check.false_detections,
                         check.background_frames, notes])
    return path


def main(argv: list[str] | None = None) -> int:
    config = load_config()
    colour_objects = [name for name, obj in config["objects"].items()
                      if obj.get("detector") == "colour"]
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--object", default=colour_objects[0], choices=colour_objects)
    parser.add_argument("--source", help="camera index, 'auto' or a video file "
                                         "(default: from config, which finds the C270)")
    parser.add_argument("--lighting", default="", choices=["", "in_lab", "out_of_lab"],
                        help="where this calibration is done, for the record")
    parser.add_argument("--notes", default="", help="free text for the record, e.g. the lamp used")
    parser.add_argument("--object-seconds", type=float, default=6.0)
    parser.add_argument("--background-seconds", type=float, default=4.0)
    parser.add_argument("--auto", action="store_true",
                        help="no window or keys: start each step after --auto-wait seconds "
                             "and save unless the fit is poor (for testing with a video file)")
    parser.add_argument("--auto-wait", type=float, default=0.5, help=argparse.SUPPRESS)
    parser.add_argument("--tuned", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--log", type=Path, default=LOG_PATH, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    cam_cfg = CameraConfig.from_dict(config["camera"])
    base = ColourProfile.from_dict(config["objects"][args.object])
    source = open_source(args.source if args.source is not None else cam_cfg.source,
                         cam_cfg.width, cam_cfg.height, cam_cfg.fps, realtime=False)
    camera_name = getattr(source, "name", None) or str(args.source)
    print(f"Calibrating {base.label} with {camera_name} "
          f"({source.width}x{source.height}).")
    cal = Calibrator((source.width, source.height), args.object_seconds,
                     args.background_seconds, autostart=args.auto, auto_wait_s=args.auto_wait)
    camera = CameraModel(source.width, source.height, cam_cfg.hfov_deg, cam_cfg.vfov_deg)

    result = None                      # (fit, check, profile) once fitted
    try:
        while True:
            frame = source.read()
            if frame is None:
                print("No more frames." if not source.live else "No frame from the camera.")
                break
            key = -1
            if result is None:
                cal.frame(frame.image, frame.t)
                if cal.done:
                    obj, bg = cal.samples()
                    result = calibrate(base, obj, bg, cal.object_frames, cal.background_frames,
                                       target=cal.centre, target_radius=TARGET_RADIUS)
                    fit, check, profile = result
                    print("Fit:   " + fit.summary())
                    print("Check: " + check.summary())
                    if cal.skipped:
                        print(f"({cal.skipped} object frames were skipped: the circle was "
                              f"not on the ball)")
                    if args.auto:
                        break
                    detector = ColourBlobDetector(profile)
                if not args.auto:
                    cv2.imshow(WINDOW, draw_step(frame.image, cal, frame.t))
            else:
                fit, check, profile = result
                det_result = detector.detect(frame.image)
                view = draw_overlay(frame.image, camera, det_result, title="Review: " + base.label,
                                    extra_lines=[fit.summary()[:70], check.summary()[:70],
                                                 "s: save   r: redo   q: quit without saving"])
                cv2.imshow(WINDOW, mask_inset(view, det_result.mask))
            if not args.auto:
                key = cv2.waitKey(1) & 0xFF
            if key in (27, ord("q")):
                print("Quit without saving.")
                return 1
            if key == 32:
                cal.press("space", frame.t)
            if key == ord("r"):
                cal.reset()
                result = None
                print("Starting again.")
            if key == ord("s") and result is not None:
                break
    finally:
        source.close()
        if not args.auto:
            cv2.destroyAllWindows()

    if result is None:
        print("Calibration did not finish.", file=sys.stderr)
        return 2
    fit, check, profile = result
    if fit.quality == "poor":
        print("The ball and the background overlap in this light, so the range was not "
              "saved. More even light on the ball (a lamp behind the camera) or a plainer "
              "background should help.", file=sys.stderr)
        return 1
    path = save_tuned_object(args.object, profile.to_dict(),
                             **({"tuned_path": args.tuned} if args.tuned else {}))
    log = append_log(args.log, args.lighting, args.object, camera_name, fit, check, args.notes)
    print(f"Saved to {path} and recorded in {log}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
