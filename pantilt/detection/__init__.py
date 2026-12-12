"""Object detectors.

Every detector takes a BGR frame and returns a DetectionResult, so the rest
of the tracker can switch between objects (and detection methods) freely.
Each object in config/default.yaml names its detector:

* ``colour``: a single-colour round blob (ColourBlobDetector), used for the
  orange ping-pong ball.
* ``pattern``: a white ball with black patches (PatternBallDetector), used
  for the football-pattern stress ball.
* ``yolo``: a YOLO network (YoloDetector), used for the phone: one trained
  on phones, or a COCO-trained one with its "cell phone" class.

Any of them can be wrapped in a CsrtLock (pantilt/detection/csrt.py): the
detector finds the object, then OpenCV's CSRT tracker alone follows it. A
CsrtLock without a detector follows a box drawn with the mouse (Object D).
""" #

from pantilt.config import ColourProfile, PatternProfile, YoloProfile
from pantilt.detection.base import Detection, DetectionResult
from pantilt.detection.colour import ColourBlobDetector
from pantilt.detection.pattern import PatternBallDetector
from pantilt.detection.yolo import YoloDetector

DETECTORS = {
    "colour": (ColourProfile, ColourBlobDetector),
    "pattern": (PatternProfile, PatternBallDetector),
    "yolo": (YoloProfile, YoloDetector),
}


def make_detector(settings: dict):
    """Build the detector an object's settings ask for; returns (profile, detector)."""
    kind = settings.get("detector", "colour")
    if kind not in DETECTORS:
        raise ValueError(f"unknown detector {kind!r}; choose from {', '.join(DETECTORS)}")
    profile_cls, detector_cls = DETECTORS[kind]
    profile = profile_cls.from_dict(settings)
    return profile, detector_cls(profile)


__all__ = ["Detection", "DetectionResult", "ColourBlobDetector", "PatternBallDetector",
           "YoloDetector", "DETECTORS", "make_detector"]
