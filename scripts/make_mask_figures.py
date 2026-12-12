"""Draw the README's figures of the ping-pong ball's mask, from the in-lab clips.

    .venv/bin/python scripts/make_mask_figures.py

Writes two images to docs/images/:

* mask_viewer.jpg: what the detection viewer shows while the colour range is
  tuned (`detect --tune`, mask on with `m`): the overlay and, bottom right,
  the mask.
* mask_debugging.jpg: the same frames thresholded with the range used on the
  rig, and with one setting wrong at a time, showing what each mistake looks
  like in the mask.

Only the colour range changes between columns; blur, morphology and the
shape checks stay as they were on the rig. Frames come from the committed
in-lab clips, where only the arm and the lab are in view.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from pantilt.config import ColourProfile, load_config  # noqa: E402
from pantilt.detection import ColourBlobDetector  # noqa: E402
from pantilt.geometry import CameraModel  # noqa: E402
from pantilt.overlay import GREEN, RED, WHITE, draw_overlay, mask_inset, put_text  # noqa: E402

CLIPS = REPO / "data" / "dataset" / "in_lab" / "clips"
OUT = REPO / "docs" / "images"

# The ping-pong ball's settings on the rig on 12 Dec (the run's meta.json):
# the range was tuned by hand in the lab with `detect --tune`.
RIG = dict(hsv_low=[0, 44, 202], hsv_high=[38, 255, 255], min_area_px=103,
           min_circularity=0.35, open_iters=0, close_iters=2)

# (column title, what it shows, the range)
COLUMNS = [
    ("Range used on the rig", "H 0-38, S >= 44, V >= 202", RIG["hsv_low"], RIG["hsv_high"]),
    ("S floor too low", "S >= 5: the pale hand joins the ball", [0, 5, 202], [38, 255, 255]),
    ("V floor too low", "V >= 97: plant pots and boxes pass", [0, 44, 97], [38, 255, 255]),
    ("V floor too high", "V >= 245: only the highlight is left", [0, 44, 245], [38, 255, 255]),
]

# (clip, frame, caption). The A frames are in the stretch with only the arm
# in view; the N clip is the lab with no ball.
FRAMES = [
    ("A_ping_pong_ball_01", 450, "Ball held up, arm in view"),
    ("A_ping_pong_ball_01", 560, "Ball at arm's length"),
    ("N_no_object_01", 9, "No ball: the lab"),
]


def profile(low, high) -> ColourProfile:
    """default.yaml's settings (tuned.yaml is left out), with the rig's and this range."""
    base = dict(load_config(tuned_path=None)["objects"]["ping_pong_ball"])
    base.update(RIG, hsv_low=list(low), hsv_high=list(high))
    return ColourProfile.from_dict(base)


def read_frame(clip: str, index: int) -> np.ndarray:
    cap = cv2.VideoCapture(str(CLIPS / f"{clip}.mp4"))
    cap.set(cv2.CAP_PROP_POS_FRAMES, index)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise SystemExit(f"cannot read frame {index} of {clip}")
    return frame


def detect(prof: ColourProfile, frame: np.ndarray):
    detector = ColourBlobDetector(prof)
    detector.detect(frame)              # the first call is slow; time the second
    detector.reset()
    return detector.detect(frame)


def read_clip(clip: str, first: int = 0, last: int | None = None) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(CLIPS / f"{clip}.mp4"))
    frames, index = [], 0
    while True:
        ok, frame = cap.read()
        if not ok or (last is not None and index > last):
            break
        if index >= first:
            frames.append(frame)
        index += 1
    cap.release()
    return frames


def score(prof: ColourProfile, ball_frames, empty_frames) -> list[str]:
    """Run the detector through the clips in order, as live, and count."""
    rig = ColourBlobDetector(profile(RIG["hsv_low"], RIG["hsv_high"]))
    test = ColourBlobDetector(prof)
    on_ball = elsewhere = 0
    for frame in ball_frames:
        ref, det = rig.detect(frame).best, test.detect(frame).best
        if det is not None:
            if ref is not None and np.hypot(det.cx - ref.cx, det.cy - ref.cy) < 20:
                on_ball += 1
            else:
                elsewhere += 1
    test.reset()
    false = sum(test.detect(frame).best is not None for frame in empty_frames)
    first = f"on the ball {on_ball}/{len(ball_frames)}"
    if elsewhere:
        first += f", elsewhere {elsewhere}"
    return [first, f"false {false}/{len(empty_frames)} without the ball"]


def mask_tile(result, ref, scale: float) -> np.ndarray:
    """The mask, with the detection drawn on it: green on the ball, red elsewhere."""
    tile = cv2.cvtColor(result.mask, cv2.COLOR_GRAY2BGR)
    det = result.best
    if det is None:
        put_text(tile, "NO TARGET", (12, tile.shape[0] - 16), RED, 0.9)
    else:
        on_ball = ref is not None and np.hypot(det.cx - ref.cx, det.cy - ref.cy) < 20
        colour = GREEN if on_ball else RED
        r = int(round(det.radius or max(det.bbox[2], det.bbox[3]) / 2)) + 8
        cv2.circle(tile, (int(round(det.cx)), int(round(det.cy))), r, colour, 3, cv2.LINE_AA)
        put_text(tile, "ball" if on_ball else "WRONG TARGET", (12, tile.shape[0] - 16),
                 colour, 0.9)
    return cv2.resize(tile, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


def label(width: int, lines: list[str], height: int = 46) -> np.ndarray:
    strip = np.full((height, width, 3), 40, np.uint8)
    for i, text in enumerate(lines):
        put_text(strip, text, (8, 18 + 20 * i), WHITE, 0.5)
    return strip


def mask_viewer(camera: CameraModel) -> np.ndarray:
    prof = profile(RIG["hsv_low"], RIG["hsv_high"])
    views = []
    for clip, index, _ in FRAMES[:2]:
        frame = read_frame(clip, index)
        result = detect(prof, frame)
        view = draw_overlay(frame, camera, result, title=prof.label)
        views.append(mask_inset(view, result.mask))
    gap = np.full((views[0].shape[0], 8, 3), 255, np.uint8)
    return np.hstack([views[0], gap, views[1]])


def join(tiles: list[np.ndarray], axis: int, gap: int = 4) -> np.ndarray:
    """Stack images with white gaps between them (axis 1: side by side)."""
    out = tiles[0]
    for tile in tiles[1:]:
        shape = (out.shape[0], gap, 3) if axis == 1 else (gap, out.shape[1], 3)
        out = np.concatenate([out, np.full(shape, 255, np.uint8), tile], axis=axis)
    return out


def mask_debugging() -> np.ndarray:
    scale = 0.5
    width = int(640 * scale)
    # Counted over the whole stretch with only the arm in view (frames
    # 380-670 of the ball clip) and the whole no-ball clip.
    ball_frames = read_clip("A_ping_pong_ball_01", 380, 670)
    empty_frames = read_clip("N_no_object_01")
    scores = [score(profile(low, high), ball_frames, empty_frames)
              for _, _, low, high in COLUMNS]
    for (title, _, _, _), lines in zip(COLUMNS, scores):
        print(f"  {title}: {'; '.join(lines)}")

    header = join([label(width, ["Camera"])]
                  + [label(width, [title, note]) for title, note, _, _ in COLUMNS], axis=1)
    rows = [header]
    for clip, index, caption in FRAMES:
        frame = read_frame(clip, index)
        ref = detect(profile(RIG["hsv_low"], RIG["hsv_high"]), frame).best
        image = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        put_text(image, caption, (8, image.shape[0] - 12), WHITE, 0.5)
        tiles = [image] + [mask_tile(detect(profile(low, high), frame), ref, scale)
                           for _, _, low, high in COLUMNS]
        rows.append(join(tiles, axis=1))
    footer = join([label(width, [f"Counted over {len(ball_frames)} frames with",
                                 f"the ball and {len(empty_frames)} without it"])]
                  + [label(width, lines) for lines in scores], axis=1)
    rows.append(footer)
    return join(rows, axis=0)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    camera = CameraModel(640, 480, 45.2, 34.7)
    for name, image in (("mask_viewer.jpg", mask_viewer(camera)),
                        ("mask_debugging.jpg", mask_debugging())):
        path = OUT / name
        cv2.imwrite(str(path), image, [cv2.IMWRITE_JPEG_QUALITY, 88])
        print(f"wrote {path.relative_to(REPO)} ({image.shape[1]}x{image.shape[0]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
