"""Tests for the recording tool (pantilt.tools.record).

The session logic is tested directly with fake frames and a fake clock. The
end-to-end tests run the whole tool with a bar-coded video standing in for the
camera (tests/videos.py), so they can check exactly which frames each take
recorded, through to the built clips.
"""

import datetime as dt

import numpy as np
import pytest

from pantilt.dataset import load_manifest, read_labels, read_timestamps
from pantilt.tools import dataset as dataset_tool
from pantilt.tools import record
from pantilt.tools.record import (Session, find_camera, object_ranges, opencv_order,
                                  parse_camera_list)
from tests.videos import frame_numbers, write_numbered_video

FRAME = np.zeros((48, 64, 3), np.uint8)
DT = 1 / 30


class FakeWriter:
    def __init__(self, path):
        self.path = path
        self.frames = 0
        path.write_bytes(b"")              # the session deletes discarded takes

    def write(self, image):
        self.frames += 1

    def release(self):
        pass


def make_session(tmp_path, letters=("A", "B"), **kwargs):
    return Session(list(letters), tmp_path / "rec", FakeWriter, **kwargs)


def feed(session, n, start=0.0):
    """Feed n frames at 30 fps from time ``start``; returns the next time."""
    t = start
    for _ in range(n):
        session.frame(FRAME, t)
        t += DT
    return t


# --------------------------------------------------------------------------
# Labels from Space presses
# --------------------------------------------------------------------------

@pytest.mark.parametrize("flags, expected", [
    ([], []),
    ([True] * 4, [[0, 4]]),
    ([False] * 3, []),
    ([True, True, False, False, True], [[0, 2], [4, 5]]),
    ([False, True, True, False], [[1, 3]]),
])
def test_object_ranges(flags, expected):
    assert object_ranges(flags) == expected


# --------------------------------------------------------------------------
# Session state machine
# --------------------------------------------------------------------------

def test_waits_for_enter_then_counts_down_then_records(tmp_path):
    session = make_session(tmp_path, countdown_s=1.0)
    t = feed(session, 10)                          # waiting: nothing recorded
    assert session.state == "waiting" and session.take is None
    session.press("enter", t)
    assert session.state == "countdown"
    t = feed(session, 29, t)                       # 0.97 s: still counting down
    assert session.state == "countdown"
    t = feed(session, 31, t)                       # countdown ends, recording starts
    assert session.state == "recording"
    assert session.take.frames == 30
    assert session.take.timestamps[0] == pytest.approx(0.0, abs=DT)
    assert session.take.timestamps[-1] - session.take.timestamps[0] == pytest.approx(29 * DT)


def test_enter_ends_the_take_and_starts_the_next_countdown(tmp_path):
    session = make_session(tmp_path, countdown_s=0.5)
    session.press("enter", 0.0)
    session.press("enter", 0.1)                    # Enter during a countdown skips it
    assert session.state == "recording" and session.letter == "A"
    t = feed(session, 20, 0.1)
    session.press("enter", t)
    assert [take.letter for take in session.finished] == ["A"]
    assert session.finished[0].frames == 20
    assert session.state == "countdown" and session.letter == "B"
    t = feed(session, 15 + 10, t)                  # 0.5 s countdown, then 10 frames
    session.press("enter", t)
    assert [take.frames for take in session.finished] == [20, 10]
    assert session.done


def test_space_marks_the_object_out_of_view_and_back(tmp_path):
    session = make_session(tmp_path, letters=["A"], countdown_s=0)
    session.press("enter", 0.0)
    t = feed(session, 5)
    session.press("space", t)
    t = feed(session, 3, t)
    session.press("space", t)
    t = feed(session, 4, t)
    session.press("enter", t)
    take = session.finished[0]
    assert take.in_view == [True] * 5 + [False] * 3 + [True] * 4
    assert object_ranges(take.in_view) == [[0, 5], [8, 12]]


def test_no_object_take_ignores_space(tmp_path):
    session = make_session(tmp_path, letters=["N"], countdown_s=0)
    session.press("enter", 0.0)
    feed(session, 3)
    session.press("space", 0.1)
    feed(session, 3, 0.1)
    assert session.take.object is None
    assert session.take.in_view == [False] * 6


def test_quit_discards_the_take_in_progress_and_keeps_finished_ones(tmp_path):
    session = make_session(tmp_path, countdown_s=0)
    session.press("enter", 0.0)
    t = feed(session, 5)
    session.press("enter", t)                      # A finished
    t = feed(session, 5, t)                        # B recording
    b_path = session.take.path
    session.press("quit", t)
    assert session.done
    assert [take.letter for take in session.finished] == ["A"]
    assert session.discarded == ["B"]
    assert not b_path.exists()


def test_duration_ends_each_take_without_enter(tmp_path):
    session = make_session(tmp_path, countdown_s=0.2, duration_s=0.5, autostart=True)
    feed(session, 100)
    assert session.done
    # 0.5 s at 30 fps is 15 frames per take; floating-point time may add one.
    assert [take.frames for take in session.finished] in ([15, 15], [16, 16], [15, 16])


def test_a_take_with_no_frames_is_discarded(tmp_path):
    session = make_session(tmp_path, letters=["A"], countdown_s=0)
    session.press("enter", 0.0)
    session.press("enter", 0.0)                    # ended before any frame arrived
    assert session.finished == [] and session.discarded == ["A"]


def test_the_same_object_twice_gets_two_files(tmp_path):
    session = make_session(tmp_path, letters=["A", "A"], countdown_s=0)
    session.press("enter", 0.0)
    t = feed(session, 2)
    session.press("enter", t)
    t = feed(session, 2, t)
    session.press("enter", t)
    paths = [take.path.name for take in session.finished]
    assert paths == ["A_ping_pong_ball.avi", "A_ping_pong_ball_2.avi"]


def test_preview_draws_in_every_state(tmp_path):
    session = make_session(tmp_path, countdown_s=1.0)
    image = np.zeros((480, 640, 3), np.uint8)
    for action in (None, "enter", "enter"):        # waiting, countdown, recording
        if action:
            session.press(action, 0.0)
        session.frame(image, 0.0)
        view = record.draw_preview(image, session, 0.0, "in_lab")
        assert view.shape == image.shape and view.any()
    assert not image.any()                         # the camera frame is not drawn on


# --------------------------------------------------------------------------
# Camera discovery and session names
# --------------------------------------------------------------------------

# system_profiler SPCameraDataType on the development MacBook.
SYSTEM_PROFILER = """\
Camera:

    FaceTime HD Camera:

      Model ID: FaceTime HD Camera
      Unique ID: 47B4B64B-7067-4B9C-AD2B-AE273A71F4B5

    Logi C270 HD WebCam:

      Model ID: UVC Camera VendorID_1133 ProductID_2085
      Unique ID: 0x1130000046d0825

"""


def test_the_c270_gets_opencvs_index_not_ffmpegs():
    # OpenCV numbers cameras by unique ID: the C270 is 0 here, although
    # ffmpeg lists it as 1. Passing ffmpeg's number opened the built-in camera.
    cameras = opencv_order(parse_camera_list(SYSTEM_PROFILER))
    assert cameras == [(0, "Logi C270 HD WebCam"), (1, "FaceTime HD Camera")]
    assert find_camera("C270", cameras) == (0, "Logi C270 HD WebCam")
    assert find_camera("Brio", cameras) is None


def test_session_ids_do_not_collide(tmp_path):
    now = dt.datetime(2026, 11, 16, 14, 30, 5)
    assert record.unique_session_id(tmp_path, now) == "2026-11-16_143005"
    (tmp_path / "2026-11-16_143005").mkdir()
    assert record.unique_session_id(tmp_path, now) == "2026-11-16_143005_2"


# --------------------------------------------------------------------------
# End to end: record -> manifest -> clips, labels, sheets
# --------------------------------------------------------------------------

@pytest.fixture
def camera_video(tmp_path):
    """A 120-frame bar-coded video at 640x480, standing in for the camera."""
    return write_numbered_video(tmp_path / "camera.mp4", n_frames=120, size=(640, 480))


def run_record(tmp_path, camera_video, *more):
    return record.main(["--set", "in_lab", "--camera", str(camera_video), "--no-preview",
                        "--dataset-dir", str(tmp_path / "dataset"),
                        "--recordings-dir", str(tmp_path / "recordings"), *more])


def test_recording_session_end_to_end(tmp_path, camera_video):
    # A test video's clock is frame / 30. Countdown 0.2 s = 6 frames, then
    # 0.5 s = 15 frames of A; then 6 more frames of countdown and 15 of N.
    code = run_record(tmp_path, camera_video, "--duration", "0.5", "--countdown", "0.2",
                      "--objects", "A", "N", "--notes", "test lighting")
    assert code == 0
    manifest = load_manifest(tmp_path / "dataset" / "in_lab" / "manifest.yaml")
    assert [c.name for c in manifest.clips] == ["A_ping_pong_ball_01", "N_no_object_01"]

    a, n = manifest.clips
    assert a.object == "ping_pong_ball" and a.object_frames == ((0, a.n_frames),)
    assert n.object is None and n.object_frames == ()
    assert "test lighting" in manifest.source_of(a).notes

    # Each built clip holds a run of consecutive camera frames: none lost or repeated.
    a_frames = frame_numbers(manifest.clip_path(a))
    n_frames = frame_numbers(manifest.clip_path(n))
    assert a_frames == list(range(a_frames[0], a_frames[0] + a.n_frames))
    assert n_frames == list(range(n_frames[0], n_frames[0] + n.n_frames))
    assert a_frames[0] == 6                        # after the 0.2 s countdown
    assert n_frames[0] - a_frames[-1] - 1 == 6     # the countdown between takes

    # Capture times and per-frame labels were written and agree with the clip.
    times = read_timestamps(manifest.root / manifest.source_of(a).timestamps)
    assert len(times) == a.n_frames and times[0] == 0.0
    labels = read_labels(manifest.labels_path(a))
    assert all(row["in_view"] for row in labels)
    assert not any(row["in_view"] for row in read_labels(manifest.labels_path(n)))
    assert dataset_tool.main(["check", "--manifest", str(manifest.root / "manifest.yaml")]) == 0


def test_a_second_session_continues_the_take_numbers(tmp_path, camera_video):
    args = ("--duration", "0.3", "--countdown", "0", "--objects", "A", "--no-build")
    assert run_record(tmp_path, camera_video, *args) == 0
    assert run_record(tmp_path, camera_video, *args) == 0
    manifest = load_manifest(tmp_path / "dataset" / "in_lab" / "manifest.yaml")
    assert [c.name for c in manifest.clips] == ["A_ping_pong_ball_01", "A_ping_pong_ball_02"]
    assert len({c.source for c in manifest.clips}) == 2
    assert len(list((tmp_path / "recordings" / "in_lab").iterdir())) == 2


def test_out_of_view_marks_become_the_clips_object_frames(tmp_path):
    # Record with the real Motion JPEG writer, pressing Space twice in take A.
    def open_writer(path):
        import cv2
        return cv2.VideoWriter(str(path), cv2.CAP_OPENCV_MJPEG,
                               cv2.VideoWriter_fourcc(*"MJPG"), 30, (64, 48))

    session = Session(["A", "N"], tmp_path / "rec", open_writer, countdown_s=0)
    session.press("enter", 0.0)
    t = feed(session, 10)
    session.press("space", t)                      # out of view after frame 10
    t = feed(session, 5, t)
    session.press("space", t)                      # back from frame 15
    t = feed(session, 5, t)
    session.press("enter", t)
    t = feed(session, 4, t)
    session.press("enter", t)
    manifest, names = record.save_takes(session.finished, "in_lab", "s1", 30, (64, 48),
                                        "test", dataset_dir=tmp_path / "dataset")
    assert names == ["A_ping_pong_ball_01", "N_no_object_01"]
    assert manifest.clip(names[0]).object_frames == ((0, 10), (15, 20))
    assert manifest.clip(names[1]).object_frames == ()
    assert manifest.source_of(manifest.clip(names[0])).frames == 20


def test_without_a_window_or_terminal_a_duration_is_needed(tmp_path, camera_video, capsys):
    assert run_record(tmp_path, camera_video) == 2
    assert "--duration" in capsys.readouterr().err


def test_unknown_set_is_rejected(tmp_path, camera_video):
    with pytest.raises(SystemExit):
        record.main(["--set", "lab", "--camera", str(camera_video)])
