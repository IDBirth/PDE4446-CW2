"""Measure an object's detector on the labelled test dataset.

    python -m pantilt.tools.evaluate --object phone
    python -m pantilt.tools.evaluate --object stress_ball --set in_lab
    python -m pantilt.tools.evaluate --object phone --own-clips      # skip the others
    python -m pantilt.tools.evaluate --object phone --csv results/phone.csv
    python -m pantilt.tools.evaluate --object phone_coco --clips-of phone   # a variant
    python -m pantilt.tools.evaluate --object stress_ball --lock     # with the CSRT lock

The detector runs through every clip in order, as it would live, and every
frame is counted:

* **Found:** in the object's own clips, the share of frames labelled in
  view where the detector reported the object.
* **False:** a detection in a frame labelled out of view, or anywhere in a
  clip of another object or of no object.
* **Time:** the detector's own timing, median and 95th percentile per frame.

The labels say only whether the object is in view, not where, so a
detection in the wrong place while the object is in view counts as found.
Check the overlay (``pantilt.tools.detect --source CLIP``) for that.

With ``--lock`` the detector only finds the object: once it has, CSRT
alone follows it to the end of the clip (pantilt/detection/csrt.py), as in
``track --lock``. Because CSRT can slide off the object and still report
it, a second copy of the detector runs alongside as a check:

* **On object:** of the frames CSRT followed where the check also found the
  object, the share where CSRT's centre was on it (inside the check's
  circle, at least 8 px, or inside its box).
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

import cv2
import numpy as np

from pantilt.config import load_config
from pantilt.dataset import SETS, load_sets
from pantilt.detection import DETECTORS, make_detector
from pantilt.detection.base import Detection
from pantilt.detection.csrt import CsrtLock, LockConfig


@dataclass
class ClipScore:
    """What one detector did on one clip."""

    set_name: str
    clip: str
    own: bool                       # a clip of the object being measured
    frames: int = 0
    in_view: int = 0                # frames labelled with the object in view
    found: int = 0                  # ... of which the detector found
    false: int = 0                  # detections in frames without the object
    times_ms: list[float] = field(default_factory=list)
    checked: int = 0                # --lock: CSRT followed, and the check found it too
    on_object: int = 0              # ... of which CSRT was on the object

    @property
    def out_of_view(self) -> int:
        return self.frames - self.in_view


def on_object(det: Detection, truth: Detection) -> bool:
    """Whether ``det``'s centre is on the object ``truth`` was found at."""
    if truth.radius:
        return (det.cx - truth.cx) ** 2 + (det.cy - truth.cy) ** 2 <= max(truth.radius, 8) ** 2
    x, y, w, h = truth.bbox
    return x <= det.cx <= x + w and y <= det.cy <= y + h


def score_clip(detector, frames: Iterable[np.ndarray], in_view: Sequence[bool],
               score: ClipScore, check=None) -> ClipScore:
    """Run ``detector`` over ``frames`` in order and count into ``score``.

    ``in_view[i]`` says whether frame ``i`` shows the object; for another
    object's clip pass all False. ``check``, a detector run alongside on
    every frame, tells whether a CSRT lock is still on the object.
    """
    for each in (detector, check):
        if hasattr(each, "reset"):
            each.reset()                      # no memory carried over from another clip
    for i, frame in enumerate(frames):
        if i >= len(in_view):
            raise ValueError(f"{score.clip}: more frames than labels ({len(in_view)}); "
                             "run `python -m pantilt.tools.dataset check`")
        following = getattr(detector, "locked", False)     # CSRT answers this frame
        result = detector.detect(frame)
        seen = result.best is not None
        score.frames += 1
        score.times_ms.append(result.elapsed_ms)
        if in_view[i]:
            score.in_view += 1
            score.found += seen
        else:
            score.false += seen
        if check is not None:
            truth = check.detect(frame).best
            if following and seen and in_view[i] and truth is not None:
                score.checked += 1
                score.on_object += on_object(result.best, truth)
    return score


def read_frames(path: Path) -> Iterable[np.ndarray]:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise OSError(f"cannot open {path}")
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                return
            yield frame
    finally:
        cap.release()


def percent(part: int, whole: int) -> str:
    return f"{100.0 * part / whole:.0f}%" if whole else "-"


def print_table(scores: list[ClipScore], out=None) -> None:
    out = out or sys.stdout
    print(f"{'clip':34s} {'frames':>6s} {'in view':>7s} {'found':>6s} {'false':>11s} "
          f"{'ms':>5s}", file=out)
    for s in scores:
        found = percent(s.found, s.in_view) if s.own else "-"
        false = f"{s.false}/{s.out_of_view}"
        ms = f"{np.median(s.times_ms):.1f}" if s.times_ms else "-"
        print(f"{s.set_name + '/' + s.clip:34s} {s.frames:6d} {s.in_view:7d} {found:>6s} "
              f"{false:>11s} {ms:>5s}", file=out)
    own = [s for s in scores if s.own]
    other = [s for s in scores if not s.own]
    times = [t for s in scores for t in s.times_ms]
    in_view = sum(s.in_view for s in own)
    found = sum(s.found for s in own)
    print(f"\nFound: {found} of {in_view} frames in view ({percent(found, in_view)})", file=out)
    print(f"False: {sum(s.false for s in own)} in {sum(s.out_of_view for s in own)} frames "
          f"of its own clips with it out of view; {sum(s.false for s in other)} in "
          f"{sum(s.frames for s in other)} frames of other clips", file=out)
    if times:
        print(f"Time:  {np.median(times):.1f} ms median, {np.percentile(times, 95):.1f} ms "
              f"95th percentile per frame", file=out)
    checked = sum(s.checked for s in own)
    if checked:
        on = sum(s.on_object for s in own)
        print(f"CSRT on the object: {on} of {checked} frames where the check also found it "
              f"({percent(on, checked)}); per clip: "
              + ", ".join(f"{s.set_name}/{s.clip} {percent(s.on_object, s.checked)}"
                          for s in own if s.checked), file=out)


def write_csv(scores: list[ClipScore], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["set", "clip", "own", "frames", "in_view", "found", "false",
                         "median_ms", "p95_ms", "checked", "on_object"])
        for s in scores:
            times = s.times_ms or [float("nan")]
            writer.writerow([s.set_name, s.clip, int(s.own), s.frames, s.in_view, s.found,
                             s.false, f"{np.median(times):.2f}",
                             f"{np.percentile(times, 95):.2f}", s.checked, s.on_object])


def main(argv: list[str] | None = None) -> int:
    config = load_config()
    objects = [name for name, obj in config["objects"].items()
               if obj.get("detector", "colour") in DETECTORS]
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--object", required=True, choices=objects, help="object to measure")
    parser.add_argument("--set", choices=SETS, action="append",
                        help="dataset set (repeatable; default: all)")
    parser.add_argument("--own-clips", action="store_true",
                        help="only the object's own clips (skips the false-detection clips)")
    parser.add_argument("--csv", type=Path, help="also write the per-clip results here")
    parser.add_argument("--clips-of", metavar="OBJECT",
                        help="whose clips count as the object's own (default: --object); "
                             "e.g. --object phone_coco --clips-of phone")
    parser.add_argument("--lock", action="store_true",
                        help="the detector finds the object, then CSRT alone follows it; "
                             "a second copy of the detector checks it stays on the object")
    args = parser.parse_args(argv)

    _, detector = make_detector(config["objects"][args.object])
    check = None
    if args.lock:
        check = make_detector(config["objects"][args.object])[1]
        detector = CsrtLock(detector, LockConfig.from_dict(config.get("lock")))
    scores = []
    for manifest in load_sets(args.set):
        for clip in manifest.clips:
            own = clip.object == (args.clips_of or args.object)
            if args.own_clips and not own:
                continue
            path = manifest.clip_path(clip)
            if not path.exists():
                print(f"skipping {path}: not built", file=sys.stderr)
                continue
            in_view = [own and clip.object_in_view(clip.source_frame(i))
                       for i in range(clip.n_frames)]
            score = ClipScore(manifest.set_name, clip.name, own)
            scores.append(score_clip(detector, read_frames(path), in_view, score, check))
            print(f"  {manifest.set_name}/{clip.name}: {score.frames} frames", file=sys.stderr)
    if not scores:
        print("no clips to measure", file=sys.stderr)
        return 1
    print_table(scores)
    if args.csv:
        write_csv(scores, args.csv)
        print(f"Wrote {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
