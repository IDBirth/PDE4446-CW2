"""Neural-network detector (YOLO), used for Object C (the phone in its folio case).

Why a network: the phone is a dark, plain rectangle. A rule for "a dark
rectangle with the phone's 85:160 sides" was tried first and measured on
the test clips. It found the phone in only 10-25% of the frames where it
was in view, because the shape only holds when the phone faces the camera
squarely and nothing covers it: tilted away it measured 2.4, with a hand
over one end 1.5, and the frame edge cuts it to anything. It also fired on
23-48% of the frames with no phone, on dark rectangles such as a window
panel and monitors (16:9 = 1.78 is within 6% of 1.88). A network trained on
thousands of phones recognises one from any side and in a hand.

The model is a YOLO26n trained on phones only (one class, "Phone"),
exported to ONNX at a 480x480 input. It runs on the CPU through OpenCV's
DNN module, so no extra library is needed. It replaced a COCO-trained
YOLO26s ("cell phone" class, kept as the ``phone_coco`` profile), which
missed the phone in most frames of a live test; on the test clips the
phone model finds it in 88% of in-view frames against 69%. See
models/README.md for where it comes from and the comparison. The profile's
``names`` lists a custom model's classes; empty means COCO's 80.

Pipeline for each frame:

1. Letterbox: scale the frame so its longer side is ``input_size`` and pad
   the rest with grey, so the image is not stretched.
2. Run the network. YOLO26 is end-to-end: it outputs at most 300 boxes as
   (x1, y1, x2, y2, score, class) with no separate overlap removal (NMS).
   Older YOLO models output (cx, cy, w, h, one score per class) for every
   anchor and need NMS; both layouts are handled.
3. Map the boxes back to frame pixels and keep the wanted classes.
   Optional colour check (on for ``phone_coco``, off for the phone model,
   whose mistakes are hands and laptops rather than white objects): a box
   must be at least ``min_dark_frac`` dark pixels
   (HSV value below ``dark_v``). In the lab the network called the white
   stress ball, held up to the camera, a "cell phone" in 58 frames; the
   phone's black case fills its box (median 66% below V 120), the ball
   does not (median 21%). At 0.30 the ball's false detections fell to 8,
   and the phone was found in 68% of frames instead of 69%. The level is
   120, not the 80 that fits the C270 recordings, because cameras differ
   in how black they show black: live on a MacBook camera the case's
   darkest quarter was V 60, against V 16 on the C270.
4. Hysteresis: a new object needs ``acquire_conf``. For ``keep_frames``
   frames after a detection, ``keep_conf`` is enough near the last
   position. In the lab the closed folio case often scores 0.15-0.4; the
   lower bar near a known position keeps it, while anything new elsewhere
   still has to pass the higher one. With the COCO model, on the test
   clips, this found more than
   one fixed threshold of 0.25 (65% against 64%) with fewer false
   detections (6 against 9).

The detector keeps that memory between calls; call :meth:`reset` when
switching to an unrelated video.
"""

from __future__ import annotations

import math
import time

import cv2
import numpy as np

from pantilt.config import YoloProfile
from pantilt.detection.base import Detection, DetectionResult

# The 80 COCO classes, in the models' output order.
COCO_NAMES = (
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat",
    "traffic light", "fire hydrant", "stop sign", "parking meter", "bench", "bird", "cat",
    "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe", "backpack",
    "umbrella", "handbag", "tie", "suitcase", "frisbee", "skis", "snowboard", "sports ball",
    "kite", "baseball bat", "baseball glove", "skateboard", "surfboard", "tennis racket",
    "bottle", "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple",
    "sandwich", "orange", "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair",
    "couch", "potted plant", "bed", "dining table", "toilet", "tv", "laptop", "mouse",
    "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear", "hair drier",
    "toothbrush",
)
PAD_GREY = 114          # the grey Ultralytics pads with during training
NMS_IOU = 0.5           # overlap above which the weaker box is dropped (older models)


def letterbox(frame: np.ndarray, size: int) -> tuple[np.ndarray, float, int, int]:
    """Fit ``frame`` into a ``size`` x ``size`` square without stretching it.

    Returns the square image, the scale applied, and the left and top padding.
    """
    h, w = frame.shape[:2]
    scale = size / max(h, w)
    nw, nh = round(w * scale), round(h * scale)
    left, top = (size - nw) // 2, (size - nh) // 2
    square = np.full((size, size, 3), PAD_GREY, np.uint8)
    square[top:top + nh, left:left + nw] = cv2.resize(frame, (nw, nh),
                                                      interpolation=cv2.INTER_LINEAR)
    return square, scale, left, top


def parse_output(out: np.ndarray, scale: float, left: int, top: int,
                 min_score: float) -> list[tuple[float, float, float, float, float, int]]:
    """Boxes from the network output as (x, y, w, h, score, class) in frame pixels."""
    out = np.asarray(out, dtype=np.float32)
    boxes: list[tuple[float, float, float, float, float, int]] = []
    if out.ndim == 3 and out.shape[-1] == 6:
        # End-to-end (YOLO26): (1, N, 6) = x1, y1, x2, y2, score, class.
        for x1, y1, x2, y2, score, cls in out[0].tolist():
            if score >= min_score:
                boxes.append(((x1 - left) / scale, (y1 - top) / scale,
                              (x2 - x1) / scale, (y2 - y1) / scale, float(score), int(cls)))
        return boxes
    if out.ndim == 3 and out.shape[1] > 4:
        # Raw (YOLOv8 / YOLO11): (1, 4 + classes, anchors) -> needs NMS.
        rows = out[0].T
        cls = rows[:, 4:].argmax(1)
        score = rows[np.arange(len(rows)), 4 + cls]
        keep = score >= min_score
        rows, cls, score = rows[keep], cls[keep], score[keep]
        xywh = [((cx - w / 2 - left) / scale, (cy - h / 2 - top) / scale, w / scale, h / scale)
                for cx, cy, w, h in rows[:, :4].tolist()]
        if not xywh:
            return boxes
        kept = cv2.dnn.NMSBoxesBatched(xywh, score.tolist(), cls.tolist(), min_score, NMS_IOU)
        for i in np.array(kept).flatten():
            boxes.append((*xywh[i], float(score[i]), int(cls[i])))
        return boxes
    raise ValueError(f"unexpected network output shape {out.shape}")


def dark_fraction(value: np.ndarray, box, dark_v: int) -> float:
    """Share of the pixels inside ``box`` (x, y, w, h) darker than ``dark_v``."""
    h, w = value.shape
    x0, y0 = max(0, int(round(box[0]))), max(0, int(round(box[1])))
    x1, y1 = min(w, int(round(box[0] + box[2]))), min(h, int(round(box[1] + box[3])))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return float((value[y0:y1, x0:x1] < dark_v).mean())


class YoloDetector:
    """Find objects of the profile's COCO classes with a YOLO network."""

    # The tracker's size-based gain (near objects get more gain) was tuned
    # for balls, which fill 8-20% of the frame. A phone at arm's length fills
    # about 24% (median of the 9 Dec rig run), so it got the largest gain on
    # every frame; and its box changes with how it is held, not only with
    # distance. So for this detector the gain does not follow the size.
    size_cue = False

    def __init__(self, profile: YoloProfile, net=None) -> None:
        self.profile = profile
        self.names = profile.names or COCO_NAMES
        unknown = [c for c in profile.classes if c not in self.names]
        if unknown:
            kind = "the model's" if profile.names else "COCO"
            raise ValueError(f"not {kind} classes: {', '.join(unknown)}")
        self.class_ids = {self.names.index(c) for c in profile.classes}
        if net is None:
            path = profile.model_path()
            if not path.exists():
                raise FileNotFoundError(f"YOLO model not found: {path} (see models/README.md)")
            net = cv2.dnn.readNetFromONNX(str(path))
        self.net = net
        self.reset()

    def reset(self) -> None:
        self._last: tuple[float, float, float] | None = None   # cx, cy, longer side
        self._since = 0                                        # frames since the last detection

    def boxes(self, frame: np.ndarray) -> list[tuple[float, float, float, float, float, int]]:
        """Every box the network finds at ``keep_conf`` or more, of any class."""
        size = self.profile.input_size
        square, scale, left, top = letterbox(frame, size)
        self.net.setInput(cv2.dnn.blobFromImage(square, 1 / 255.0, swapRB=True))
        return parse_output(self.net.forward(), scale, left, top, self.profile.keep_conf)

    def _near_last(self, box) -> bool:
        x, y, w, h = box[:4]
        cx, cy, side = self._last
        p = self.profile
        return math.hypot(x + w / 2 - cx, y + h / 2 - cy) <= p.keep_dist * side + p.keep_margin_px

    def detect(self, frame: np.ndarray) -> DetectionResult:
        start = time.perf_counter()
        p = self.profile
        frame_h, frame_w = frame.shape[:2]
        wanted = [b for b in self.boxes(frame) if b[5] in self.class_ids]
        if p.min_dark_frac > 0 and wanted:
            value = frame.max(axis=2)                       # HSV value = max(B, G, R)
            wanted = [b for b in wanted if dark_fraction(value, b, p.dark_v) >= p.min_dark_frac]

        chosen = None
        if self._last is not None and self._since < p.keep_frames:
            near = [b for b in wanted if self._near_last(b)]
            if near:
                chosen = max(near, key=lambda b: b[4])
        if chosen is None:
            strong = [b for b in wanted if b[4] >= p.acquire_conf]
            if strong:
                chosen = max(strong, key=lambda b: b[4])

        def to_detection(b) -> Detection:
            x, y, w, h, score, cls = b
            x0, y0 = max(0, int(round(x))), max(0, int(round(y)))
            x1, y1 = min(frame_w, int(round(x + w))), min(frame_h, int(round(y + h)))
            return Detection(cx=x + w / 2, cy=y + h / 2, bbox=(x0, y0, x1 - x0, y1 - y0),
                             area=float(max(0, x1 - x0) * max(0, y1 - y0)),
                             confidence=float(score), label=self.names[cls])

        if chosen is not None:
            x, y, w, h = chosen[:4]
            self._last = (x + w / 2, y + h / 2, max(w, h))
            self._since = 0
        else:
            self._since += 1
        return DetectionResult(
            best=to_detection(chosen) if chosen is not None else None,
            candidates=[to_detection(b) for b in wanted],
            elapsed_ms=(time.perf_counter() - start) * 1000.0,
        )
