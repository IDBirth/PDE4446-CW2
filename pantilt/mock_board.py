"""A software stand-in for the PanTiltSerial Arduino.

MockBoard opens a pseudo-terminal (a virtual serial port) and answers on it
exactly as the real firmware does, so the tracker's real serial code can be
run and tested without the rig:

* input is ignored while the board "boots", then a banner is printed;
* lines are split on ``\\n`` or ``\\r``; lines over 32 characters are dropped;
* each line is parsed with the firmware's rules (pantilt.protocol);
* every valid command is answered with ``OK`` and no newline.

Every accepted command is recorded with its arrival time, together with the
servo angles the default firmware configuration would produce, so tests and
tools can check what the rig would have done.

Limitations: a pseudo-terminal cannot tell when a client opens it, so the
boot delay starts when the mock starts rather than when the port is opened.
The servo angles assume the firmware's default config.h.

POSIX only (macOS and Linux).
"""

from __future__ import annotations

import os
import select
import threading
import time
import tty
from dataclasses import dataclass

from pantilt.protocol import ACK, MAX_LINE_CHARS, parse_command_line

# Defaults from firmware/PanTiltSerial/config.h, used only for reporting.
PAN_MIN_DEG, PAN_MAX_DEG, PAN_INVERT = 0.0, 170.0, False
TILT_MIN_DEG, TILT_MAX_DEG, TILT_INVERT = 0.0, 110.0, True

BANNER = (
    b"Pan-Tilt Serial Control Ready.\r\n"
    b"Enter 'pan tilt' (e.g., '0.5 -0.25'):\r\n"
    b"Input range: -1.0 to 1.0 for both.\r\n"
)


def firmware_degrees(value: float, min_deg: float, max_deg: float, invert: bool) -> float:
    """Map a command value to servo degrees the way the firmware's Axis does."""
    value = max(-1.0, min(1.0, value))
    if invert:
        value = -value
    return min_deg + (value + 1.0) * 0.5 * (max_deg - min_deg)


@dataclass(frozen=True)
class ReceivedCommand:
    """One command the mock board accepted."""

    time: float      # time.monotonic() when the line was completed
    pan: float       # value as sent (not clamped)
    tilt: float
    pan_deg: float   # servo angle the firmware would set
    tilt_deg: float


class MockBoard:
    """Fake PanTiltSerial board on a pseudo-terminal.

    Use it as a context manager, then open ``board.port`` with pySerial (or
    pass it to RigLink)::

        with MockBoard() as board:
            link = RigLink(port=board.port)

    Args:
        boot_delay_s: input received during this time after start() is
            dropped, as on a resetting Uno. The banner follows it.
        reply_delay_s: extra delay before each OK, to imitate a slow link.
        mute: if True, valid commands are recorded but never answered.
        print_banner: print the start-up banner after booting.
    """

    def __init__(
        self,
        boot_delay_s: float = 0.0,
        reply_delay_s: float = 0.0,
        mute: bool = False,
        print_banner: bool = True,
    ) -> None:
        self.boot_delay_s = boot_delay_s
        self.reply_delay_s = reply_delay_s
        self.mute = mute
        self.print_banner = print_banner

        self.commands: list[ReceivedCommand] = []
        self.rejected_lines = 0
        self.port: str | None = None

        self._master: int | None = None
        self._slave: int | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ setup
    def start(self) -> "MockBoard":
        """Create the virtual port and start answering on it."""
        self._master, self._slave = os.openpty()
        tty.setraw(self._slave)      # no echo, no newline translation
        self.port = os.ttyname(self._slave)
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="MockBoard", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        """Stop answering and remove the virtual port."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        for fd in (self._master, self._slave):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._master = self._slave = None

    def __enter__(self) -> "MockBoard":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # ---------------------------------------------------------------- queries
    def received(self) -> list[ReceivedCommand]:
        """A copy of all commands accepted so far."""
        with self._lock:
            return list(self.commands)

    def last(self) -> ReceivedCommand | None:
        """The most recent accepted command, or None."""
        with self._lock:
            return self.commands[-1] if self.commands else None

    # ------------------------------------------------------------ board loop
    def _run(self) -> None:
        started = time.monotonic()
        booted = False
        line = bytearray()
        overflow = False

        while not self._stop.is_set():
            # Finish "booting": print the banner once the delay has passed.
            if not booted and time.monotonic() - started >= self.boot_delay_s:
                booted = True
                if self.print_banner:
                    self._write(BANNER)

            ready, _, _ = select.select([self._master], [], [], 0.01)
            if not ready:
                continue
            try:
                data = os.read(self._master, 256)
            except OSError:
                break                 # port closed under us
            if not booted:
                continue              # a booting Uno never sees this input

            # Same state machine as the firmware's pollSerial().
            for byte in data:
                if byte in (0x0A, 0x0D):          # '\n' or '\r'
                    if overflow:
                        overflow = False
                        self.rejected_lines += 1
                    elif line:
                        self._handle_line(line.decode("ascii", errors="replace"))
                    line.clear()
                elif len(line) < MAX_LINE_CHARS:
                    line.append(byte)
                else:
                    overflow = True               # drop the rest of this line

    def _handle_line(self, text: str) -> None:
        parsed = parse_command_line(text)
        if parsed is None:
            self.rejected_lines += 1
            return
        pan, tilt = parsed
        cmd = ReceivedCommand(
            time=time.monotonic(),
            pan=pan,
            tilt=tilt,
            pan_deg=firmware_degrees(pan, PAN_MIN_DEG, PAN_MAX_DEG, PAN_INVERT),
            tilt_deg=firmware_degrees(tilt, TILT_MIN_DEG, TILT_MAX_DEG, TILT_INVERT),
        )
        with self._lock:
            self.commands.append(cmd)
        if not self.mute:
            if self.reply_delay_s:
                time.sleep(self.reply_delay_s)
            self._write(ACK)

    def _write(self, data: bytes) -> None:
        try:
            os.write(self._master, data)
        except OSError:
            pass
