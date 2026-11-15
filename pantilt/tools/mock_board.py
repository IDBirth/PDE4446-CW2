"""Run a fake PanTiltSerial board on a virtual serial port.

Prints the port name, then shows each command it receives and the servo
angles the real firmware would set. Point any tool at that port instead of
the rig, for example::

    python -m pantilt.tools.mock_board
    python -m pantilt.tools.rig_check --port /dev/ttys004

Stop with Ctrl-C. POSIX only (macOS and Linux).
"""

from __future__ import annotations

import argparse
import signal
import time

from pantilt.mock_board import MockBoard


def _stop_on_sigterm(signum, frame) -> None:
    """Treat SIGTERM like Ctrl-C so the summary is still printed."""
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--boot-delay", type=float, default=1.5,
                        help="seconds of ignored input after start, like a resetting Uno")
    parser.add_argument("--reply-delay", type=float, default=0.0,
                        help="extra seconds before each OK")
    parser.add_argument("--mute", action="store_true", help="never reply OK")
    args = parser.parse_args(argv)

    # Stop cleanly on SIGTERM too (e.g. when another script ends the mock).
    signal.signal(signal.SIGTERM, _stop_on_sigterm)

    board = MockBoard(boot_delay_s=args.boot_delay, reply_delay_s=args.reply_delay,
                      mute=args.mute)
    with board:
        print(f"Mock board listening on: {board.port}")
        print("Press Ctrl-C to stop.\n")
        shown = 0
        start = time.monotonic()
        try:
            while True:
                received = board.received()
                for cmd in received[shown:]:
                    print(f"{cmd.time - start:8.3f} s  pan {cmd.pan:+.3f}  tilt {cmd.tilt:+.3f}"
                          f"  ->  servos {cmd.pan_deg:6.1f} deg, {cmd.tilt_deg:6.1f} deg")
                shown = len(received)
                time.sleep(0.05)
        except KeyboardInterrupt:
            pass
        print(f"\n{len(board.received())} commands accepted, "
              f"{board.rejected_lines} lines rejected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
