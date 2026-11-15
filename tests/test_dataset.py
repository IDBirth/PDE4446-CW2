"""Tests for the test-dataset manifest and clip tools (pantilt.dataset).

The cutting tests use a synthetic video whose frames carry their own frame
number as a bar code: eight vertical stripes, white for a 1 bit and black for
a 0. The stripes survive scaling and lossy compression, so decoding a cut
clip shows exactly which source frames it contains.
"""

import copy

import cv2
import numpy as np
import pytest
import yaml

from pantilt.dataset import (
    DatasetError,
    contact_sheet,
    cut_clip,
    ffmpeg_path,
    output_size,
    parse_manifest,
    sha256_file,
    video_info,
)
from pantilt.tools import dataset as dataset_tool

N_BITS = 8
N_FRAMES = 40
FPS = 30.0


def write_numbered_video(path, n_frames=N_FRAMES, size=(160, 120), fps=FPS):
    """Write a video whose frame i shows i as a bar code (see module docstring)."""
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    assert writer.isOpened()
    stripe = size[0] // N_BITS
    for i in range(n_frames):
        frame = np.zeros((size[1], size[0], 3), np.uint8)
        for bit in range(N_BITS):
            if i >> bit & 1:
                frame[:, bit * stripe:(bit + 1) * stripe] = 255
        writer.write(frame)
    writer.release()
    return path


def read_number(frame):
    """Read the bar code: the brightness at the middle of each stripe."""
    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    stripe = grey.shape[1] / N_BITS
    row = grey[grey.shape[0] // 2]
    return sum(1 << bit for bit in range(N_BITS)
               if row[int((bit + 0.5) * stripe)] > 128)


def frame_numbers(path):
    """Decode a video and return the source frame number of each frame."""
    cap = cv2.VideoCapture(str(path))
    numbers = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        numbers.append(read_number(frame))
    cap.release()
    return numbers


@pytest.fixture
def numbered_video(tmp_path):
    path = write_numbered_video(tmp_path / "source.mp4")
    assert frame_numbers(path) == list(range(N_FRAMES))   # the bar code reads back
    return path


def manifest_dict(sha256="0" * 64, frames=N_FRAMES):
    """A small valid manifest: one source, an object clip and a no-object clip."""
    return {
        "sources": {"rec1": {
            "file": "data/recordings/rec1.mp4", "sha256": sha256, "frames": frames,
            "fps": FPS, "width": 160, "height": 120, "recorded": "2026-11-15",
            "camera": "test",
        }},
        "output": {"width": 80, "crf": 20},
        "clips": [
            {"name": "A_ping_pong_ball_01", "source": "rec1", "object": "ping_pong_ball",
             "frames": [5, 30], "object_frames": [[8, 15], [20, 28]],
             "description": "test clip",
             "events": [{"frames": [8, 10], "note": "enters"}]},
            {"name": "N_no_object_01", "source": "rec1", "object": None,
             "frames": [30, 40], "description": "empty"},
        ],
    }


# --------------------------------------------------------------------------
# Output size
# --------------------------------------------------------------------------

@pytest.mark.parametrize("size, width, expected", [
    ((1080, 720), 640, (640, 426)),     # 426.67 rounds down to an even height
    ((1280, 720), 640, (640, 360)),
    ((160, 120), 80, (80, 60)),
    ((100, 75), 50, (50, 36)),          # 37.5 -> 37 -> 36 (even)
])
def test_output_size_keeps_aspect_with_even_height(size, width, expected):
    assert output_size(*size, width) == expected


# --------------------------------------------------------------------------
# Cutting
# --------------------------------------------------------------------------

def test_opencv_cut_is_frame_accurate(numbered_video, tmp_path):
    out = tmp_path / "clip.mp4"
    assert cut_clip(numbered_video, out, 10, 25, width=80, encoder="opencv") == "opencv"
    assert frame_numbers(out) == list(range(10, 25))
    info = video_info(out)
    assert (info.width, info.height) == (80, 60)


@pytest.mark.skipif(ffmpeg_path() is None, reason="ffmpeg is not installed")
def test_ffmpeg_cut_is_frame_accurate(numbered_video, tmp_path):
    out = tmp_path / "clip.mp4"
    assert cut_clip(numbered_video, out, 10, 25, width=80, encoder="ffmpeg") == "ffmpeg"
    assert frame_numbers(out) == list(range(10, 25))
    info = video_info(out)
    assert (info.width, info.height) == (80, 60)
    assert info.fps == pytest.approx(FPS)


@pytest.mark.skipif(ffmpeg_path() is None, reason="ffmpeg is not installed")
def test_ffmpeg_cut_from_first_frame(numbered_video, tmp_path):
    out = tmp_path / "clip.mp4"
    cut_clip(numbered_video, out, 0, 5, width=80, encoder="ffmpeg")
    assert frame_numbers(out) == [0, 1, 2, 3, 4]


def test_cut_past_the_end_fails(numbered_video, tmp_path):
    with pytest.raises(DatasetError, match="ended"):
        cut_clip(numbered_video, tmp_path / "clip.mp4", 30, N_FRAMES + 5, width=80,
                 encoder="opencv")


def test_cut_rejects_unknown_encoder(numbered_video, tmp_path):
    with pytest.raises(ValueError):
        cut_clip(numbered_video, tmp_path / "clip.mp4", 0, 5, width=80, encoder="gif")


def test_sha256_file(tmp_path):
    path = tmp_path / "x.bin"
    path.write_bytes(b"abc")
    assert sha256_file(path) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


# --------------------------------------------------------------------------
# Manifest
# --------------------------------------------------------------------------

def test_parse_valid_manifest(tmp_path):
    manifest = parse_manifest(manifest_dict(), root=tmp_path)
    clip = manifest.clip("A_ping_pong_ball_01")
    assert (clip.start, clip.end, clip.n_frames) == (5, 30, 25)
    assert clip.object_frames == ((8, 15), (20, 28))
    assert clip.events[0].note == "enters"
    assert clip.source_frame(0) == 5
    assert manifest.clip_size(clip) == (80, 60)
    assert manifest.clip_path(clip) == tmp_path / "clips" / "A_ping_pong_ball_01.mp4"
    empty = manifest.clip("N_no_object_01")
    assert empty.object is None and empty.object_frames == ()
    with pytest.raises(DatasetError):
        manifest.clip("B_missing_01")


def test_object_in_view_uses_half_open_ranges(tmp_path):
    clip = parse_manifest(manifest_dict(), root=tmp_path).clip("A_ping_pong_ball_01")
    in_view = [f for f in range(5, 30) if clip.object_in_view(f)]
    assert in_view == list(range(8, 15)) + list(range(20, 28))


def _break(edit):
    data = manifest_dict()
    edit(data)
    return data


INVALID = {
    "unknown top-level key": lambda d: d.update(extra=1),
    "unknown clip key": lambda d: d["clips"][0].update(colour="orange"),
    "missing clip key": lambda d: d["clips"][0].pop("description"),
    "missing source key": lambda d: d["sources"]["rec1"].pop("sha256"),
    "bad clip name": lambda d: d["clips"][0].update(name="pingpong"),
    "duplicate clip name": lambda d: d["clips"][1].update(name="A_ping_pong_ball_01"),
    "unknown source": lambda d: d["clips"][0].update(source="rec2"),
    "clip past end of source": lambda d: d["clips"][1].update(frames=[30, 41]),
    "empty clip": lambda d: d["clips"][0].update(frames=[5, 5]),
    "frames not a pair": lambda d: d["clips"][0].update(frames=[5]),
    "object frames outside clip": lambda d: d["clips"][0].update(object_frames=[[4, 15]]),
    "overlapping object frames": lambda d: d["clips"][0].update(
        object_frames=[[8, 15], [14, 20]]),
    "object frames out of order": lambda d: d["clips"][0].update(
        object_frames=[[20, 28], [8, 15]]),
    "no-object clip with object frames": lambda d: d["clips"][1].update(
        object_frames=[[31, 35]]),
    "object clip without object frames": lambda d: d["clips"][0].pop("object_frames"),
    "event outside clip": lambda d: d["clips"][0]["events"].append(
        {"frames": [28, 31], "note": "x"}),
    "odd output width": lambda d: d["output"].update(width=81),
}


@pytest.mark.parametrize("case", INVALID)
def test_invalid_manifest_is_rejected(case, tmp_path):
    with pytest.raises(DatasetError):
        parse_manifest(_break(INVALID[case]), root=tmp_path)


def test_manifest_dict_itself_is_valid(tmp_path):
    # Guards the INVALID cases: each must fail because of its own edit.
    parse_manifest(copy.deepcopy(manifest_dict()), root=tmp_path)


# --------------------------------------------------------------------------
# Contact sheet
# --------------------------------------------------------------------------

def test_contact_sheet_layout_and_in_view_bar(numbered_video, tmp_path):
    data = manifest_dict()
    data["clips"][0].update(frames=[0, 40], object_frames=[[10, 20]], events=[])
    clip = parse_manifest(data, root=tmp_path).clip("A_ping_pong_ball_01")

    # One thumbnail every 0.2 s = every 6 frames: frames 0, 6, ..., 36 = 7 thumbs,
    # 6 per row -> 2 rows. Thumbnails are 40x30 plus a 6-pixel bar.
    sheet = contact_sheet(numbered_video, clip, FPS, step_s=0.2, cols=6, thumb_width=40)
    assert sheet.shape == (2 * 36, 6 * 40, 3)

    def bar(index):
        row, col = divmod(index, 6)
        return sheet[row * 36 + 33, col * 40 + 20]

    green, grey = (60, 180, 60), (150, 150, 150)
    assert tuple(bar(0)) == grey        # frame 0: not in view
    assert tuple(bar(2)) == green       # frame 12: in view
    assert tuple(bar(4)) == grey        # frame 24: not in view


# --------------------------------------------------------------------------
# Command-line tool
# --------------------------------------------------------------------------

def write_manifest(tmp_path, data):
    path = tmp_path / "dataset" / "manifest.yaml"
    path.parent.mkdir()
    path.write_text(yaml.safe_dump(data))
    return path


def test_build_then_check(numbered_video, tmp_path, capsys):
    path = write_manifest(tmp_path, manifest_dict(sha256=sha256_file(numbered_video)))
    args = ["--manifest", str(path)]
    assert dataset_tool.main(args + ["check"]) == 1          # nothing built yet
    assert dataset_tool.main(args + ["build", "--source", str(numbered_video),
                                     "--encoder", "opencv"]) == 0
    clips = path.parent / "clips"
    assert frame_numbers(clips / "A_ping_pong_ball_01.mp4") == list(range(5, 30))
    assert frame_numbers(clips / "N_no_object_01.mp4") == list(range(30, 40))
    assert (path.parent / "sheets" / "A_ping_pong_ball_01.jpg").exists()
    assert dataset_tool.main(args + ["check"]) == 0
    assert "sha256 OK" in capsys.readouterr().out


def test_check_catches_a_clip_of_the_wrong_length(numbered_video, tmp_path):
    path = write_manifest(tmp_path, manifest_dict(sha256=sha256_file(numbered_video)))
    clip = path.parent / "clips" / "N_no_object_01.mp4"
    cut_clip(numbered_video, clip, 30, 39, width=80, encoder="opencv")   # one short
    assert dataset_tool.main(["--manifest", str(path), "check",
                              "--clip", "N_no_object_01"]) == 1


def test_build_refuses_a_different_source_file(numbered_video, tmp_path, capsys):
    path = write_manifest(tmp_path, manifest_dict(sha256="f" * 64))
    code = dataset_tool.main(["--manifest", str(path), "build",
                              "--source", str(numbered_video), "--encoder", "opencv"])
    assert code == 2
    assert "does not match" in capsys.readouterr().err
    assert not (path.parent / "clips").exists()


def test_build_can_skip_the_hash_check(numbered_video, tmp_path):
    path = write_manifest(tmp_path, manifest_dict(sha256="f" * 64))
    assert dataset_tool.main(["--manifest", str(path), "build", "--no-verify",
                              "--source", str(numbered_video), "--encoder", "opencv",
                              "--clip", "N_no_object_01"]) == 0
    assert frame_numbers(path.parent / "clips" / "N_no_object_01.mp4") == list(range(30, 40))


def test_list_shows_each_clip(tmp_path, capsys):
    path = write_manifest(tmp_path, manifest_dict())
    assert dataset_tool.main(["--manifest", str(path), "list", "-v"]) == 0
    out = capsys.readouterr().out
    assert "A_ping_pong_ball_01" in out and "N_no_object_01" in out
    assert "enters" in out
