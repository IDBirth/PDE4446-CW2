"""PanTiltSerial wire protocol: constants, command formatting and parsing.

The Arduino firmware (firmware/PanTiltSerial) is fixed, so everything here
mirrors what it accepts:

* 115200 baud, 8N1, no flow control.
* One command per line: ``"<pan> <tilt>\\n"``, both values absolute aim
  points in -1.0 .. +1.0 (values outside are clamped by the board).
* Lines longer than 32 characters are discarded.
* Every valid command is answered with exactly ``b"OK"`` (no newline).
  Invalid, empty or overlong lines get no reply at all.
* Opening the port resets the board; it ignores input while it boots and
  then prints a banner that is not part of the protocol.

``parse_command_line`` re-implements the firmware's parser so the mock board
(pantilt.mock_board) accepts and rejects exactly the same lines as the real
one.
"""
#Bridge between Python and Arduino
from __future__ import annotations

import math
import re

BAUD_RATE = 115200
ACK = b"OK"
MAX_LINE_CHARS = 32          # LINE_BUFFER_SIZE in firmware config.h
BOOT_WAIT_S = 2.0            # USAGE.md: wait 2 s after opening the port
COMMAND_MIN = -1.0
COMMAND_MAX = 1.0
DECIMALS = 3                 # ~1 us of servo pulse per 0.001: finer is pointless

# A number as avr-libc strtod() reads it, plus the inf/nan words it also
# accepts (which the firmware then rejects).
_NUMBER = re.compile(
    r"[+-]?(?:(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|inf(?:inity)?|nan)",
    re.IGNORECASE,
)
_NUMBER_START = set("0123456789+-.")


def clamp_command(value: float) -> float:
    """Clamp one axis value to the valid command range.

    Raises ValueError for NaN or infinity, which must never reach the rig.
    """
    if not math.isfinite(value):
        raise ValueError(f"command value must be finite, got {value!r}")
    return max(COMMAND_MIN, min(COMMAND_MAX, float(value)))


def format_command(pan: float, tilt: float) -> bytes:
    """Encode an absolute aim point as one protocol line.

    Both values are clamped to -1.0 .. +1.0 and written with three decimals,
    for example ``format_command(0.25, -2)`` gives ``b"0.250 -1.000\\n"``.
    """
    pan = clamp_command(pan)
    tilt = clamp_command(tilt)
    # Avoid "-0.000", which is valid but looks like a sign error in logs.
    pan_s = f"{pan:.{DECIMALS}f}".replace("-0.000", "0.000")
    tilt_s = f"{tilt:.{DECIMALS}f}".replace("-0.000", "0.000")
    line = f"{pan_s} {tilt_s}\n".encode("ascii")
    assert len(line) - 1 <= MAX_LINE_CHARS  # "-1.000 -1.000" is 13 chars
    return line


def _next_number(line: str, pos: int) -> tuple[float | None, int, bool]:
    """Firmware nextNumber(): find the next number at or after ``pos``.

    Non-numeric characters are skipped, so separators can be spaces, commas
    or labels ("P0.5 T-0.2"). Returns (value, new_pos, ok); ok is False when
    no number is left or the number is NaN/infinite.
    """
    i = pos
    while i < len(line):
        if line[i] in _NUMBER_START:
            match = _NUMBER.match(line, i)
            if match:
                value = float(match.group(0))
                if not math.isfinite(value):
                    return None, match.end(), False
                return value, match.end(), True
        i += 1
    return None, i, False


def parse_command_line(line: str) -> tuple[float, float] | None:
    """Parse one received line exactly as the firmware's handleLine() does.

    Returns the (pan, tilt) values as sent (not yet clamped), or None if the
    firmware would ignore the line. Line length limits are applied by the
    caller, as in the firmware's pollSerial().
    """
    pan, pos, ok = _next_number(line, 0)
    if not ok:
        return None
    tilt, _, ok = _next_number(line, pos)
    if not ok:
        return None
    return pan, tilt
