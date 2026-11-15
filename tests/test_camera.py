"""Tests for the video-file frame source (the webcam needs hardware)."""

import time

import cv2
import numpy as np
import pytest

from pantilt.camera import (VideoFileSource, camera_index, open_source,
                            parse_avfoundation_devices)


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


FFMPEG_LIST = """\
[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] FaceTime HD Camera
[AVFoundation indev @ 0x1] [1] Logi C270 HD WebCam
[AVFoundation indev @ 0x1] [2] Capture screen 0
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] MacBook Pro Microphone
[AVFoundation indev @ 0x1] [1] Logi C270 HD WebCam
"""


def test_camera_list_has_only_video_devices():
    assert parse_avfoundation_devices(FFMPEG_LIST) == [
        (0, "FaceTime HD Camera"), (1, "Logi C270 HD WebCam"), (2, "Capture screen 0")]


def test_auto_picks_the_c270_not_the_built_in_camera():
    def finder():
        names = parse_avfoundation_devices(FFMPEG_LIST)
        return next((i, n) for i, n in names if "C270" in n)
    assert camera_index("auto", finder) == 1


def test_auto_falls_back_to_the_first_camera():
    assert camera_index("auto", lambda: None) == 0


def test_indexes_and_files():
    assert camera_index(2) == 2
    assert camera_index("1") == 1
    assert camera_index("clip.mp4") is None
