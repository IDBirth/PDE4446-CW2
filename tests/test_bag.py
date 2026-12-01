"""Tests for the bag: recording, reading back and measuring delay."""

import json
import math
import os
import time

import cv2
import numpy as np
import pytest

from pantilt import bag as bag_module
from pantilt.bag import Bag, BagWriter, command_at
from pantilt.camera import Frame
from pantilt.geometry import CameraModel
from pantilt.mock_board import MockBoard
from pantilt.runlog import RunLog
from pantilt.serial_link import RigLink
from pantilt.tools import bag as tool
from tests.test_tracking_control import Rig, scene
from tests.videos import read_number

CAMERA = CameraModel(640, 480, 45.2, 34.7)
posix_only = pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs pseudo-terminals")


def numbered(i):
    image = np.zeros((120, 160, 3), np.uint8)
    for bit in range(8):
        if i >> bit & 1:
            image[:, bit * 20:(bit + 1) * 20] = 255
    return image


class TestWriteAndRead:
    def test_every_video_frame_belongs_to_its_message(self, tmp_path):
        w = BagWriter(tmp_path)
        for i in range(40):
            w.image(Frame(numbered(i), i, 100 + i / 30), video=i % 3 != 0)
        w.close()
        got = [(m["frame"], read_number(image)) for m, image in Bag(tmp_path).images()]
        assert got == [(i, i) for i in range(40) if i % 3 != 0]
        numbers = [m["video"] for m in Bag(tmp_path).topic("/camera") if m["frame"] % 3]
        assert numbers == list(range(len(got)))

    def test_messages_come_back_in_time_order(self, tmp_path):
        w = BagWriter(tmp_path)
        w.write("/b", 2.0, x=1)
        w.write("/a", 1.0, text="hello")
        w.close()
        w.write("/late", 3.0)                # after closing: ignored
        bag = Bag(tmp_path)
        assert [m["topic"] for m in bag.messages] == ["/a", "/b"]
        assert bag.topic("/a")[0]["text"] == "hello" and bag.topics == {"/a": 1, "/b": 1}

    def test_slow_disk_drops_video_but_keeps_the_numbers_right(self, tmp_path, monkeypatch):
        monkeypatch.setattr(bag_module, "MAX_QUEUED_IMAGES", 2)
        w = BagWriter(tmp_path)
        for i in range(120):                 # far faster than it can write
            w.image(Frame(cv2.resize(numbered(i), (640, 480)), i, float(i)))
        w.close()
        bag = Bag(tmp_path)
        assert w.video_dropped > 0 and len(bag.topic("/camera")) == 120
        for m, image in bag.images():
            assert read_number(image) == m["frame"]

    def test_a_crashed_recording_can_still_be_read(self, tmp_path):
        (tmp_path / "messages.jsonl").write_text(
            json.dumps({"t": 1, "topic": "/a"}) + "\n" + '{"t": 2, "top')
        assert len(Bag(tmp_path).messages) == 1

    def test_not_a_bag(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            Bag(tmp_path)


@posix_only
class TestSerialTap:
    def record(self, **kwargs):
        seen = []
        with MockBoard(**kwargs) as board:
            link = RigLink(board.port, boot_wait_s=0.05, keepalive_s=0.05, ack_timeout_s=0.03,
                           tap=lambda topic, t, **d: seen.append({"topic": topic, "t": t, **d}))
            with link:
                link.set_target(0.25, -0.5)
                time.sleep(0.25)
        return seen

    def test_commands_and_replies_are_recorded(self):
        seen = self.record()
        tx = [m for m in seen if m["topic"] == "/serial/tx"]
        rx = [m for m in seen if m["topic"] == "/serial/rx"]
        assert tx[0]["line"] == "0.250 -0.500" and not tx[0]["keepalive"]
        assert tx[1]["keepalive"]
        assert rx[0]["ack"] and rx[0]["data"].endswith("OK")
        assert rx[0]["rtt_ms"] == pytest.approx((rx[0]["t"] - tx[0]["t"]) * 1000, abs=0.1)
        states = [m["state"] for m in seen if m["topic"] == "/serial/state"]
        assert states[:2] == ["booting", "ready"] and states[-1] == "closed"

    def test_silence_is_recorded_as_a_timeout(self):
        rx = [m for m in self.record(mute=True) if m["topic"] == "/serial/rx"]
        assert rx and rx[0]["timeout"] and not rx[0]["ack"]

    def test_a_broken_tap_does_not_stop_the_link(self):
        def broken(*a, **k):
            raise RuntimeError("disk full")
        with MockBoard() as board, RigLink(board.port, boot_wait_s=0.05, tap=broken) as link:
            link.set_target(0.1, 0.1)
            time.sleep(0.2)
            assert link.stats.acked >= 1 and link.stats.errors == 0


@posix_only
def test_a_run_records_every_stage_on_one_clock(tmp_path):
    with MockBoard() as board:
        log = RunLog("ball", {}, base=tmp_path)
        link = RigLink(board.port, boot_wait_s=0.05, tap=log.bag.write)
        with link:
            rig = Rig(link=link)
            rig.engine.arm()
            for i in range(20):
                frame = Frame(np.zeros((480, 640, 3), np.uint8), i, time.monotonic())
                result = rig.engine.step(frame)
                log.write(result, "ball", link.stats, 1.0, time.monotonic())
                time.sleep(0.02)
        log.close()
    stages = tool.chain(Bag(log.folder))
    assert len(stages["written -> OK received"]) >= 10
    assert len(stages["target set -> written to serial"]) >= 10
    for name in ("frame arrived -> target set", "target set -> written to serial",
                 "written -> OK received"):
        assert all(0 <= v < 100 for v in stages[name]), name


def write_run(folder, delay=0.15, lag=0.10, scale=-85.0, seconds=10, still=False, stray=False):
    """A bag of a rig with a known delay, lag and scale, seen by its own camera."""
    big = cv2.resize(scene(), (1600, 1280), interpolation=cv2.INTER_AREA)
    big = cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)
    w = BagWriter(folder)
    dt, angle, sent = 0.001, 0.0, []
    command = 0.0
    for k in range(int(seconds / dt)):
        t = k * dt
        if k % 33 == 0 and not still:
            command = 0.05 * math.sin(2.4 * t) + 0.04 * math.sin(5.1 * t)
        if k % 33 == 0:
            w.write("/serial/tx", 50 + t, pan=command, tilt=0.0, line="", keepalive=still)
            sent.append((t, command))
        seen = 0.0
        for ts, c in reversed(sent):
            if ts <= t - delay:
                seen = c
                break
        angle += (seen * scale - angle) * (1 - math.exp(-dt / lag))
        if stray and k == 5000:
            angle += 4.0
        if k % 33 == 0:
            jump = 4.0 if stray and t >= 5 else 0.0
            px = int(round(CAMERA.fx * math.tan(math.radians(jump if still else angle))))
            image = big[400:880, 480 + px:1120 + px]
            while w._images_waiting > 30:        # faster than real time: wait for the disk
                time.sleep(0.005)
            w.image(Frame(image, k // 33, 50 + t))
    w.close()
    assert w.video_dropped == 0
    return Bag(folder)


class TestDelay:
    def test_recovers_a_known_delay_lag_and_scale(self, tmp_path):
        bag = write_run(tmp_path)
        starts, ends, turns = tool.camera_motion(bag, CAMERA)
        fit = tool.fit_motion(bag.topic("/serial/tx"), starts, ends, turns, 0)
        assert fit["deg_per_unit"] == pytest.approx(-85, rel=0.06)
        # Delay and lag can trade a little; their sum is what is felt.
        assert fit["delay_s"] + fit["lag_s"] == pytest.approx(0.25, abs=0.03)
        assert fit["delay_s"] == pytest.approx(0.15, abs=0.04)
        assert fit["explained_pct"] > 90
        assert tool.fit_motion(bag.topic("/serial/tx"), starts, ends, turns, 1) is None
        assert tool.stray_motion(bag.topic("/serial/tx"), starts, ends, turns) == []

    def test_movement_without_a_command_is_reported(self, tmp_path):
        bag = write_run(tmp_path, still=True, stray=True)
        stray = tool.stray_motion(bag.topic("/serial/tx"), *tool.camera_motion(bag, CAMERA))
        assert len(stray) == 1
        t, right, up = stray[0]
        assert t == pytest.approx(55, abs=0.1) and right == pytest.approx(4, abs=0.3)
        assert abs(up) < 0.3

    def test_command_at(self):
        tx = [{"t": 1.0, "pan": 0.1}, {"t": 2.0, "pan": 0.2}]
        assert list(command_at(tx, [0.5, 1.0, 1.9, 5], "pan")) == [0.0, 0.1, 0.1, 0.2]

    def test_info_and_delay_print(self, tmp_path, capsys):
        write_run(tmp_path, seconds=3)
        assert tool.main(["info", str(tmp_path)]) == 0
        assert tool.main(["delay", str(tmp_path)]) == 0
        out = capsys.readouterr().out
        assert "/serial/tx" in out and "deg per unit" in out
        assert tool.main(["info", str(tmp_path / "none")]) == 1
