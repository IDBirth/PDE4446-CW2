"""Show object detection live from a webcam or a recorded video, and tune it.

    python -m pantilt.tools.detect                        # webcam 0, ping-pong ball
    python -m pantilt.tools.detect --source clip.mp4      # a recorded video
    python -m pantilt.tools.detect --tune                 # with HSV sliders

Keys:
    q / Esc   quit
    m         show or hide the detection mask
    space     pause / resume (detection keeps running on the paused frame,
              so the sliders can be tuned on a still image)
    s         save the tuned values to config/tuned.yaml (with --tune)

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
from pantilt.detection import ColourBlobDetector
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


def main(argv: list[str] | None = None) -> int:
    config = load_config()
    colour_objects = [name for name, obj in config["objects"].items()
                      if obj.get("detector") == "colour"]

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", help="webcam index or video file (default: from config)")
    parser.add_argument("--object", default=colour_objects[0], choices=colour_objects,
                        help="object profile to detect")
    parser.add_argument("--tune", action="store_true", help="show HSV tuning sliders")
    parser.add_argument("--loop", action="store_true", help="loop a video file")
    parser.add_argument("--fast", action="store_true",
                        help="process a video file as fast as possible, not in real time")
    args = parser.parse_args(argv)

    cam_cfg = CameraConfig.from_dict(config["camera"])
    profile = ColourProfile.from_dict(config["objects"][args.object])
    detector = ColourBlobDetector(profile)

    source = open_source(args.source if args.source is not None else cam_cfg.source,
                         cam_cfg.width, cam_cfg.height, cam_cfg.fps,
                         realtime=not args.fast, loop=args.loop)
    camera = CameraModel(source.width, source.height, cam_cfg.hfov_deg, cam_cfg.vfov_deg)
    print(f"Source: {source.width}x{source.height} at {source.fps:.0f} FPS. "
          f"Object: {profile.label}. Press q to quit.")

    if args.tune:
        create_sliders(profile)
    cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)

    fps = FpsMeter()
    show_mask = args.tune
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
                read_sliders(profile)

            result = detector.detect(frame.image)
            if not paused:
                frames += 1
                found += result.best is not None
                detect_ms.append(result.elapsed_ms)

            extra = ["PAUSED"] if paused else []
            view = draw_overlay(frame.image, camera, result, title=profile.label,
                                fps=fps.tick(), extra_lines=extra)
            if show_mask and result.mask is not None:
                view = mask_inset(view, result.mask)
            cv2.imshow(WINDOW, view)

            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break
            if key == ord("m"):
                show_mask = not show_mask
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
