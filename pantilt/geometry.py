"""Camera geometry: from pixel position to angle off the optical axis.

The tracker steers the camera, so what matters is not where the object is in
pixels but how many degrees it is from the centre of the view. A pinhole
camera model converts one to the other using the field of view:

    focal length (px)  f = (width / 2) / tan(hfov / 2)
    horizontal angle      = atan((x - cx) / f)

Sign convention used throughout the project: positive x error and positive
yaw mean the object is RIGHT of centre; positive y error and positive pitch
mean the object is ABOVE centre (image rows grow downwards, so y is flipped).
"""
#
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class CameraModel:
    """Pinhole model of the camera at a given resolution."""

    width: int
    height: int
    hfov_deg: float
    vfov_deg: float

    @property
    def centre(self) -> tuple[float, float]:
        """Pixel coordinates of the image centre."""
        return self.width / 2.0, self.height / 2.0

    @property
    def fx(self) -> float:
        """Horizontal focal length in pixels."""
        return (self.width / 2.0) / math.tan(math.radians(self.hfov_deg) / 2.0)

    @property
    def fy(self) -> float:
        """Vertical focal length in pixels."""
        return (self.height / 2.0) / math.tan(math.radians(self.vfov_deg) / 2.0)

    def pixel_error(self, x: float, y: float) -> tuple[float, float]:
        """Offset of (x, y) from the image centre in pixels (right, up)."""
        cx, cy = self.centre
        return x - cx, cy - y

    def normalised_error(self, x: float, y: float) -> tuple[float, float]:
        """Offset from the centre scaled so the frame edges are -1 and +1."""
        ex, ey = self.pixel_error(x, y)
        return ex / (self.width / 2.0), ey / (self.height / 2.0)

    def angle_error(self, x: float, y: float) -> tuple[float, float]:
        """Angle of (x, y) off the optical axis in degrees: (yaw right, pitch up)."""
        ex, ey = self.pixel_error(x, y)
        return math.degrees(math.atan2(ex, self.fx)), math.degrees(math.atan2(ey, self.fy))
