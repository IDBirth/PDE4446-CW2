"""Object detectors.

Every detector takes a BGR frame and returns a DetectionResult, so the rest
of the tracker can switch between objects (and detection methods) freely.
"""

from pantilt.detection.base import Detection, DetectionResult
from pantilt.detection.colour import ColourBlobDetector

__all__ = ["Detection", "DetectionResult", "ColourBlobDetector"]
