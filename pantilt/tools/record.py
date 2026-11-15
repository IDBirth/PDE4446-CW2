"""Record a labelled test video of each object with the webcam, one take each.

    python -m pantilt.tools.record --set in_lab                 # A, B, C, then N
    python -m pantilt.tools.record --set out_of_lab --objects A C
    python -m pantilt.tools.record --set in_lab --duration 20   # no Enter needed

The session goes through the objects in order. The default order is A (orange
ping-pong ball), B (stress ball), C (phone), then N: the empty background with
no object, for testing false detections. For each object:

1. Countdown (not recorded) while you get the object ready.
2. Recording. Move the object around: slowly, then at normal hand speed, near
   and far, out of the frame and back. Press Space in the preview window when
   the object goes out of view and again when it is back. These marks become
   the take's labels (the frames with the object in view).
3. Press Enter (in the preview window or the terminal) to end the take and
   start the next object's countdown.

Esc or q stops the session early: finished takes are kept and the take in
progress is discarded.

Each take is saved as:

* the original video, data/recordings/<set>/<session>/<letter>_<object>.avi
  (Motion JPEG at high quality; not in git),
* its capture times, data/dataset/<set>/timestamps/<session>_<letter>.csv,
* a source and a clip entry added to data/dataset/<set>/manifest.yaml.

Then the clip, its per-frame label file and its contact sheet are built (as
``python -m pantilt.tools.dataset build`` does), ready to check and commit.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import platform
import queue
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from pantilt.dataset import (
    DATASET_DIR,
    OBJECT_LETTERS,
    RECORDINGS_DIR,
    SETS,
    DatasetError,
    append_to_manifest,
    load_manifest,
    manifest_path,
    new_manifest_text,
    next_take,
    sha256_file,
    video_info,
)
from pantilt.tools.dataset import build_clips, shown

# What to tell the person recording, for each object letter.
OBJECT_LABELS = {
    "A": "A: orange ping-pong ball",
    "B": "B: football-pattern stress ball",
    "C": "C: phone",
    "N": "N: no object (empty background, hands may be in view)",
}

WINDOW = "pantilt record"
RED, GREEN, AMBER = (0, 0, 255), (0, 200, 0), (0, 190, 255)
WHITE, BLACK = (255, 255, 255), (0, 0, 0)


# --------------------------------------------------------------------------
# Session state machine (no camera or window, so it can be tested directly)
# --------------------------------------------------------------------------

@dataclass
class Take:
    """One recorded take of one object."""

    letter: str
    path: Path
    timestamps: list[float] = field(default_factory=list)   # seconds since the take began
    in_view: list[bool] = field(default_factory=list)

    @property
    def object(self) -> str | None:
        return OBJECT_LETTERS[self.letter]

    @property
    def frames(self) -> int:
        return len(self.timestamps)


def object_ranges(in_view: list[bool]) -> list[list[int]]:
    """Turn per-frame in-view flags into half-open [start, end) ranges."""
    ranges: list[list[int]] = []
    for i, flag in enumerate(in_view):
        if flag and (not ranges or ranges[-1][1] != i):
            ranges.append([i, i + 1])
        elif flag:
            ranges[-1][1] = i + 1
    return ranges


WriterFactory = Callable[[Path], "cv2.VideoWriter"]


class Session:
    """Steps through the takes: waiting -> countdown -> recording -> ... -> done.

    Call :meth:`frame` for every camera frame and :meth:`press` for each key
    ("enter", "space" or "quit"). ``now`` is the time in seconds from any
    steady clock; the session only uses differences.
    """

    def __init__(self, letters: list[str], out_dir: Path, open_writer: WriterFactory,
                 countdown_s: float = 3.0, duration_s: float | None = None,
                 autostart: bool = False):
        self.letters = letters
        self.out_dir = out_dir
        self.open_writer = open_writer
        self.countdown_s = countdown_s
        self.duration_s = duration_s
        self.index = 0                      # which take is next / in progress
        self.state = "countdown" if autostart else "waiting"
        self.state_since: float | None = None
        self.finished: list[Take] = []
        self.discarded: list[str] = []
        self.take: Take | None = None
        self._writer = None
        self._in_view = True

    @property
    def done(self) -> bool:
        return self.state == "done"

    @property
    def letter(self) -> str | None:
        return self.letters[self.index] if self.index < len(self.letters) else None

    @property
    def in_view(self) -> bool:
        return self._in_view

    def _enter(self, state: str, now: float) -> None:
        self.state, self.state_since = state, now

    def _start_take(self, now: float) -> None:
        letter = self.letters[self.index]
        name = OBJECT_LETTERS[letter] or "no_object"
        path = self.out_dir / f"{letter}_{name}.avi"
        if path.exists():                          # same object twice in a session
            path = self.out_dir / f"{letter}_{name}_{self.index + 1}.avi"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._writer = self.open_writer(path)
        self.take = Take(letter, path)
        self._in_view = OBJECT_LETTERS[letter] is not None
        self._enter("recording", now)

    def _end_take(self, now: float, keep: bool) -> None:
        self._writer.release()
        take, self.take, self._writer = self.take, None, None
        if keep and take.frames > 0:
            self.finished.append(take)
        else:
            take.path.unlink(missing_ok=True)
            self.discarded.append(take.letter)
        self.index += 1
        self._enter("countdown" if self.index < len(self.letters) else "done", now)

    def press(self, key: str, now: float) -> None:
        if key == "quit":
            if self.state == "recording":
                self._end_take(now, keep=False)
            self._enter("done", now)
        elif key == "enter":
            if self.state == "waiting" and self.countdown_s > 0:
                self._enter("countdown", now)
            elif self.state in ("waiting", "countdown"):
                self._start_take(now)              # Enter during a countdown skips it
            elif self.state == "recording":
                self._end_take(now, keep=True)
        elif key == "space" and self.state == "recording" and self.take.object is not None:
            self._in_view = not self._in_view

    def frame(self, image: np.ndarray, now: float) -> None:
        if self.state_since is None:
            self.state_since = now
        if self.state == "countdown" and now - self.state_since >= self.countdown_s:
            self._start_take(now)
        if self.state == "recording":
            if self.duration_s is not None and now - self.state_since >= self.duration_s:
                self._end_take(now, keep=True)
                if self.state == "countdown" and self.countdown_s <= 0:
                    self._start_take(now)
                else:
                    return
            self._writer.write(image)
            self.take.timestamps.append(now - self.state_since)
            self.take.in_view.append(self._in_view)

    def seconds_left(self, now: float) -> float:
        """Countdown time remaining, or recording time left with --duration."""
        if self.state_since is None:
            return 0.0
        if self.state == "countdown":
            return max(0.0, self.countdown_s - (now - self.state_since))
        if self.state == "recording" and self.duration_s is not None:
            return max(0.0, self.duration_s - (now - self.state_since))
        return 0.0


# --------------------------------------------------------------------------
# Saving takes into the dataset
# --------------------------------------------------------------------------

def save_takes(takes: list[Take], set_name: str, session_id: str, fps: float,
               size: tuple[int, int], camera_name: str, notes: str = "",
               dataset_dir: Path = DATASET_DIR, recorded: str | None = None):
    """Add finished takes to the set's manifest and write their timestamps.

    Returns the updated manifest and the names of the new clips.
    """
    path = dataset_dir / set_name / "manifest.yaml"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new_manifest_text(set_name), encoding="utf-8")
    manifest = load_manifest(path)
    taken = {clip.name for clip in manifest.clips}
    sources: dict[str, dict] = {}
    clips: list[dict] = []
    for take in takes:
        info = video_info(take.path, count=True)
        if info.frames != take.frames:
            raise DatasetError(f"{take.path} has {info.frames} frames, "
                               f"{take.frames} were written")
        source_name = f"{session_id}_{take.letter}"
        if take.path.name != f"{take.letter}_{take.object or 'no_object'}.avi":
            source_name += f"_{take.path.stem.rsplit('_', 1)[-1]}"
        ts_rel = f"timestamps/{source_name}.csv"
        ts_path = path.parent / ts_rel
        ts_path.parent.mkdir(parents=True, exist_ok=True)
        with open(ts_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["frame", "t_s"])
            writer.writerows((i, f"{t:.4f}") for i, t in enumerate(take.timestamps))

        measured = (take.frames - 1) / take.timestamps[-1] if take.frames > 1 else fps
        sources[source_name] = {
            "file": shown(take.path),
            "sha256": sha256_file(take.path),
            "frames": take.frames,
            "fps": fps,
            "width": size[0],
            "height": size[1],
            "recorded": recorded or dt.date.today().isoformat(),
            "camera": camera_name,
            "notes": " ".join(f"Recorded with pantilt.tools.record; the camera delivered "
                              f"{measured:.1f} fps on average. {notes}".split()),
            "timestamps": ts_rel,
        }

        prefix = f"{take.letter}_{take.object or 'no_object'}"
        number = next_take(manifest, prefix)
        while f"{prefix}_{number:02d}" in taken:
            number += 1
        name = f"{prefix}_{number:02d}"
        taken.add(name)
        clip = {"name": name, "source": source_name, "object": take.object,
                "frames": [0, take.frames]}
        ranges = object_ranges(take.in_view) if take.object else []
        if take.object:
            # A take where the object was marked out of view throughout still
            # needs a range; leave it empty for the reviewer to correct.
            clip["object_frames"] = ranges or [[0, take.frames]]
        clip["description"] = OBJECT_LABELS[take.letter] + (f". {notes}" if notes else "")
        clips.append(clip)

    manifest = append_to_manifest(path, sources, clips,
                                  comment=f"Session {session_id}, added by pantilt.tools.record")
    return manifest, [c["name"] for c in clips]


# --------------------------------------------------------------------------
# Camera and preview
# --------------------------------------------------------------------------

# The same lookup as pantilt.camera (PR #2), kept here so this tool does not
# depend on it until both are merged.

def parse_camera_list(text: str) -> list[tuple[str, str]]:
    """Parse ``system_profiler SPCameraDataType`` into (name, unique ID) pairs."""
    cameras, name = [], None
    for line in text.splitlines():
        header = re.match(r"^\s{2,}(\S.*):$", line)       # "    Logi C270 HD WebCam:"
        unique_id = re.match(r"^\s+Unique ID:\s*(\S+)", line)
        if unique_id and name:
            cameras.append((name, unique_id.group(1)))
            name = None
        elif header:
            name = header.group(1)
    return cameras


def opencv_order(cameras: list[tuple[str, str]]) -> list[tuple[int, str]]:
    """Number cameras the way OpenCV does on macOS, as (index, name).

    OpenCV's AVFoundation backend sorts the video devices by unique ID and an
    index picks from that list. ffmpeg numbers them differently, so its
    device numbers must not be passed to OpenCV.
    """
    ordered = sorted(cameras, key=lambda camera: camera[1])
    return [(index, name) for index, (name, _) in enumerate(ordered)]


def find_camera(hint: str = "C270", cameras: list[tuple[int, str]] | None = None
                ) -> tuple[int, str] | None:
    """The OpenCV (index, name) of the first camera whose name contains ``hint``.

    Camera indexes follow the cameras' unique IDs, so the C270's index depends
    on which other cameras are present: on the development MacBook it is 0 and
    the built-in camera is 1. macOS only; None elsewhere.
    """
    if cameras is None:
        if platform.system() != "Darwin":
            return None
        try:
            result = subprocess.run(["system_profiler", "SPCameraDataType"],
                                    capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return None
        cameras = opencv_order(parse_camera_list(result.stdout))
    for index, name in cameras:
        if hint.lower() in name.lower():
            return index, name
    return None


def open_camera(spec: str, width: int, height: int, fps: float):
    """Open a camera by OpenCV index ("0"), by name ("auto" finds the C270), or
    a video file (for testing). Returns (capture, description, is_file)."""
    path = Path(spec)
    if spec != "auto" and not spec.isdigit() and path.exists():
        cap = cv2.VideoCapture(str(path))
        return cap, f"file {path.name}", True
    if spec == "auto":
        found = find_camera("C270")
        index, desc = found if found else (0, "camera 0 (no C270 found by name)")
    else:
        index, desc = int(spec), f"camera {spec}"
    if platform.system() == "Darwin":
        cap = cv2.VideoCapture(index, cv2.CAP_AVFOUNDATION)   # the ordering used above
    else:
        cap = cv2.VideoCapture(index)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    cap.set(cv2.CAP_PROP_FPS, fps)
    return cap, f"{desc} (index {index})", False


def measure_fps(cap, seconds: float) -> tuple[float, np.ndarray | None]:
    """Read frames for ``seconds`` (letting auto-exposure settle) and return
    the frame rate over the second half, from the median frame interval."""
    stamps, frame = [], None
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        ok, img = cap.read()
        if not ok:
            break
        stamps.append(time.monotonic())
        frame = img
    tail = np.diff(stamps[len(stamps) // 2:])
    return (1.0 / float(np.median(tail)) if len(tail) else 0.0), frame


def put(img, text, org, colour=WHITE, scale=0.6, thickness=1):
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, BLACK, thickness + 2,
                cv2.LINE_AA)
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, colour, thickness,
                cv2.LINE_AA)


def draw_preview(image: np.ndarray, session: Session, now: float, set_name: str) -> np.ndarray:
    """The preview window: what is being recorded and which keys to press."""
    view = image.copy()
    h, w = view.shape[:2]
    letter = session.letter
    label = OBJECT_LABELS.get(letter, "") if letter else ""
    total = len(session.letters)
    step = f"{min(session.index + 1, total)}/{total}"
    if session.state == "waiting":
        put(view, f"[{set_name}] take {step}  {label}", (10, 28), WHITE)
        put(view, "Press Enter to start", (10, 58), AMBER, 0.8, 2)
    elif session.state == "countdown":
        put(view, f"[{set_name}] take {step}  {label}", (10, 28), WHITE)
        put(view, f"Get ready: recording in {session.seconds_left(now):.0f} s", (10, 58),
            AMBER, 0.8, 2)
    elif session.state == "recording":
        take = session.take
        elapsed = take.timestamps[-1] if take.timestamps else 0.0
        cv2.circle(view, (22, 22), 9, RED, -1)
        put(view, f"REC {elapsed:5.1f}s  [{set_name}] {step}  {label}", (38, 28), WHITE)
        if take.object is not None:
            text, colour = (("object IN VIEW", GREEN) if session.in_view
                            else ("object OUT OF VIEW", RED))
            put(view, text, (10, 58), colour, 0.7, 2)
        if session.duration_s is not None:
            put(view, f"{session.seconds_left(now):.0f} s left", (w - 110, 28), AMBER)
    put(view, "Enter: next object   Space: object out/in view   Esc: stop", (10, h - 12),
        WHITE, 0.5)
    return view


def read_keys_from_terminal(keys: queue.Queue) -> None:
    """Background thread: each Enter typed in the terminal is an "enter" key."""
    try:
        while True:
            line = sys.stdin.readline()
            if not line:
                return
            keys.put("quit" if line.strip().lower() in ("q", "quit") else "enter")
    except (OSError, ValueError):
        return


WINDOW_KEYS = {13: "enter", 10: "enter", 32: "space", 27: "quit", ord("q"): "quit"}


def unique_session_id(parent: Path, now: dt.datetime | None = None) -> str:
    """A session name from the date and time, with a suffix if it is taken."""
    base = (now or dt.datetime.now()).strftime("%Y-%m-%d_%H%M%S")
    session_id, n = base, 2
    while (parent / session_id).exists():
        session_id, n = f"{base}_{n}", n + 1
    return session_id


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set", required=True, choices=SETS,
                        help="which set the takes belong to: in_lab or out_of_lab lighting")
    parser.add_argument("--objects", nargs="+", default=["A", "B", "C", "N"],
                        choices=sorted(OBJECT_LETTERS), metavar="LETTER",
                        help="objects to record, in order (default: A B C N)")
    parser.add_argument("--camera", default="auto",
                        help="camera index, 'auto' to find the C270 by name (default), "
                             "or a video file to test the tool without a camera")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--fps", type=float, default=30.0, help="requested frame rate")
    parser.add_argument("--countdown", type=float, default=3.0,
                        help="seconds to get each object ready (default 3)")
    parser.add_argument("--duration", type=float,
                        help="end each take after this many seconds instead of on Enter; "
                             "the session then starts without waiting for Enter")
    parser.add_argument("--warmup", type=float, default=2.0,
                        help="seconds of camera frames to discard first, while "
                             "auto-exposure settles and the frame rate is measured")
    parser.add_argument("--notes", default="",
                        help="free text saved with each take, e.g. lighting and distance")
    parser.add_argument("--camera-name", default="Logitech C270",
                        help="camera model to record in the manifest")
    parser.add_argument("--no-preview", action="store_true",
                        help="no preview window (then use Enter in the terminal, or --duration)")
    parser.add_argument("--no-build", action="store_true",
                        help="only save the takes; build clips later with the dataset tool")
    parser.add_argument("--dataset-dir", type=Path, default=DATASET_DIR, help=argparse.SUPPRESS)
    parser.add_argument("--recordings-dir", type=Path, default=RECORDINGS_DIR,
                        help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    manifest_path(args.set)                     # validates the set name
    cap, camera_desc, is_file = open_camera(args.camera, args.width, args.height, args.fps)
    if not cap.isOpened():
        print(f"error: cannot open {camera_desc}. On macOS, allow camera access for "
              f"the app running this (System Settings > Privacy & Security > Camera).",
              file=sys.stderr)
        return 2

    if is_file:
        fps = cap.get(cv2.CAP_PROP_FPS) or args.fps
        ok, first = cap.read()
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    else:
        print(f"Using {camera_desc}. Warming up for {args.warmup:.0f} s ...")
        measured, first = measure_fps(cap, args.warmup)
        ok = first is not None
        fps = round(measured) if measured else args.fps
        if measured and abs(measured - args.fps) > 0.1 * args.fps:
            print(f"warning: the camera is delivering {measured:.1f} fps, not {args.fps:.0f}. "
                  f"In dim light the C270 lengthens its exposure and drops frames; "
                  f"more light helps.")
    if not ok:
        print("error: no frames from the camera", file=sys.stderr)
        return 2
    size = (first.shape[1], first.shape[0])
    if size != (args.width, args.height) and not is_file:
        print(f"note: the camera gives {size[0]}x{size[1]}, not {args.width}x{args.height}")

    session_id = unique_session_id(args.recordings_dir / args.set)
    out_dir = args.recordings_dir / args.set / session_id

    def open_writer(path: Path):
        # OpenCV's own Motion JPEG writer, which honours the quality setting.
        writer = cv2.VideoWriter(str(path), cv2.CAP_OPENCV_MJPEG,
                                 cv2.VideoWriter_fourcc(*"MJPG"), fps, size)
        writer.set(cv2.VIDEOWRITER_PROP_QUALITY, 95)
        if not writer.isOpened():
            raise DatasetError(f"cannot write {path}")
        return writer

    session = Session(args.objects, out_dir, open_writer, countdown_s=args.countdown,
                      duration_s=args.duration, autostart=args.duration is not None)
    keys: queue.Queue = queue.Queue()
    if sys.stdin.isatty():
        threading.Thread(target=read_keys_from_terminal, args=(keys,), daemon=True).start()
    if args.no_preview and args.duration is None and not sys.stdin.isatty():
        print("error: without a preview window or a terminal, use --duration", file=sys.stderr)
        return 2

    print(f"Recording into the {args.set} set: {' '.join(args.objects)}")
    print("Enter: next object   Space (preview window): object out/in view   Esc/q: stop")
    frame_index = 0
    clock_start = time.monotonic()
    try:
        while not session.done:
            ok, frame = cap.read()
            if not ok:
                if session.state == "recording":
                    session.press("enter" if is_file else "quit", frame_index / fps)
                print("Camera stopped." if not is_file else "End of test video.")
                break
            # A test video has no real clock: its time is the frame number / fps.
            now = frame_index / fps if is_file else time.monotonic() - clock_start
            frame_index += 1
            before = session.state
            session.frame(frame, now)
            if session.state != before:
                print(f"  {session.state}: {OBJECT_LABELS.get(session.letter, '')}")
            if not args.no_preview:
                cv2.imshow(WINDOW, draw_preview(frame, session, now, args.set))
                key = cv2.waitKey(1) & 0xFF
                if key in WINDOW_KEYS:
                    keys.put(WINDOW_KEYS[key])
            while not keys.empty():
                before = session.state
                session.press(keys.get_nowait(), now)
                if session.state != before:
                    print(f"  {session.state}: {OBJECT_LABELS.get(session.letter, '')}")
    except KeyboardInterrupt:
        session.press("quit", 0.0)
    finally:
        cap.release()
        if not args.no_preview:
            cv2.destroyAllWindows()
    if session.state == "recording":            # e.g. the camera stopped
        session.press("quit", 0.0)

    if session.discarded:
        print(f"Discarded unfinished take(s): {' '.join(session.discarded)}")
    if not session.finished:
        print("No takes recorded.")
        return 1

    manifest, names = save_takes(session.finished, args.set, session_id, fps, size,
                                 args.camera_name, args.notes, dataset_dir=args.dataset_dir)
    print(f"Saved {len(names)} take(s) to {shown(args.dataset_dir / args.set / 'manifest.yaml')}:")
    for take, name in zip(session.finished, names):
        print(f"  {name:24s} {take.frames:5d} frames  {shown(take.path)}")
    if args.no_build:
        print(f"Build later with: python -m pantilt.tools.dataset build --set {args.set}")
        return 0
    failed = build_clips(manifest, [manifest.clip(n) for n in names])
    print(f"\nNext: look at the contact sheets in {shown(manifest.root / 'sheets')}, fix any "
          f"object_frames in the manifest, run `python -m pantilt.tools.dataset refresh "
          f"--set {args.set}`, then commit data/dataset/{args.set}/.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
