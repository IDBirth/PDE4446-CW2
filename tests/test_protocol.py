"""Tests for pantilt.protocol: command formatting and the firmware's parser."""

import math

import pytest

from pantilt.protocol import (
    MAX_LINE_CHARS,
    clamp_command,
    format_command,
    parse_command_line,
)


class TestFormatCommand:
    def test_basic_format(self):
        assert format_command(0.25, -0.5) == b"0.250 -0.500\n"

    def test_centre(self):
        assert format_command(0, 0) == b"0.000 0.000\n"

    def test_values_are_clamped(self):
        assert format_command(2.0, -7.5) == b"1.000 -1.000\n"

    def test_negative_zero_is_written_as_zero(self):
        assert format_command(-0.0001, -0.0) == b"0.000 0.000\n"

    @pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
    def test_non_finite_values_are_rejected(self, bad):
        with pytest.raises(ValueError):
            format_command(bad, 0.0)
        with pytest.raises(ValueError):
            format_command(0.0, bad)

    def test_longest_line_fits_the_firmware_buffer(self):
        line = format_command(-1, -1)
        assert len(line.rstrip(b"\n")) <= MAX_LINE_CHARS

    def test_round_trip_through_firmware_parser(self):
        for pan, tilt in [(0.123, -0.456), (1, -1), (-0.999, 0.001)]:
            line = format_command(pan, tilt).decode().rstrip("\n")
            assert parse_command_line(line) == pytest.approx((pan, tilt), abs=5e-4)


class TestClamp:
    def test_inside_range_unchanged(self):
        assert clamp_command(0.3) == 0.3

    def test_limits(self):
        assert clamp_command(1.5) == 1.0
        assert clamp_command(-1.5) == -1.0


class TestFirmwareParser:
    """The examples come from the firmware README and USAGE.md."""

    @pytest.mark.parametrize("line, expected", [
        ("0.5 -0.25", (0.5, -0.25)),
        ("0.5,-0.25", (0.5, -0.25)),          # comma separator
        ("P0.5 T-0.25", (0.5, -0.25)),        # labels are skipped
        ("1 0", (1.0, 0.0)),
        (".5 -.5", (0.5, -0.5)),
        ("1e-3 0", (0.001, 0.0)),             # strtod reads exponents
        ("  0.1   0.2  extra", (0.1, 0.2)),   # trailing text ignored
        ("+0.3 +0.4", (0.3, 0.4)),
        ("5 -9", (5.0, -9.0)),                # out of range: board clamps later
    ])
    def test_accepted(self, line, expected):
        assert parse_command_line(line) == pytest.approx(expected)

    @pytest.mark.parametrize("line", [
        "",
        "0.5",                 # only one number
        "hello",
        "nan 0",               # NaN is rejected
        "0 inf",               # infinity is rejected
        "1e999 0",             # overflows to infinity
        "- . 0.5",             # lone sign and dot are not numbers
    ])
    def test_rejected(self, line):
        assert parse_command_line(line) is None
