"""Measure an object's detector on the labelled test dataset.

    python -m pantilt.tools.evaluate --object phone
    python -m pantilt.tools.evaluate --object stress_ball --set in_lab
    python -m pantilt.tools.evaluate --object phone --own-clips      # skip the others
    python -m pantilt.tools.evaluate --object phone --csv results/phone.csv
    python -m pantilt.tools.evaluate --object phone_coco --clips-of phone   # a variant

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

    @property
    def out_of_view(self) -> int:
        return self.frames - self.in_view


def score_clip(detector, frames: Iterable[np.ndarray], in_view: Sequence[bool],
               score: ClipScore) -> ClipScore:
    """Run ``detector`` over ``frames`` in order and count into ``score``.

    ``in_view[i]`` says whether frame ``i`` shows the object; for another
    object's clip pass all False.
    """
    if hasattr(detector, "reset"):
        detector.reset()                      # no memory carried over from another clip
    for i, frame in enumerate(frames):
        if i >= len(in_view):
            raise ValueError(f"{score.clip}: more frames than labels ({len(in_view)}); "
                             "run `python -m pantilt.tools.dataset check`")
        result = detector.detect(frame)
        seen = result.best is not None
        score.frames += 1
        score.times_ms.append(result.elapsed_ms)
        if in_view[i]:
            score.in_view += 1
            score.found += seen
        else:
            score.false += seen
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


def write_csv(scores: list[ClipScore], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["set", "clip", "own", "frames", "in_view", "found", "false",
                         "median_ms", "p95_ms"])
        for s in scores:
            times = s.times_ms or [float("nan")]
            writer.writerow([s.set_name, s.clip, int(s.own), s.frames, s.in_view, s.found,
                             s.false, f"{np.median(times):.2f}",
                             f"{np.percentile(times, 95):.2f}"])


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
    args = parser.parse_args(argv)

    _, detector = make_detector(config["objects"][args.object])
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
            scores.append(score_clip(detector, read_frames(path), in_view, score))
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
