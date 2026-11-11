"""pantilt: camera-based object tracking for the PanTiltSerial rig.

The package runs entirely on the computer. It reads frames from the rig's
USB camera, detects the selected object, filters its position, computes pan
and tilt commands and sends them to the Arduino over serial using the fixed
PanTiltSerial protocol (see firmware/PanTiltSerial/USAGE.md).
"""

__version__ = "0.1.0"
