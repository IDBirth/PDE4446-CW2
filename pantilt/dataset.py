"""Test dataset: recorded clips of each object, described by a manifest.

The dataset is split into sets by lighting, one folder each under
``data/dataset/``: ``in_lab`` (the lab where the rig is) and ``out_of_lab``
(anywhere else). Each set has a ``manifest.yaml``, which is the single
description of that set. For each clip it records which frames of which
source recording it is cut from, which object is in view and in which frames,
and notable events such as the object touching the frame edge or the camera's
auto-exposure changing.

From the manifest and the original recordings (kept out of git in
``data/recordings/<set>/``), :func:`cut_clip` makes each clip, and
:func:`write_labels` writes its per-frame label file: frame number, time and
whether the object is in view. So the manifest plus the original video is
enough to rebuild the clips and labels exactly.

All frame numbers are 0-based frames of the source recording, and every range
is half-open: ``[start, end)``.
"""

from __future__ import annotations

import csv
import hashlib
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DATASET_DIR = REPO_ROOT / "data" / "dataset"
RECORDINGS_DIR = REPO_ROOT / "data" / "recordings"

# Dataset sets, by lighting. Each is a folder under DATASET_DIR with its own
# manifest, and its original recordings go in RECORDINGS_DIR/<set>/.
SETS = ("in_lab", "out_of_lab")

# Object letters used in clip names, and the object key each stands for.
OBJECT_LETTERS = {"A": "ping_pong_ball", "B": "stress_ball", "C": "phone", "N": None}

# Clip names start with the object letter (A, B, C, or N for no object) and
# end with a two-digit take number, e.g. "A_ping_pong_ball_01".
CLIP_NAME_RE = re.compile(r"^[A-Z]_[a-z0-9_]+_\d{2}$")


class DatasetError(Exception):
    """The manifest is invalid, or a clip cannot be built."""


# --------------------------------------------------------------------------
# Manifest
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Source:
    """One original recording that clips are cut from."""

    name: str
    file: str            # path relative to the repository root
    sha256: str
    frames: int
    fps: float
    width: int
    height: int
    recorded: str
    camera: str
    notes: str = ""
    # Optional CSV of capture times (columns frame, t_s), written by the
    # recording tool. Without it, frame times are taken as frame / fps.
    timestamps: str = ""

    def path(self, root: Path = REPO_ROOT) -> Path:
        return root / self.file

    def timestamps_path(self, root: Path = REPO_ROOT) -> Path | None:
        return root / self.timestamps if self.timestamps else None


@dataclass(frozen=True)
class Event:
    """Something worth knowing about a stretch of frames, e.g. "ball at edge"."""

    start: int
    end: int
    note: str


@dataclass(frozen=True)
class Clip:
    """A clip: frames ``[start, end)`` of one source recording."""

    name: str
    source: str
    object: str | None             # object key, or None for "no object"
    start: int
    end: int
    object_frames: tuple[tuple[int, int], ...]   # ranges with the object in view
    description: str
    events: tuple[Event, ...]

    @property
    def n_frames(self) -> int:
        return self.end - self.start

    def object_in_view(self, source_frame: int) -> bool:
        """True if the manifest says the object is (at least partly) in view."""
        return any(first <= source_frame < end for first, end in self.object_frames)

    def source_frame(self, clip_frame: int) -> int:
        """Convert a frame number within the clip to a source frame number."""
        return self.start + clip_frame


@dataclass(frozen=True)
class Manifest:
    sources: dict[str, Source]
    width: int        # clips are scaled to this width
    crf: int          # H.264 quality (lower is better; 18-23 is typical)
    clips: tuple[Clip, ...]
    root: Path        # directory containing the manifest

    def clip(self, name: str) -> Clip:
        for clip in self.clips:
            if clip.name == name:
                return clip
        raise DatasetError(f"no clip named {name!r} in the manifest")

    def source_of(self, clip: Clip) -> Source:
        return self.sources[clip.source]

    def clip_path(self, clip: Clip) -> Path:
        return self.root / "clips" / f"{clip.name}.mp4"

    def sheet_path(self, clip: Clip) -> Path:
        return self.root / "sheets" / f"{clip.name}.jpg"

    def labels_path(self, clip: Clip) -> Path:
        return self.root / "labels" / f"{clip.name}.csv"

    @property
    def set_name(self) -> str:
        """The set this manifest describes: the name of its folder."""
        return self.root.name

    def clip_size(self, clip: Clip) -> tuple[int, int]:
        """The (width, height) a built clip should have."""
        src = self.source_of(clip)
        return output_size(src.width, src.height, self.width)


def _take(data: Any, keys: set[str], required: set[str], where: str) -> dict:
    """Check a manifest mapping has only known keys and all required ones."""
    if not isinstance(data, dict):
        raise DatasetError(f"{where}: expected a mapping, got {type(data).__name__}")
    unknown = set(data) - keys
    if unknown:
        raise DatasetError(f"{where}: unknown key(s) {sorted(unknown)}")
    missing = required - set(data)
    if missing:
        raise DatasetError(f"{where}: missing key(s) {sorted(missing)}")
    return data


def _frame_range(value: Any, where: str) -> tuple[int, int]:
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or not all(isinstance(v, int) for v in value)):
        raise DatasetError(f"{where}: expected [start, end] frame numbers, got {value!r}")
    start, end = value
    if not 0 <= start < end:
        raise DatasetError(f"{where}: need 0 <= start < end, got [{start}, {end}]")
    return start, end


def _inside(inner: tuple[int, int], outer: tuple[int, int], where: str) -> None:
    if inner[0] < outer[0] or inner[1] > outer[1]:
        raise DatasetError(f"{where}: {list(inner)} is outside {list(outer)}")


def parse_manifest(data: Any, root: Path) -> Manifest:
    """Build and validate a :class:`Manifest` from parsed YAML."""
    top = _take(data, {"sources", "output", "clips"}, {"sources", "output", "clips"},
                "manifest")

    sources: dict[str, Source] = {}
    for name, raw in (top["sources"] or {}).items():
        fields = {"file", "sha256", "frames", "fps", "width", "height",
                  "recorded", "camera", "notes", "timestamps"}
        raw = _take(raw, fields, fields - {"notes", "timestamps"}, f"source {name!r}")
        sources[name] = Source(name=name, **{k: raw[k] for k in raw})

    output = _take(top["output"], {"width", "crf"}, {"width", "crf"}, "output")
    width, crf = output["width"], output["crf"]
    if not (isinstance(width, int) and width > 0 and width % 2 == 0):
        raise DatasetError(f"output.width must be a positive even number, got {width!r}")

    clips: list[Clip] = []
    seen: set[str] = set()
    for i, raw in enumerate(top["clips"] or []):
        where = f"clip {i}"
        raw = _take(raw, {"name", "source", "object", "frames", "object_frames",
                          "description", "events"},
                    {"name", "source", "object", "frames", "description"}, where)
        name = raw["name"]
        where = f"clip {name!r}"
        if not isinstance(name, str) or not CLIP_NAME_RE.match(name):
            raise DatasetError(f"{where}: name must look like 'A_ping_pong_ball_01'")
        if name in seen:
            raise DatasetError(f"{where}: duplicate clip name")
        seen.add(name)
        if raw["source"] not in sources:
            raise DatasetError(f"{where}: unknown source {raw['source']!r}")
        src = sources[raw["source"]]

        frames = _frame_range(raw["frames"], f"{where} frames")
        _inside(frames, (0, src.frames), f"{where} frames (source has {src.frames})")

        obj = raw["object"]
        raw_ranges = raw.get("object_frames")
        if obj is None and raw_ranges:
            raise DatasetError(f"{where}: object_frames given but object is null")
        if obj is not None and not raw_ranges:
            raise DatasetError(f"{where}: object {obj!r} needs object_frames")
        object_frames: list[tuple[int, int]] = []
        for j, value in enumerate(raw_ranges or []):
            rng = _frame_range(value, f"{where} object_frames[{j}]")
            _inside(rng, frames, f"{where} object_frames[{j}]")
            if object_frames and rng[0] < object_frames[-1][1]:
                raise DatasetError(f"{where} object_frames: ranges must be in order "
                                   f"and not overlap")
            object_frames.append(rng)

        events = []
        for j, ev in enumerate(raw.get("events") or []):
            ev = _take(ev, {"frames", "note"}, {"frames", "note"}, f"{where} event {j}")
            ev_range = _frame_range(ev["frames"], f"{where} event {j}")
            _inside(ev_range, frames, f"{where} event {j}")
            events.append(Event(ev_range[0], ev_range[1], str(ev["note"])))

        clips.append(Clip(name=name, source=raw["source"], object=obj,
                          start=frames[0], end=frames[1],
                          object_frames=tuple(object_frames),
                          description=" ".join(str(raw["description"]).split()),
                          events=tuple(events)))

    return Manifest(sources=sources, width=width, crf=crf, clips=tuple(clips), root=root)


def load_manifest(path: str | Path) -> Manifest:
    path = Path(path)
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return parse_manifest(data, root=path.parent)


def manifest_path(set_name: str, dataset_dir: Path = DATASET_DIR) -> Path:
    if set_name not in SETS:
        raise DatasetError(f"unknown set {set_name!r}; choose from {', '.join(SETS)}")
    return dataset_dir / set_name / "manifest.yaml"


def load_sets(names: list[str] | None = None,
              dataset_dir: Path = DATASET_DIR) -> list[Manifest]:
    """Load the manifest of each named set, or of every set."""
    return [load_manifest(manifest_path(name, dataset_dir)) for name in (names or SETS)]


# --------------------------------------------------------------------------
# Writing manifests
# --------------------------------------------------------------------------

SET_DESCRIPTIONS = {
    "in_lab": "recorded in the lab, under the lighting the rig is demonstrated in",
    "out_of_lab": "recorded outside the lab, under other lighting",
}

MANIFEST_TEMPLATE = """\
# Test dataset, {set_name} set: {description}.
#
# Takes are added by `python -m pantilt.tools.record --set {set_name}` and can
# be edited by hand afterwards (then run `python -m pantilt.tools.dataset
# refresh`). data/dataset/out_of_lab/manifest.yaml is a fully commented
# example of the format. Frame numbers are 0-based frames of the source
# recording, and ranges are half-open: [start, end).
#
# Keep the sections in this order: new sources are added at the end of
# `sources:` and new clips at the end of the file.

sources:

output:
  width: 640      # the tracker's working width
  crf: 20         # H.264 quality; 20 is visually lossless for this footage

clips:
"""


def new_manifest_text(set_name: str) -> str:
    return MANIFEST_TEMPLATE.format(set_name=set_name,
                                    description=SET_DESCRIPTIONS.get(set_name, set_name))


class _ManifestDumper(yaml.SafeDumper):
    """Writes mappings as blocks and lists of numbers inline: frames: [0, 60]."""


def _represent_list(dumper: yaml.SafeDumper, data: list) -> yaml.Node:
    inline = all(isinstance(x, (int, float)) for x in data)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=inline)


_ManifestDumper.add_representer(list, _represent_list)


def _yaml_block(data: Any, indent: str = "  ") -> str:
    """YAML for ``data``, indented to sit under a parent key."""
    text = yaml.dump(data, Dumper=_ManifestDumper, sort_keys=False,
                     default_flow_style=False, width=88)
    return "".join(indent + line if line.strip() else line
                   for line in text.splitlines(keepends=True))


def append_to_manifest(path: str | Path, sources: dict[str, dict], clips: list[dict],
                       comment: str = "") -> Manifest:
    """Add sources and clips to a manifest file, keeping its comments.

    New sources go at the end of the ``sources:`` section (just before
    ``output:``) and new clips at the end of the file. A missing file is
    created from :data:`MANIFEST_TEMPLATE`. The result is validated before it
    is written, so a failed append leaves the file as it was. Returns the
    updated manifest.
    """
    path = Path(path)
    if path.exists():
        text = path.read_text(encoding="utf-8")
    else:
        text = new_manifest_text(path.parent.name)
    old = parse_manifest(yaml.safe_load(text), root=path.parent)
    # YAML keeps the last of two equal keys, so a repeated source name would
    # silently replace the earlier source instead of failing validation.
    clash = sorted(set(sources) & set(old.sources))
    if clash:
        raise DatasetError(f"{path}: source(s) {', '.join(clash)} already exist")

    at = text.find("\noutput:")
    if at < 0 or text.find("\nclips:", at) < 0:
        raise DatasetError(f"{path}: expected the sections in the order "
                           f"sources, output, clips")
    note = f"  # {comment}\n" if comment else ""
    source_text = note + _yaml_block(sources) if sources else ""
    clip_text = note + _yaml_block(clips) if clips else ""
    before, after = text[:at + 1], text[at + 1:]
    if source_text:
        source_text += "\n"                     # blank line before `output:`
        if not before.endswith("\n\n"):
            source_text = "\n" + source_text
    new_text = before + source_text + after.rstrip("\n") + "\n"
    if clip_text:
        new_text += "\n" + clip_text

    try:
        new = parse_manifest(yaml.safe_load(new_text), root=path.parent)
    except (DatasetError, yaml.YAMLError) as exc:
        raise DatasetError(f"{path}: the new entries are invalid: {exc}") from exc
    added = {c["name"] for c in clips}
    if (set(new.sources) != set(old.sources) | set(sources)
            or {c.name for c in new.clips} != {c.name for c in old.clips} | added):
        raise DatasetError(f"{path}: entries did not land in the right sections")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_text, encoding="utf-8")
    return new


def next_take(manifest: Manifest, prefix: str) -> int:
    """The next free take number for clip names starting with ``prefix``."""
    taken = [int(c.name[len(prefix) + 1:]) for c in manifest.clips
             if c.name.startswith(prefix + "_") and c.name[len(prefix) + 1:].isdigit()]
    return max(taken, default=0) + 1


# --------------------------------------------------------------------------
# Per-frame labels
# --------------------------------------------------------------------------

LABEL_COLUMNS = ("frame", "source_frame", "t_s", "in_view")


def read_timestamps(path: str | Path) -> list[float]:
    """Read a capture-time CSV (columns frame, t_s); returns t_s by frame."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if [int(r["frame"]) for r in rows] != list(range(len(rows))):
        raise DatasetError(f"{path}: frames must run 0, 1, 2, ... in order")
    return [float(r["t_s"]) for r in rows]


def clip_labels(manifest: Manifest, clip: Clip) -> list[tuple[int, int, float, int]]:
    """Per-frame labels of a clip: (frame, source_frame, t_s, in_view).

    ``t_s`` is the time since the clip's first frame: the capture time when
    the source has a timestamps file, otherwise frame / fps.
    """
    src = manifest.source_of(clip)
    times = None
    if src.timestamps:
        ts_path = manifest.root / src.timestamps
        if not ts_path.exists():
            raise DatasetError(f"timestamps file {ts_path} is missing")
        times = read_timestamps(ts_path)
        if len(times) != src.frames:
            raise DatasetError(f"{ts_path} has {len(times)} frames, "
                               f"source {src.name!r} has {src.frames}")

    def time_of(source_frame: int) -> float:
        return times[source_frame] if times else source_frame / src.fps

    t0 = time_of(clip.start)
    return [(k, clip.start + k, round(time_of(clip.start + k) - t0, 4),
             int(clip.object_in_view(clip.start + k)))
            for k in range(clip.n_frames)]


def write_labels(manifest: Manifest, clip: Clip) -> Path:
    """Write a clip's per-frame label file, labels/<clip>.csv."""
    path = manifest.labels_path(clip)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(LABEL_COLUMNS)
        writer.writerows(clip_labels(manifest, clip))
    return path


def read_labels(path: str | Path) -> list[dict[str, Any]]:
    """Read a label file into dicts with typed values."""
    with open(path, newline="", encoding="utf-8") as f:
        return [{"frame": int(r["frame"]), "source_frame": int(r["source_frame"]),
                 "t_s": float(r["t_s"]), "in_view": r["in_view"] == "1"}
                for r in csv.DictReader(f)]


# --------------------------------------------------------------------------
# Video helpers
# --------------------------------------------------------------------------

def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def output_size(width: int, height: int, out_width: int) -> tuple[int, int]:
    """Scale to ``out_width`` keeping the aspect ratio, with an even height.

    H.264 with 4:2:0 colour needs even dimensions; ffmpeg's ``scale=W:-2``
    rounds the same way, so both encoders produce the same size.
    """
    out_height = int(height * out_width / width)
    return out_width, out_height - out_height % 2


@dataclass(frozen=True)
class VideoInfo:
    frames: int
    fps: float
    width: int
    height: int


def video_info(path: str | Path, count: bool = False) -> VideoInfo:
    """Read a video's size and frame rate.

    The container's frame count can be an estimate, so with ``count=True``
    the frames are decoded and counted instead.
    """
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise DatasetError(f"cannot open video {path}")
    try:
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if count:
            frames = 0
            while cap.grab():
                frames += 1
        return VideoInfo(frames=frames, fps=cap.get(cv2.CAP_PROP_FPS),
                         width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                         height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
    finally:
        cap.release()


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def cut_clip(source: str | Path, out: str | Path, start: int, end: int,
             width: int, crf: int = 20, encoder: str = "auto") -> str:
    """Write frames ``[start, end)`` of ``source`` to ``out``, scaled to ``width``.

    ``encoder`` is "ffmpeg" (H.264, small files), "opencv" (MPEG-4 Part 2,
    larger files, no extra install) or "auto" (ffmpeg if installed). Both
    select frames by number, so the cut is frame-accurate, and neither keeps
    the audio track. Returns the encoder used.
    """
    if encoder == "auto":
        encoder = "ffmpeg" if ffmpeg_path() else "opencv"
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if encoder == "ffmpeg":
        _cut_ffmpeg(Path(source), out, start, end, width, crf)
    elif encoder == "opencv":
        _cut_opencv(Path(source), out, start, end, width)
    else:
        raise ValueError(f"unknown encoder {encoder!r}")
    return encoder


def _cut_ffmpeg(source: Path, out: Path, start: int, end: int, width: int,
                crf: int) -> None:
    exe = ffmpeg_path()
    if exe is None:
        raise DatasetError("ffmpeg is not installed; use encoder='opencv'")
    # select keeps frames by index (frame-accurate, unlike seeking with -ss);
    # setpts renumbers them from zero at the source frame rate.
    filters = (f"select=between(n\\,{start}\\,{end - 1}),"
               f"setpts=N/FRAME_RATE/TB,scale={width}:-2")
    cmd = [exe, "-v", "error", "-y", "-i", str(source), "-vf", filters,
           "-fps_mode", "passthrough", "-an", "-sn", "-map_metadata", "-1",
           "-c:v", "libx264", "-preset", "slow", "-crf", str(crf),
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise DatasetError(f"ffmpeg failed: {result.stderr.strip()}")


def _cut_opencv(source: Path, out: Path, start: int, end: int, width: int) -> None:
    cap = cv2.VideoCapture(str(source))
    if not cap.isOpened():
        raise DatasetError(f"cannot open video {source}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    size = output_size(int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                       int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)), width)
    writer = cv2.VideoWriter(str(out), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    if not writer.isOpened():
        cap.release()
        raise DatasetError(f"cannot write {out}")
    try:
        # Decode from the start rather than seeking: seeking to a frame number
        # is not exact for every codec, and these recordings are short.
        index = 0
        while index < end:
            ok, frame = cap.read()
            if not ok:
                raise DatasetError(f"{source} ended at frame {index}, before {end}")
            if index >= start:
                writer.write(cv2.resize(frame, size, interpolation=cv2.INTER_AREA))
            index += 1
    finally:
        writer.release()
        cap.release()


def contact_sheet(video: str | Path, clip: Clip, fps: float, step_s: float = 0.5,
                  cols: int = 6, thumb_width: int = 213) -> np.ndarray:
    """Tile a thumbnail every ``step_s`` seconds of a built clip.

    Each thumbnail is labelled with its time in the clip and its source frame
    number. The bar under it is green when the manifest says the object is in
    view and grey when it is not, so the manifest's ranges can be checked by
    eye.
    """
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise DatasetError(f"cannot open video {video}")
    step = max(1, round(step_s * fps))
    wanted = set(range(0, clip.n_frames, step))
    thumbs: list[np.ndarray] = []
    index = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if index in wanted:
                h = round(frame.shape[0] * thumb_width / frame.shape[1])
                thumb = cv2.resize(frame, (thumb_width, h), interpolation=cv2.INTER_AREA)
                src_frame = clip.source_frame(index)
                bar = (60, 180, 60) if clip.object_in_view(src_frame) else (150, 150, 150)
                thumb = cv2.copyMakeBorder(thumb, 0, 6, 0, 0, cv2.BORDER_CONSTANT, value=bar)
                label = f"{index / fps:4.1f}s f{src_frame}"
                for colour, weight in (((0, 0, 0), 3), ((255, 255, 255), 1)):
                    cv2.putText(thumb, label, (4, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45,
                                colour, weight, cv2.LINE_AA)
                thumbs.append(thumb)
            index += 1
    finally:
        cap.release()
    if not thumbs:
        raise DatasetError(f"no frames read from {video}")
    while len(thumbs) % cols:
        thumbs.append(np.zeros_like(thumbs[0]))
    rows = [np.hstack(thumbs[i:i + cols]) for i in range(0, len(thumbs), cols)]
    return np.vstack(rows)


def check_clip(manifest: Manifest, clip: Clip) -> list[str]:
    """Return a list of problems with a built clip (empty if it is fine)."""
    path = manifest.clip_path(clip)
    if not path.exists():
        return [f"{clip.name}: {path} is missing"]
    info = video_info(path, count=True)
    problems = []
    if info.frames != clip.n_frames:
        problems.append(f"{clip.name}: {info.frames} frames, manifest says {clip.n_frames}")
    if (info.width, info.height) != manifest.clip_size(clip):
        problems.append(f"{clip.name}: size {info.width}x{info.height}, "
                        f"expected {manifest.clip_size(clip)}")

    # The label file must agree with the manifest, so that editing the
    # manifest without running `refresh` is caught.
    labels_path = manifest.labels_path(clip)
    if not labels_path.exists():
        problems.append(f"{clip.name}: label file {labels_path.name} is missing")
    else:
        labels = read_labels(labels_path)
        if len(labels) != clip.n_frames:
            problems.append(f"{clip.name}: label file has {len(labels)} rows, "
                            f"manifest says {clip.n_frames} frames")
        else:
            expected = clip_labels(manifest, clip)
            if [row["in_view"] for row in labels] != [bool(e[3]) for e in expected]:
                problems.append(f"{clip.name}: label file's in_view column does not match "
                                f"the manifest; run `dataset refresh`")
    return problems
