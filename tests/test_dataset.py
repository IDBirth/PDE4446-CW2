"""Tests for the test-dataset manifest, labels and clip tools (pantilt.dataset).

The cutting tests use a synthetic video whose frames carry their own frame
number as a bar code (tests/videos.py), so decoding a cut clip shows exactly
which source frames it contains.
"""

import copy

import pytest
import yaml

from pantilt.dataset import (
    SETS,
    DatasetError,
    append_to_manifest,
    clip_labels,
    contact_sheet,
    cut_clip,
    ffmpeg_path,
    load_manifest,
    load_sets,
    manifest_path,
    new_manifest_text,
    next_take,
    output_size,
    parse_manifest,
    read_labels,
    sha256_file,
    video_info,
    write_labels,
)
from pantilt.tools import dataset as dataset_tool
from tests.videos import FPS, frame_numbers, write_numbered_video

N_FRAMES = 40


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


def run(command, path, *more):
    """Run the dataset tool on one manifest file; returns its exit code."""
    return dataset_tool.main([command, "--manifest", str(path), *more])


def test_build_then_check(numbered_video, tmp_path, capsys):
    path = write_manifest(tmp_path, manifest_dict(sha256=sha256_file(numbered_video)))
    assert run("check", path) == 1                       # nothing built yet
    assert run("build", path, "--source", str(numbered_video), "--encoder", "opencv") == 0
    root = path.parent
    assert frame_numbers(root / "clips" / "A_ping_pong_ball_01.mp4") == list(range(5, 30))
    assert frame_numbers(root / "clips" / "N_no_object_01.mp4") == list(range(30, 40))
    assert (root / "sheets" / "A_ping_pong_ball_01.jpg").exists()
    labels = read_labels(root / "labels" / "A_ping_pong_ball_01.csv")
    assert [row["source_frame"] for row in labels] == list(range(5, 30))
    assert run("check", path) == 0
    assert "sha256 OK" in capsys.readouterr().out


def test_check_catches_a_clip_of_the_wrong_length(numbered_video, tmp_path):
    path = write_manifest(tmp_path, manifest_dict(sha256=sha256_file(numbered_video)))
    clip = path.parent / "clips" / "N_no_object_01.mp4"
    cut_clip(numbered_video, clip, 30, 39, width=80, encoder="opencv")   # one short
    assert run("check", path, "--clip", "N_no_object_01") == 1


def test_check_catches_labels_out_of_date_and_refresh_fixes_them(numbered_video, tmp_path):
    path = write_manifest(tmp_path, manifest_dict(sha256=sha256_file(numbered_video)))
    assert run("build", path, "--source", str(numbered_video), "--encoder", "opencv") == 0
    data = manifest_dict(sha256=sha256_file(numbered_video))
    data["clips"][0]["object_frames"] = [[8, 12]]                 # edit by hand
    path.write_text(yaml.safe_dump(data))
    assert run("check", path) == 1
    assert run("refresh", path) == 0
    assert run("check", path) == 0


def test_build_refuses_a_different_source_file(numbered_video, tmp_path, capsys):
    path = write_manifest(tmp_path, manifest_dict(sha256="f" * 64))
    code = run("build", path, "--source", str(numbered_video), "--encoder", "opencv")
    assert code == 2
    assert "does not match" in capsys.readouterr().err
    assert not (path.parent / "clips").exists()


def test_build_can_skip_the_hash_check(numbered_video, tmp_path):
    path = write_manifest(tmp_path, manifest_dict(sha256="f" * 64))
    assert run("build", path, "--no-verify", "--source", str(numbered_video),
               "--encoder", "opencv", "--clip", "N_no_object_01") == 0
    assert frame_numbers(path.parent / "clips" / "N_no_object_01.mp4") == list(range(30, 40))


def test_unknown_clip_name_is_an_error(tmp_path, capsys):
    path = write_manifest(tmp_path, manifest_dict())
    assert run("list", path, "--clip", "B_missing_01") == 2
    assert "B_missing_01" in capsys.readouterr().err


def test_list_shows_each_clip(tmp_path, capsys):
    path = write_manifest(tmp_path, manifest_dict())
    assert run("list", path, "-v") == 0
    out = capsys.readouterr().out
    assert "A_ping_pong_ball_01" in out and "N_no_object_01" in out
    assert "enters" in out


# --------------------------------------------------------------------------
# Labels
# --------------------------------------------------------------------------

def test_labels_use_frame_times_without_a_timestamps_file(tmp_path):
    manifest = parse_manifest(manifest_dict(), root=tmp_path)
    rows = clip_labels(manifest, manifest.clip("A_ping_pong_ball_01"))
    assert len(rows) == 25
    assert rows[0] == (0, 5, 0.0, 0)
    assert rows[3] == (3, 8, 0.1, 1)                   # frame 8: first in view
    assert [r[3] for r in rows] == [int(5 + k in range(8, 15) or 5 + k in range(20, 28))
                                    for k in range(25)]


def test_labels_use_capture_times_from_a_timestamps_file(tmp_path):
    data = manifest_dict()
    data["sources"]["rec1"]["timestamps"] = "timestamps/rec1.csv"
    (tmp_path / "timestamps").mkdir()
    # Uneven capture times, as from a real camera: frame i at 0.04 * i, plus a gap.
    times = [0.04 * i + (0.1 if i >= 20 else 0.0) for i in range(N_FRAMES)]
    (tmp_path / "timestamps" / "rec1.csv").write_text(
        "frame,t_s\n" + "".join(f"{i},{t:.4f}\n" for i, t in enumerate(times)))
    manifest = parse_manifest(data, root=tmp_path)
    clip = manifest.clip("A_ping_pong_ball_01")
    rows = clip_labels(manifest, clip)
    assert rows[0][2] == 0.0                            # relative to the clip start
    assert rows[1][2] == pytest.approx(0.04)
    assert rows[15][2] == pytest.approx(0.04 * 15 + 0.1)   # source frame 20, after the gap
    path = write_labels(manifest, clip)
    assert [r["t_s"] for r in read_labels(path)] == [r[2] for r in rows]


def test_labels_need_the_timestamps_file_to_match_the_source(tmp_path):
    data = manifest_dict()
    data["sources"]["rec1"]["timestamps"] = "timestamps/rec1.csv"
    (tmp_path / "timestamps").mkdir()
    (tmp_path / "timestamps" / "rec1.csv").write_text("frame,t_s\n0,0.0\n1,0.033\n")
    manifest = parse_manifest(data, root=tmp_path)
    with pytest.raises(DatasetError, match="2 frames"):
        clip_labels(manifest, manifest.clip("A_ping_pong_ball_01"))


# --------------------------------------------------------------------------
# Sets and writing manifests
# --------------------------------------------------------------------------

def test_sets_are_in_lab_and_out_of_lab():
    assert SETS == ("in_lab", "out_of_lab")
    with pytest.raises(DatasetError, match="unknown set"):
        manifest_path("lab")
    assert [m.set_name for m in load_sets()] == list(SETS)


def test_new_manifest_is_valid_and_empty(tmp_path):
    path = tmp_path / "in_lab" / "manifest.yaml"
    path.parent.mkdir()
    path.write_text(new_manifest_text("in_lab"))
    manifest = load_manifest(path)
    assert manifest.clips == () and manifest.sources == {}
    assert manifest.set_name == "in_lab"


NEW_SOURCE = {"rec2": {"file": "data/recordings/in_lab/x/A.avi", "sha256": "1" * 64,
                       "frames": 30, "fps": 30, "width": 640, "height": 480,
                       "recorded": "2026-11-16", "camera": "test"}}
NEW_CLIP = {"name": "A_ping_pong_ball_02", "source": "rec2", "object": "ping_pong_ball",
            "frames": [0, 30], "object_frames": [[0, 12], [20, 30]],
            "description": "second take"}


def test_append_keeps_comments_and_existing_entries(tmp_path):
    original = MANIFEST_WITH_COMMENTS
    path = tmp_path / "out_of_lab" / "manifest.yaml"
    path.parent.mkdir()
    path.write_text(original)
    manifest = append_to_manifest(path, NEW_SOURCE, [NEW_CLIP], comment="Session test")
    text = path.read_text()
    for line in original.splitlines():
        assert line in text                             # nothing removed, comments kept
    assert "  # Session test" in text
    assert [c.name for c in manifest.clips] == ["A_ping_pong_ball_01", "A_ping_pong_ball_02"]
    assert manifest.clip("A_ping_pong_ball_02").object_frames == ((0, 12), (20, 30))
    assert set(manifest.sources) == {"rec1", "rec2"}
    assert "frames: [0, 30]" in text                    # short lists stay on one line
    assert load_manifest(path) == manifest


def test_append_creates_a_missing_manifest(tmp_path):
    path = tmp_path / "in_lab" / "manifest.yaml"
    manifest = append_to_manifest(path, NEW_SOURCE, [NEW_CLIP])
    assert path.exists() and [c.name for c in manifest.clips] == ["A_ping_pong_ball_02"]
    assert "in_lab set" in path.read_text()


def test_append_rejects_invalid_entries_and_leaves_the_file_alone(tmp_path):
    path = tmp_path / "out_of_lab" / "manifest.yaml"
    path.parent.mkdir()
    path.write_text(MANIFEST_WITH_COMMENTS)
    bad = dict(NEW_CLIP, frames=[0, 31])                # past the end of the source
    with pytest.raises(DatasetError):
        append_to_manifest(path, NEW_SOURCE, [bad])
    duplicate = dict(NEW_CLIP, name="A_ping_pong_ball_01")
    with pytest.raises(DatasetError):
        append_to_manifest(path, NEW_SOURCE, [duplicate])
    same_source_name = {"rec1": NEW_SOURCE["rec2"]}     # would replace the old rec1
    with pytest.raises(DatasetError, match="already exist"):
        append_to_manifest(path, same_source_name, [dict(NEW_CLIP, source="rec1")])
    assert path.read_text() == MANIFEST_WITH_COMMENTS


def test_next_take_numbers_follow_the_highest(tmp_path):
    data = manifest_dict()
    data["clips"][1]["name"] = "A_ping_pong_ball_04"
    data["clips"][1]["object"] = "ping_pong_ball"
    data["clips"][1]["object_frames"] = [[30, 40]]
    manifest = parse_manifest(data, root=tmp_path)
    assert next_take(manifest, "A_ping_pong_ball") == 5
    assert next_take(manifest, "B_stress_ball") == 1


MANIFEST_WITH_COMMENTS = """\
# A hand-written manifest with comments that must survive appends.

sources:
  rec1:
    file: data/recordings/rec1.mp4   # the original
    sha256: "{sha}"
    frames: 40
    fps: 30
    width: 160
    height: 120
    recorded: "2026-11-15"
    camera: test

output:
  width: 80       # half size
  crf: 20

clips:
  - name: A_ping_pong_ball_01
    source: rec1
    object: ping_pong_ball
    frames: [5, 30]
    object_frames:
      - [8, 15]
    description: first take   # by hand
""".format(sha="0" * 64)
