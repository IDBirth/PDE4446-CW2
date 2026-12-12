"""Serial link to the pan-tilt rig.

RigLink owns the serial port and talks to the PanTiltSerial firmware from a
background thread, so the vision loop never blocks on serial I/O. The vision
loop only calls ``set_target(pan, tilt)``; the link decides when to send.

How commands are sent (USAGE.md sections 1, 4 and 5):

* The port is opened once. The board resets when it is opened, so the link
  waits ``boot_wait_s`` and discards the start-up banner before sending.
* Only the newest target is sent. Targets set while a command is in flight
  replace each other, so stale positions are never queued.
* After each command the link waits for the 2-byte ``OK`` (up to
  ``ack_timeout_s``) before sending the next one. This paces the stream to
  what the board can take. A missing OK is counted and the link carries on.
* Sends are capped at ``max_rate_hz``. An unchanged target is not resent
  until ``keepalive_s`` has passed; the resend keeps the servos holding.
* All values are clamped to -1.0 .. +1.0; NaN or infinity raise ValueError.
* On a serial error the port is closed and reopened with back-off, and the
  latest target is sent again once the board has rebooted.

DryRunLink has the same interface but sends nothing. It records what would
have been sent, for running the tracker on a webcam or video without the rig.
"""
#Serial link to the pan-tilt rig
from __future__ import annotations

import csv
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

import serial
from serial.tools import list_ports

from pantilt.protocol import ACK, BAUD_RATE, BOOT_WAIT_S, clamp_command, format_command

# USB vendor IDs of Arduino boards and common USB-serial chips on clones.
_ARDUINO_VIDS = {0x2341, 0x2A03, 0x1A86, 0x0403, 0x10C4}
_PORT_NAME_HINTS = ("usbmodem", "usbserial", "ttyACM", "ttyUSB", "wchusbserial")

_POLL_S = 0.01  # serial read granularity while waiting for an OK


class RigLinkError(RuntimeError):
    """The rig could not be found or opened."""


def list_serial_ports() -> list[str]:
    """Describe every serial port on this computer, one string per port."""
    return [f"{p.device}  ({p.description})" for p in list_ports.comports()]


def find_rig_port() -> str | None:
    """Guess which serial port the rig's Arduino is on.

    Prefers ports whose USB vendor ID belongs to Arduino or a common
    USB-serial chip, then ports with a typical Arduino device name.
    Returns None if nothing looks like an Arduino.
    """
    ports = list(list_ports.comports())
    for p in ports:
        if p.vid in _ARDUINO_VIDS:
            return p.device
    for p in ports:
        if any(hint in p.device for hint in _PORT_NAME_HINTS):
            return p.device
    return None


@dataclass
class LinkStats:
    """Counters describing the link, for the overlay, UI and logs."""

    state: str = "closed"        # closed | booting | ready | reconnecting
    port: str | None = None
    sent: int = 0                # commands written
    acked: int = 0               # commands answered with OK in time
    timeouts: int = 0            # commands with no OK within ack_timeout_s
    late_acks: int = 0           # OKs that arrived after their timeout
    errors: int = 0              # serial errors (port lost, write failed, ...)
    reconnects: int = 0          # successful reopenings after an error
    last_command: tuple[float, float] | None = None
    last_rtt_s: float | None = None    # write -> OK round trip of the last ack
    last_error: str | None = None


class RigLink:
    """Background serial link to the PanTiltSerial rig.

    Typical use::

        with RigLink() as rig:          # auto-detects the port
            rig.set_target(0.2, -0.1)   # call once per camera frame

    Args:
        port: serial device, e.g. "/dev/cu.usbmodem1101" or "COM3".
            None means auto-detect with find_rig_port().
        boot_wait_s: wait after opening before the first command.
        ack_timeout_s: how long to wait for each OK.
        max_rate_hz: upper limit on commands per second.
        keepalive_s: resend an unchanged target after this long so the
            servos keep holding torque. 0 disables keepalive.
        hold_dither: when resending an unchanged target, alternate it by
            +/- this amount. The firmware only refreshes its 1 s hold timer
            when the servo pulse changes, so a tiny dither (0.002 = 1-2 us of
            pulse) keeps the servos attached. 0 disables it.
        home: position sent when the link is closed.
        home_on_close: send ``home`` before closing the port.
        serial_factory: callable that opens the port (replaced in tests).
        tap: called as tap(topic, t, **data) for every command written, every
            byte received and every change of state (see pantilt/bag.py). It
            runs on the link's thread, so it must return quickly.
    """

    def __init__(
        self,
        port: str | None = None,
        *,
        baud: int = BAUD_RATE,
        boot_wait_s: float = BOOT_WAIT_S,
        ack_timeout_s: float = 0.1,
        max_rate_hz: float = 50.0,
        keepalive_s: float = 0.25,
        hold_dither: float = 0.0,
        home: tuple[float, float] = (0.0, 0.0),
        home_on_close: bool = True,
        reconnect_backoff_s: tuple[float, float] = (0.5, 2.0),
        serial_factory=serial.Serial,
        tap=None,
    ) -> None:
        if max_rate_hz <= 0:
            raise ValueError("max_rate_hz must be positive")
        self.port = port
        self.baud = baud
        self.boot_wait_s = boot_wait_s
        self.ack_timeout_s = ack_timeout_s
        self.min_interval_s = 1.0 / max_rate_hz
        self.keepalive_s = keepalive_s
        self.hold_dither = abs(hold_dither)
        self.home = (clamp_command(home[0]), clamp_command(home[1]))
        self.home_on_close = home_on_close
        self.backoff_s = reconnect_backoff_s
        self._factory = serial_factory
        self._tap = tap

        self._ser = None
        self._rx = b""                       # bytes read but not yet matched
        self._target: tuple[float, float] | None = None
        self._target_line: bytes | None = None   # formatted target last sent
        self._last_send_t = float("-inf")
        self._dither_sign = 1.0
        self._has_connected = False

        self._stats = LinkStats()
        self._stats_lock = threading.Lock()
        self._cv = threading.Condition()      # guards _target, wakes the worker
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ public API
    def open(self) -> "RigLink":
        """Open the port, wait for the board to boot and start the worker.

        Raises RigLinkError if no port is found or it cannot be opened.
        """
        port = self.port or find_rig_port()
        if port is None:
            ports = "\n  ".join(list_serial_ports()) or "(none)"
            raise RigLinkError(f"No rig found. Serial ports on this computer:\n  {ports}")
        self.port = port
        self._stop.clear()
        if not self._connect(raise_on_error=True):
            raise RigLinkError(f"Could not open {port}")
        self._thread = threading.Thread(target=self._run, name="RigLink", daemon=True)
        self._thread.start()
        return self

    def set_target(self, pan: float, tilt: float) -> None:
        """Set the absolute aim point. Values are clamped to -1.0 .. +1.0.

        Non-blocking: the worker thread sends it when the link is free.
        """
        target = (clamp_command(pan), clamp_command(tilt))
        with self._cv:
            self._target = target
            self._cv.notify()

    @property
    def stats(self) -> LinkStats:
        """A snapshot of the link counters."""
        with self._stats_lock:
            return replace(self._stats)

    def close(self, home_timeout_s: float = 1.0) -> None:
        """Optionally send the home position, then stop and close the port."""
        if self._thread and self._thread.is_alive() and self.home_on_close:
            sent_before = self.stats.sent
            with self._cv:
                self._target = self.home
                self._target_line = None      # force a send even if unchanged
                self._cv.notify()
            deadline = time.monotonic() + home_timeout_s
            while time.monotonic() < deadline:
                s = self.stats
                if s.sent > sent_before and s.last_command == self.home:
                    break
                time.sleep(_POLL_S)
        self._stop.set()
        with self._cv:
            self._cv.notify_all()
        if self._thread:
            self._thread.join(timeout=2.0)
        self._close_port()
        self._set(state="closed")

    def __enter__(self) -> "RigLink":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()

    # -------------------------------------------------------------- worker
    def _run(self) -> None:
        backoff = self.backoff_s[0]
        while not self._stop.is_set():
            if self._ser is None:
                if self._stop.wait(backoff):
                    break
                if self._connect(raise_on_error=False):
                    backoff = self.backoff_s[0]
                else:
                    backoff = min(backoff * 2, self.backoff_s[1])
                continue
            command = self._next_command()
            if command is None:
                continue
            try:
                self._send(*command)
            except (serial.SerialException, OSError) as exc:
                self._fail(exc)

    def _next_command(self) -> tuple[float, float, bytes] | None:
        """Block until a command should be sent; return (pan, tilt, target line).

        Returns None when stopping. A command is due when the target has
        changed, or when keepalive_s has passed since the last send, and in
        both cases no sooner than min_interval_s after the last send.
        """
        with self._cv:
            while not self._stop.is_set():
                now = time.monotonic()
                wait = 0.1
                if self._target is not None:
                    line = format_command(*self._target)
                    changed = line != self._target_line
                    since = now - self._last_send_t
                    keepalive_due = self.keepalive_s > 0 and since >= self.keepalive_s
                    if changed or keepalive_due:
                        if since >= self.min_interval_s:
                            pan, tilt = self._target
                            if not changed and self.hold_dither:
                                # Nudge an unchanged target so the firmware
                                # sees a new pulse and keeps the servo on.
                                self._dither_sign = -self._dither_sign
                                tilt = clamp_command(tilt + self._dither_sign * self.hold_dither)
                                pan = clamp_command(pan + self._dither_sign * self.hold_dither)
                            return pan, tilt, line
                        wait = self.min_interval_s - since
                    elif self.keepalive_s > 0:
                        wait = self.keepalive_s - since
                self._cv.wait(timeout=max(0.001, min(wait, 0.1)))
        return None

    def _send(self, pan: float, tilt: float, target_line: bytes) -> None:
        """Write one command and wait for its OK."""
        ser = self._ser
        # OKs already waiting belong to earlier commands that timed out.
        waiting = ser.in_waiting
        if waiting:
            stale = self._rx + ser.read(waiting)
            self._emit("/serial/rx", data=stale.decode("latin-1"), ack=False, late=True)
            late = stale.count(ACK)
            self._rx = stale[-1:] if stale.endswith(ACK[:1]) else b""
            if late:
                self._bump(late_acks=late)

        t0 = time.monotonic()
        ser.write(format_command(pan, tilt))
        self._emit("/serial/tx", t0, pan=round(pan, 4), tilt=round(tilt, 4),
                   line=format_command(pan, tilt).decode("ascii").strip(),
                   keepalive=target_line == self._target_line)
        self._last_send_t = t0
        self._target_line = target_line
        self._bump(sent=1)
        self._set(last_command=(pan, tilt))

        buf = self._rx
        deadline = t0 + self.ack_timeout_s
        while ACK not in buf and time.monotonic() < deadline:
            buf += ser.read(max(1, len(ACK) - len(buf)))
        if ACK in buf:
            self._rx = buf[buf.index(ACK) + len(ACK):]
            now = time.monotonic()
            self._emit("/serial/rx", now, data=buf.decode("latin-1"), ack=True,
                       rtt_ms=round((now - t0) * 1000, 2))
            self._bump(acked=1)
            self._set(last_rtt_s=now - t0)
        else:
            self._emit("/serial/rx", data=buf.decode("latin-1"), ack=False, timeout=True)
            self._rx = buf[-1:] if buf.endswith(ACK[:1]) else b""
            self._bump(timeouts=1)

    # ------------------------------------------------------- port handling
    def _connect(self, raise_on_error: bool) -> bool:
        """Open the port and wait for the board to boot. Returns success."""
        port = self.port or find_rig_port()
        self._set(state="booting" if port else "reconnecting", port=port)
        if port is None:
            self._set(last_error="no rig port found")
            return False
        try:
            ser = self._factory(port=port, baudrate=self.baud, timeout=_POLL_S, write_timeout=0.5)
        except (serial.SerialException, OSError, ValueError) as exc:
            self._set(state="reconnecting", last_error=str(exc))
            if raise_on_error:
                raise RigLinkError(f"Could not open {port}: {exc}") from exc
            return False
        # Opening the port resets the Uno: wait for it, then drop the banner.
        if self._stop.wait(self.boot_wait_s):
            ser.close()
            return False
        try:
            ser.reset_input_buffer()
        except (serial.SerialException, OSError) as exc:
            ser.close()
            self._set(state="reconnecting", last_error=str(exc))
            return False
        self._ser = ser
        self._rx = b""
        self._target_line = None          # board rebooted to home: resend target
        if self._has_connected:
            self._bump(reconnects=1)
        self._has_connected = True
        self._set(state="ready")
        return True

    def _fail(self, exc: Exception) -> None:
        """Handle a serial error: close the port so the worker reconnects."""
        self._bump(errors=1)
        self._set(state="reconnecting", last_error=str(exc))
        self._close_port()

    def _close_port(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            except (serial.SerialException, OSError):
                pass
            self._ser = None

    # ------------------------------------------------------------- helpers
    def _emit(self, topic: str, t: float | None = None, **data) -> None:
        """Report to the tap. A failing tap must never stop the link."""
        if self._tap is None:
            return
        try:
            self._tap(topic, time.monotonic() if t is None else t, **data)
        except Exception:  # noqa: BLE001
            self._tap = None

    def _set(self, **fields) -> None:
        if "state" in fields:
            self._emit("/serial/state", state=fields["state"],
                       error=fields.get("last_error"))
        with self._stats_lock:
            for name, value in fields.items():
                setattr(self._stats, name, value)

    def _bump(self, **counts) -> None:
        with self._stats_lock:
            for name, n in counts.items():
                setattr(self._stats, name, getattr(self._stats, name) + n)


class DryRunLink:
    """Stand-in for RigLink that sends nothing and records every target.

    Use it to run the tracker on a webcam or recorded video without the rig.
    Each set_target() call is stored as (time, pan, tilt) after clamping, and
    optionally written to a CSV file, so the commands the tracker would have
    sent can be inspected or plotted afterwards.
    """

    def __init__(self, csv_path: str | Path | None = None) -> None:
        self.history: list[tuple[float, float, float]] = []
        self._stats = LinkStats(state="dry-run", port=None)
        self._csv_path = Path(csv_path) if csv_path else None
        self._csv_file = None
        self._writer = None

    def open(self) -> "DryRunLink":
        if self._csv_path:
            self._csv_path.parent.mkdir(parents=True, exist_ok=True)
            self._csv_file = open(self._csv_path, "w", newline="")
            self._writer = csv.writer(self._csv_file)
            self._writer.writerow(["t_s", "pan", "tilt"])
        return self

    def set_target(self, pan: float, tilt: float) -> None:
        pan, tilt = clamp_command(pan), clamp_command(tilt)
        t = time.monotonic()
        self.history.append((t, pan, tilt))
        self._stats.sent += 1
        self._stats.acked += 1
        self._stats.last_command = (pan, tilt)
        if self._writer:
            self._writer.writerow([f"{t:.4f}", f"{pan:.3f}", f"{tilt:.3f}"])

    @property
    def stats(self) -> LinkStats:
        return replace(self._stats)

    def close(self) -> None:
        if self._csv_file:
            self._csv_file.close()
            self._csv_file = None

    def __enter__(self) -> "DryRunLink":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()
