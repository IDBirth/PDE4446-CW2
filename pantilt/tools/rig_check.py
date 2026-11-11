"""Check the serial link to the rig and find which way each axis moves.

Runs the test sequence from USAGE.md section 7: centre, pan +/-, tilt +/-,
centre. For each step it reports whether the board replied OK and how long
the reply took, and asks you to note which way the camera moved. The usage
guide deliberately does not say which direction positive values move each
axis, so record what you see; the tracker's configuration needs it.

    python -m pantilt.tools.rig_check            # auto-detect the rig
    python -m pantilt.tools.rig_check --list     # show serial ports
    python -m pantilt.tools.rig_check --port /dev/cu.usbmodem1101

Close the Arduino Serial Monitor first: only one program can use the port.
"""

from __future__ import annotations

import argparse
import statistics
import time

from pantilt.serial_link import RigLink, RigLinkError, list_serial_ports

# (pan, tilt, what to look for)
SEQUENCE = [
    (0.0, 0.0, "centre"),
    (0.5, 0.0, "pan +0.5"),
    (-0.5, 0.0, "pan -0.5"),
    (0.0, 0.0, "centre"),
    (0.0, 0.5, "tilt +0.5"),
    (0.0, -0.5, "tilt -0.5"),
    (0.0, 0.0, "centre"),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", help="serial port (default: auto-detect)")
    parser.add_argument("--list", action="store_true", help="list serial ports and exit")
    parser.add_argument("--hold", type=float, default=1.5, help="seconds to hold each step")
    parser.add_argument("--boot-wait", type=float, default=2.0,
                        help="seconds to wait after opening the port")
    args = parser.parse_args(argv)

    if args.list:
        print("\n".join(list_serial_ports()) or "No serial ports found.")
        return 0

    link = RigLink(port=args.port, boot_wait_s=args.boot_wait)
    try:
        print("Opening the port (the board restarts, so this takes a moment)...")
        link.open()
    except RigLinkError as exc:
        print(exc)
        return 1

    rtts: list[float] = []
    try:
        print(f"Connected on {link.stats.port}. Watch the camera.\n")
        for pan, tilt, label in SEQUENCE:
            before = link.stats
            link.set_target(pan, tilt)
            time.sleep(args.hold)
            after = link.stats
            ok = after.acked > before.acked
            if ok and after.last_rtt_s is not None:
                rtts.append(after.last_rtt_s)
            reply = (f"OK in {after.last_rtt_s * 1000:.1f} ms" if ok and after.last_rtt_s
                     else "no OK")
            sent = f"'{pan:.1f} {tilt:.1f}'"
            print(f"  {label:<10} sent {sent:<11} {reply:<14}  "
                  "which way did it move? ________")
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        link.close()

    s = link.stats
    print(f"\nSent {s.sent}, OK {s.acked}, timeouts {s.timeouts}, late OKs {s.late_acks}, "
          f"serial errors {s.errors}.")
    if rtts:
        print(f"Round trip (write to OK): median {statistics.median(rtts) * 1000:.1f} ms, "
              f"max {max(rtts) * 1000:.1f} ms.")
    if s.acked == 0:
        print("No replies: check the port, that the Serial Monitor is closed, and the cable.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
