"""Tests that the mock board behaves like the PanTiltSerial firmware.

These talk to the mock over its virtual serial port with plain pySerial, so
they check the same bytes a real client would see.
"""

import time

import pytest
import serial

from pantilt.mock_board import MockBoard, firmware_degrees

pytestmark = pytest.mark.skipif(not hasattr(__import__("os"), "openpty"),
                                reason="needs POSIX pseudo-terminals")


def wait_for(predicate, timeout=1.0):
    """Poll until predicate() is true or the timeout passes."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


@pytest.fixture
def board():
    with MockBoard(boot_delay_s=0.0, print_banner=False) as b:
        yield b


@pytest.fixture
def client(board):
    ser = serial.Serial(board.port, 115200, timeout=0.2)
    yield ser
    ser.close()


def test_valid_command_gets_ok_without_newline(board, client):
    client.write(b"0.5 -0.25\n")
    assert client.read(2) == b"OK"
    time.sleep(0.05)
    assert client.in_waiting == 0            # nothing after OK
    assert board.last().pan == 0.5 and board.last().tilt == -0.25


@pytest.mark.parametrize("ending", [b"\n", b"\r", b"\r\n"])
def test_line_endings(board, client, ending):
    client.write(b"0.1 0.2" + ending)
    assert client.read(2) == b"OK"


@pytest.mark.parametrize("line", [b"hello\n", b"0.5\n", b"\n", b"nan 0\n"])
def test_invalid_lines_get_no_reply(board, client, line):
    client.write(line)
    assert client.read(2) == b""
    assert board.received() == []


def test_overlong_line_is_dropped(board, client):
    client.write(b"0.1 0.2" + b" " * 40 + b"\n")      # 47 characters
    assert client.read(2) == b""
    assert board.rejected_lines == 1
    client.write(b"0.1 0.2\n")                          # the next line still works
    assert client.read(2) == b"OK"


def test_32_character_line_is_accepted(board, client):
    line = b"0.1 0.2".ljust(32, b" ")
    client.write(line + b"\n")
    assert client.read(2) == b"OK"


def test_input_during_boot_is_ignored():
    with MockBoard(boot_delay_s=0.3) as board:
        ser = serial.Serial(board.port, 115200, timeout=0.1)
        ser.write(b"0.5 0.5\n")
        assert ser.read(2) == b""                       # still booting
        time.sleep(0.35)
        assert ser.read(200).startswith(b"Pan-Tilt Serial Control Ready.")
        ser.write(b"0.5 0.5\n")
        assert ser.read(2) == b"OK"
        ser.close()
        assert len(board.received()) == 1


def test_mute_board_records_but_never_replies():
    with MockBoard(mute=True, print_banner=False) as board:
        ser = serial.Serial(board.port, 115200, timeout=0.1)
        ser.write(b"0.2 0.2\n")
        assert ser.read(2) == b""
        assert wait_for(lambda: len(board.received()) == 1)
        ser.close()


def test_firmware_angle_mapping():
    # Pan 0..170 deg, not inverted. Tilt 0..110 deg, inverted (README table).
    assert firmware_degrees(1.0, 0, 170, False) == 170
    assert firmware_degrees(0.0, 0, 170, False) == 85
    assert firmware_degrees(-1.0, 0, 170, False) == 0
    assert firmware_degrees(1.0, 0, 110, True) == 0
    assert firmware_degrees(0.0, 0, 110, True) == 55
    assert firmware_degrees(-1.0, 0, 110, True) == 110
    assert firmware_degrees(5.0, 0, 170, False) == 170     # clamped
