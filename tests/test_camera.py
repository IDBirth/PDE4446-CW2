"""Tests for the video-file frame source (the webcam needs hardware)."""

import time

import cv2
import numpy as np
import pytest

from pantilt.camera import (VideoFileSource, find_camera, is_camera, open_source,
                            opencv_order, parse_camera_list, resolve_camera)


@pytest.fixture
def clip(tmp_path):
    """A 10-frame, 20 FPS video whose frames have brightness 0, 20, 40, ..."""
    path = tmp_path / "clip.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 20.0, (64, 48))
    for i in range(10):
        writer.write(np.full((48, 64, 3), i * 20, np.uint8))
    writer.release()
    return path


def test_reads_every_frame_in_order(clip):
    with VideoFileSource(clip) as source:
        assert (source.width, source.height) == (64, 48)
        frames = []
        while (frame := source.read()) is not None:
            frames.append(frame)
    assert [f.index for f in frames] == list(range(10))
    assert [f.t for f in frames] == pytest.approx([i / 20 for i in range(10)])
    brightness = [int(f.image.mean()) for f in frames]
    assert brightness == sorted(brightness)              # order preserved


def test_realtime_playback_takes_the_recorded_duration(clip):
    start = time.monotonic()
    with VideoFileSource(clip, realtime=True) as source:
        while source.read() is not None:
            pass
    assert time.monotonic() - start >= 0.4               # 9 frame gaps at 20 FPS = 0.45 s


def test_loop_restarts_at_the_end(clip):
    with VideoFileSource(clip, loop=True) as source:
        frames = [source.read() for _ in range(15)]
    assert all(f is not None for f in frames)
    assert frames[10].image.mean() < frames[9].image.mean()   # back to the dark first frame


def test_open_source_picks_file_for_paths(clip):
    with open_source(str(clip)) as source:
        assert source.live is False


def test_missing_file_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        VideoFileSource(tmp_path / "nope.mp4")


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


def test_camera_list_is_parsed_with_unique_ids():
    assert parse_camera_list(SYSTEM_PROFILER) == [
        ("FaceTime HD Camera", "47B4B64B-7067-4B9C-AD2B-AE273A71F4B5"),
        ("Logi C270 HD WebCam", "0x1130000046d0825")]


def test_cameras_are_numbered_by_unique_id_like_opencv():
    # Checked on the development MacBook: OpenCV index 0 gave the same image
    # as ffmpeg's "Logi C270 HD WebCam", and index 1 offered 1920x1080, which
    # the C270 cannot. ffmpeg's own list has them the other way round.
    cameras = opencv_order(parse_camera_list(SYSTEM_PROFILER))
    assert cameras == [(0, "Logi C270 HD WebCam"), (1, "FaceTime HD Camera")]
    assert find_camera("C270", cameras) == (0, "Logi C270 HD WebCam")


def test_the_c270_index_depends_on_the_other_cameras_ids():
    # A camera whose ID sorts before the C270's pushes it to index 1.
    cameras = opencv_order([("Logi C270 HD WebCam", "0x1130000046d0825"),
                            ("Desk Camera", "0x0110000012340001")])
    assert find_camera("C270", cameras) == (1, "Logi C270 HD WebCam")


def test_auto_uses_the_c270_and_falls_back_to_the_first_camera():
    c270 = opencv_order(parse_camera_list(SYSTEM_PROFILER))
    assert resolve_camera("auto", lambda: find_camera("C270", c270)) == (
        0, "Logi C270 HD WebCam")
    assert resolve_camera("auto", lambda: None)[0] == 0


def test_indexes_and_files():
    assert resolve_camera(2) == (2, "camera 2")
    assert resolve_camera("1") == (1, "camera 1")
    assert is_camera("auto") and is_camera(0) and is_camera("1")
    assert not is_camera("clip.mp4")
    with pytest.raises(ValueError):
        resolve_camera("clip.mp4")
