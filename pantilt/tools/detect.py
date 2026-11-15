"""Show object detection live from a webcam or a recorded video, and tune it.

    python -m pantilt.tools.detect                        # webcam 0, ping-pong ball
    python -m pantilt.tools.detect --source clip.mp4      # a recorded video
    python -m pantilt.tools.detect --tune                 # with HSV sliders (colour objects)
    python -m pantilt.tools.detect --object stress_ball   # the football-pattern ball

Keys:
    q / Esc   quit
    m         show or hide the detection mask (small, in the corner)
    v         show the detector's debug view full size (the stress ball's:
              dark pixels blue, accepted patches red, rim points yellow)
    space     pause / resume (detection keeps running on the paused frame,
              so the sliders can be tuned on a still image)
    s         save the tuned values to config/tuned.yaml (with --tune)

Click-to-sample (with --tune): click on the object, or drag a box over it,
and the HSV sliders are set from the colours under the mouse. Pause first
for a steady frame, then fine-tune the sliders and press s.

The overlay shows the detected position, the error from the frame centre in
pixels and degrees, the frame rate and the detection time. No commands are
sent to the rig.
"""

from __future__ import annotations

import argparse
import statistics

import cv2

from pantilt.camera import open_source
from pantilt.config import CameraConfig, ColourProfile, load_config, save_tuned_object
from pantilt.detection import DETECTORS, make_detector
from pantilt.detection.colour import suggest_hsv_range
from pantilt.geometry import CameraModel
from pantilt.metrics import FpsMeter
from pantilt.overlay import draw_overlay, mask_inset

WINDOW = "Detection"
TUNING = "Tuning"

# (trackbar name, profile field, index into the HSV triple or None, maximum)
SLIDERS = [
    ("H low", "hsv_low", 0, 179),
    ("H high", "hsv_high", 0, 179),
    ("S low", "hsv_low", 1, 255),
    ("S high", "hsv_high", 1, 255),
    ("V low", "hsv_low", 2, 255),
    ("V high", "hsv_high", 2, 255),
    ("Min area", "min_area_px", None, 5000),
    ("Min circ %", "min_circularity", None, 100),
    ("Open iters", "open_iters", None, 5),
    ("Close iters", "close_iters", None, 5),
]


def create_sliders(profile: ColourProfile) -> None:
    """Open the tuning window with one slider per detector parameter."""
    cv2.namedWindow(TUNING, cv2.WINDOW_NORMAL)
    for name, field, idx, maximum in SLIDERS:
        value = getattr(profile, field)
        if idx is not None:
            value = value[idx]
        elif field == "min_circularity":
            value = int(round(value * 100))
        cv2.createTrackbar(name, TUNING, int(value), maximum, lambda _: None)


def read_sliders(profile: ColourProfile) -> None:
    """Copy the slider positions into the detector profile."""
    low, high = list(profile.hsv_low), list(profile.hsv_high)
    for name, field, idx, _ in SLIDERS:
        value = cv2.getTrackbarPos(name, TUNING)
        if field == "hsv_low":
            low[idx] = value
        elif field == "hsv_high":
            high[idx] = value
        elif field == "min_circularity":
            profile.min_circularity = value / 100.0
        else:
            setattr(profile, field, value)
    profile.hsv_low, profile.hsv_high = tuple(low), tuple(high)


def set_hsv_sliders(low: tuple[int, int, int], high: tuple[int, int, int]) -> None:
    """Move the six HSV sliders to a new range."""
    for name, field, idx, _ in SLIDERS:
        if field in ("hsv_low", "hsv_high"):
            value = (low if field == "hsv_low" else high)[idx]
            cv2.setTrackbarPos(name, TUNING, int(value))


class Sampler:
    """Mouse handler for click-to-sample: a click or a dragged box on the image."""

    PATCH = 5          # a single click samples an 11 x 11 pixel patch

    def __init__(self) -> None:
        self.start: tuple[int, int] | None = None     # where the drag began
        self.current: tuple[int, int] | None = None   # where the mouse is now
        self.selection: tuple[int, int, int, int] | None = None   # x0, y0, x1, y1

    def on_mouse(self, event, x, y, flags, param) -> None:
        if event == cv2.EVENT_LBUTTONDOWN:
            self.start = self.current = (x, y)
        elif event == cv2.EVENT_MOUSEMOVE and self.start:
            self.current = (x, y)
        elif event == cv2.EVENT_LBUTTONUP and self.start:
            x0, y0 = self.start
            if abs(x - x0) < 3 and abs(y - y0) < 3:            # a click, not a drag
                p = self.PATCH
                self.selection = (x - p, y - p, x + p + 1, y + p + 1)
            else:
                self.selection = (min(x, x0), min(y, y0), max(x, x0) + 1, max(y, y0) + 1)
            self.start = self.current = None

    def take(self) -> tuple[int, int, int, int] | None:
        """Return a finished selection once, then forget it."""
        selection, self.selection = self.selection, None
        return selection

    def draw(self, image) -> None:
        """Show the box being dragged."""
        if self.start and self.current:
            cv2.rectangle(image, self.start, self.current, (255, 255, 0), 1)


def sample_hsv(image, selection, profile: ColourProfile):
    """HSV pixels inside the selection, blurred like the detector blurs them."""
    h, w = image.shape[:2]
    x0, y0, x1, y1 = selection
    x0, x1 = max(0, x0), min(w, x1)
    y0, y1 = max(0, y0), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        return None
    k = profile.blur_ksize | 1
    blurred = cv2.GaussianBlur(image, (k, k), 0) if profile.blur_ksize > 1 else image
    return cv2.cvtColor(blurred[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)


def main(argv: list[str] | None = None) -> int:
    config = load_config()
    objects = [name for name, obj in config["objects"].items()
               if obj.get("detector", "colour") in DETECTORS]

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", help="webcam index, 'auto' (finds the C270) or a video "
                                         "file (default: from config)")
    parser.add_argument("--object", default=objects[0], choices=objects,
                        help="object to detect")
    parser.add_argument("--tune", action="store_true",
                        help="show HSV tuning sliders (colour objects only)")
    parser.add_argument("--loop", action="store_true", help="loop a video file")
    parser.add_argument("--fast", action="store_true",
                        help="process a video file as fast as possible, not in real time")
    args = parser.parse_args(argv)

    cam_cfg = CameraConfig.from_dict(config["camera"])
    profile, detector = make_detector(config["objects"][args.object])
    if args.tune and not isinstance(profile, ColourProfile):
        parser.error(f"--tune is for colour objects; {args.object} uses the "
                     f"{profile.detector} detector")

    source = open_source(args.source if args.source is not None else cam_cfg.source,
                         cam_cfg.width, cam_cfg.height, cam_cfg.fps,
                         realtime=not args.fast, loop=args.loop)
    camera = CameraModel(source.width, source.height, cam_cfg.hfov_deg, cam_cfg.vfov_deg)
    name = getattr(source, "name", None)
    if name:
        print(f"Camera: {name} (index {source.index})")
    print(f"Source: {source.width}x{source.height} at {source.fps:.0f} FPS. "
          f"Object: {profile.label}. Press q to quit.")

    cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)
    sampler = Sampler()
    if args.tune:
        create_sliders(profile)
        cv2.setMouseCallback(WINDOW, sampler.on_mouse)
        print("Click on the object (or drag a box over it) to set the HSV range.")

    fps = FpsMeter()
    show_mask = args.tune
    full_debug = False
    paused = False
    frame = None
    detect_ms: list[float] = []
    frames = found = 0

    try:
        while True:
            if not paused or frame is None:
                frame = source.read()
                if frame is None:
                    print("End of video." if not source.live else "No frame from camera.")
                    break
            if args.tune:
                selection = sampler.take()
                if selection is not None:
                    pixels = sample_hsv(frame.image, selection, profile)
                    if pixels is not None:
                        low, high = suggest_hsv_range(pixels)
                        set_hsv_sliders(low, high)
                        print(f"Sampled {pixels.shape[0] * pixels.shape[1]} px: "
                              f"HSV low {list(low)}, high {list(high)}")
                read_sliders(profile)

            result = detector.detect(frame.image)
            if not paused:
                frames += 1
                found += result.best is not None
                detect_ms.append(result.elapsed_ms)

            extra = ["PAUSED"] if paused else []
            base = frame.image
            if full_debug and result.mask is not None:
                base = (result.mask if result.mask.ndim == 3
                        else cv2.cvtColor(result.mask, cv2.COLOR_GRAY2BGR))
            view = draw_overlay(base, camera, result, title=profile.label,
                                fps=fps.tick(), extra_lines=extra)
            if show_mask and not full_debug and result.mask is not None:
                view = mask_inset(view, result.mask)
            sampler.draw(view)
            cv2.imshow(WINDOW, view)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break
            if key == ord("m"):
                show_mask = not show_mask
            elif key == ord("v"):
                full_debug = not full_debug
            elif key == ord(" "):
                paused = not paused
            elif key == ord("s") and args.tune:
                path = save_tuned_object(args.object, profile.to_dict())
                print(f"Saved {args.object} to {path}")
    finally:
        source.close()
        cv2.destroyAllWindows()

    if frames:
        print(f"{frames} frames, object found in {100.0 * found / frames:.1f}%, "
              f"detection median {statistics.median(detect_ms):.2f} ms, "
              f"max {max(detect_ms):.2f} ms.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
