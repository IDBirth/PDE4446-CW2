"""Tests for RigLink and DryRunLink.

Most tests run RigLink against the mock board over a real virtual serial
port. Short boot waits keep the suite fast; timing checks use generous
margins so they do not fail on a busy machine.
"""

import csv
import os
import time

import pytest
import serial

from pantilt.mock_board import MockBoard
from pantilt.serial_link import DryRunLink, RigLink, RigLinkError

posix_only = pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs pseudo-terminals")


def wait_for(predicate, timeout=1.5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def make_link(board, **kwargs):
    defaults = dict(boot_wait_s=0.05, keepalive_s=0.0, home_on_close=False)
    defaults.update(kwargs)
    return RigLink(port=board.port, **defaults)


@posix_only
class TestRigLinkWithMockBoard:
    def test_banner_is_discarded_and_commands_are_acked(self):
        # The banner arrives while the link waits for the board to boot.
        with MockBoard(boot_delay_s=0.02) as board:
            with make_link(board, boot_wait_s=0.2) as link:
                link.set_target(0.25, -0.5)
                assert wait_for(lambda: link.stats.acked == 1)
                s = link.stats
                assert s.state == "ready"
                assert s.timeouts == 0 and s.late_acks == 0
                assert s.last_command == (0.25, -0.5)
                assert s.last_rtt_s is not None and s.last_rtt_s < 0.1
            cmd = board.last()
            assert (cmd.pan, cmd.tilt) == (0.25, -0.5)

    def test_targets_are_clamped(self):
        with MockBoard(print_banner=False) as board:
            with make_link(board) as link:
                link.set_target(3.0, -9.0)
                assert wait_for(lambda: board.last() is not None)
            assert (board.last().pan, board.last().tilt) == (1.0, -1.0)

    def test_nan_target_is_refused(self):
        with MockBoard(print_banner=False) as board:
            with make_link(board) as link:
                with pytest.raises(ValueError):
                    link.set_target(float("nan"), 0.0)

    def test_only_the_newest_target_is_sent(self):
        # A slow board: commands set while one is in flight replace each other.
        with MockBoard(print_banner=False, reply_delay_s=0.05) as board:
            with make_link(board) as link:
                for i in range(100):
                    link.set_target(i / 100, 0.0)
                assert wait_for(lambda: board.last() is not None and board.last().pan == 0.99)
            assert len(board.received()) < 10

    def test_rate_is_capped(self):
        with MockBoard(print_banner=False) as board:
            with make_link(board, max_rate_hz=20) as link:
                end = time.monotonic() + 0.5
                i = 0
                while time.monotonic() < end:       # a new target every ~1 ms
                    link.set_target((i % 200) / 200, 0.0)
                    i += 1
                    time.sleep(0.001)
            assert len(board.received()) <= 0.5 * 20 + 2

    def test_unchanged_target_is_not_resent_without_keepalive(self):
        with MockBoard(print_banner=False) as board:
            with make_link(board, keepalive_s=0.0) as link:
                for _ in range(20):
                    link.set_target(0.1, 0.1)
                    time.sleep(0.01)
                time.sleep(0.1)
            assert len(board.received()) == 1

    def test_keepalive_resends_unchanged_target(self):
        with MockBoard(print_banner=False) as board:
            with make_link(board, keepalive_s=0.1) as link:
                link.set_target(0.3, 0.3)
                time.sleep(0.55)
            sent = board.received()
            assert 4 <= len(sent) <= 7
            assert all((c.pan, c.tilt) == (0.3, 0.3) for c in sent)

    def test_hold_dither_alternates_unchanged_target(self):
        with MockBoard(print_banner=False) as board:
            with make_link(board, keepalive_s=0.05, hold_dither=0.002) as link:
                link.set_target(0.3, 0.3)
                time.sleep(0.3)
            pans = [round(c.pan, 3) for c in board.received()]
            assert pans[0] == 0.3                       # the real target first
            assert {0.298, 0.302} <= set(pans[1:])      # then +/- dither
            assert all(abs(p - 0.3) <= 0.0021 for p in pans)

    def test_missing_ok_is_counted_and_link_carries_on(self):
        with MockBoard(print_banner=False, mute=True) as board:
            with make_link(board, ack_timeout_s=0.05) as link:
                link.set_target(0.1, 0.0)
                link.set_target(0.2, 0.0)
                assert wait_for(lambda: link.stats.timeouts >= 1)
                link.set_target(0.3, 0.0)
                assert wait_for(lambda: board.last() is not None and board.last().pan == 0.3)
            assert link.stats.acked == 0

    def test_late_ok_is_not_credited_to_the_next_command(self):
        # Replies take 80 ms but the link only waits 30 ms.
        with MockBoard(print_banner=False, reply_delay_s=0.08) as board:
            with make_link(board, ack_timeout_s=0.03) as link:
                link.set_target(0.1, 0.0)
                assert wait_for(lambda: link.stats.timeouts == 1)
                time.sleep(0.1)                      # the late OK arrives
                link.set_target(0.2, 0.0)
                assert wait_for(lambda: link.stats.late_acks == 1)
                assert link.stats.acked == 0

    def test_close_sends_home(self):
        with MockBoard(print_banner=False) as board:
            link = make_link(board, home_on_close=True, home=(0.0, 0.0)).open()
            link.set_target(0.7, -0.7)
            assert wait_for(lambda: board.last() is not None)
            link.close()
            assert (board.last().pan, board.last().tilt) == (0.0, 0.0)
            assert link.stats.state == "closed"

    def test_close_sends_home_even_when_already_home(self):
        with MockBoard(print_banner=False) as board:
            link = make_link(board, home_on_close=True).open()
            link.set_target(0.0, 0.0)
            assert wait_for(lambda: len(board.received()) == 1)
            link.close()
            assert len(board.received()) == 2


class FlakySerial:
    """A fake serial port whose first write fails, to test reconnection."""

    opened = 0

    def __init__(self, **kwargs):
        FlakySerial.opened += 1
        self.fail = FlakySerial.opened == 1
        self._reply = b""

    @property
    def in_waiting(self):
        return 0

    def reset_input_buffer(self):
        pass

    def write(self, data):
        if self.fail:
            raise serial.SerialException("device disconnected")
        self._reply = b"OK"

    def read(self, n):
        data, self._reply = self._reply[:n], self._reply[n:]
        return data

    def close(self):
        pass


class TestRigLinkErrors:
    def test_reconnects_and_resends_after_serial_error(self):
        FlakySerial.opened = 0
        link = RigLink(port="fake", boot_wait_s=0.0, keepalive_s=0.0, home_on_close=False,
                       reconnect_backoff_s=(0.01, 0.05), serial_factory=FlakySerial)
        with link:
            link.set_target(0.4, 0.4)
            assert wait_for(lambda: link.stats.acked == 1)
            s = link.stats
        assert s.errors == 1
        assert s.reconnects == 1
        assert s.last_command == (0.4, 0.4)
        assert "disconnected" in s.last_error

    def test_open_fails_clearly_when_port_missing(self):
        link = RigLink(port="/dev/does-not-exist", boot_wait_s=0.0)
        with pytest.raises(RigLinkError):
            link.open()


class TestDryRunLink:
    def test_records_clamped_targets_and_writes_csv(self, tmp_path):
        path = tmp_path / "commands.csv"
        with DryRunLink(csv_path=path) as link:
            link.set_target(0.5, -2.0)
            link.set_target(0.1, 0.2)
            assert link.stats.sent == 2
            assert link.stats.last_command == (0.1, 0.2)
        assert [h[1:] for h in link.history] == [(0.5, -1.0), (0.1, 0.2)]
        rows = list(csv.reader(path.open()))
        assert rows[0] == ["t_s", "pan", "tilt"]
        assert rows[1][1:] == ["0.500", "-1.000"]
