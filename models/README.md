# Models

| File | What it is | Used by |
|---|---|---|
| `phone_yolo26n_480.onnx` | YOLO26n trained on phones only (one class, "Phone"), exported to ONNX with a 480×480 input | Object C, the phone (`phone` in `config/default.yaml`) |
| `yolo26s_320.onnx` | YOLO26s (Ultralytics), trained on COCO, exported to ONNX with a 320×320 input | The first phone detector, kept for comparison (`phone_coco`) |

SHA-256:
- `phone_yolo26n_480.onnx`: `e86496d48fc71df91487164a7d392362139e82304447d03cc31a6a59066d02e2`
- `yolo26s_320.onnx`: `c28d80d474e4507265411370209b39feb896ea4145f1585c9cf3541020865752`

The tracker runs both with OpenCV's DNN module, which the project already
uses, so it needs no extra Python package and no GPU.

## The phone model (`phone_yolo26n_480.onnx`)

**Source:** "Mobile Phone Detection" by kylehue on Ultralytics Platform,
https://platform.ultralytics.com/kylehue/example-project/mobile-phone-detection
(downloaded as `mobile-phone-detection.pt`, SHA-256
`61cb30c6cb47617f6b598a8481d1d13ece3f2d0ccacf79a65661947a3f52c717`).
It is YOLO26n (2.5 million parameters) trained from Ultralytics' YOLO26n
weights for 183 epochs at 640 px, on a dataset of phone images
(`kylehue/datasets/phone`; its size and contents are not published). Its
page reports mAP50 0.946, precision 0.94 and recall 0.91 on that dataset's
own validation images. It has one class, "Phone".

**Why it replaced YOLO26s.** In a live test (MacBook camera, phone held up
in its case) the COCO model found the phone in 1% of frames (another run:
37%), the phone model in 76% of the same frames. On the test dataset, with
the same hysteresis and no dark-box check:

| Model | Input | Phone found | In the lab | Frames of other clips with a phone | Time |
|---|---|---|---|---|---|
| YOLO26s, COCO "cell phone" | 320 | 69% | 73% | 62 of 8,343 | 37 ms |
| Phone model | 320 | 81% | 66% | 1,209 | 20 ms |
| **Phone model** | **480** | **88%** | **87%** | **1,316** | **34 ms** |
| Phone model | 640 | 89% | 86% | 1,203 | 49 ms |

480 finds as much as 640 (the size it was trained at) in 70% of the time;
320 loses the phone in the lab. Its weak point is false detections: a hand
holding something up near a face (the ping-pong and stress balls) and a
laptop screen are often taken for a phone. Raising the scores to 0.80 to
take and 0.60 to keep cuts those to 235 frames, but finds 81% (76% in the
lab).

**Export** (in the environment described below):

```bash
/tmp/yolo-export/bin/python -c "
from ultralytics import YOLO
YOLO('mobile-phone-detection.pt').export(format='onnx', imgsz=480, opset=17, simplify=True)
"
mv mobile-phone-detection.onnx models/phone_yolo26n_480.onnx
```

This checkpoint exports in the raw layout, (1, 5, anchors) = centre box
plus one score, so the detector applies overlap removal (NMS) itself.

## The COCO model (`yolo26s_320.onnx`): how it was made

Exporting needs the `ultralytics` package, which brings PyTorch (about
1 GB). That is not needed to run the tracker, so the export is done once, in
a separate environment:

```bash
python3.11 -m venv /tmp/yolo-export
/tmp/yolo-export/bin/pip install ultralytics onnx onnxslim
/tmp/yolo-export/bin/python -c "
from ultralytics import YOLO
YOLO('yolo26s.pt').export(format='onnx', imgsz=320, opset=17, simplify=True)
"
mv yolo26s.onnx models/yolo26s_320.onnx
```

It was made with ultralytics 8.4.220 and PyTorch 2.15. `yolo26s.pt` is
downloaded from Ultralytics on first use. YOLO26 is end-to-end: its output
is already one box per object, (x1, y1, x2, y2, score, class), with no
separate overlap removal (NMS) step.

## Why YOLO26s was chosen first

The phone is in a black folio case. Closed, it looks like a dark wallet, so
COCO's "cell phone" class was not certain to find it. Eight YOLO variants
and a classical alternative were compared on the test dataset:
- **Phone clips:** the four phone takes (out of lab 01–03, in the lab 01),
  measured on every frame.
- **Other clips:** every clip of the other objects and of no object, used
  for false detections, measured on every third frame (2,785 frames).
- **Speed:** measured on an M1 Pro CPU with OpenCV 4.14, median per frame.

"Found" is the share of frames with the phone in view where a "cell phone"
box was found at confidence 0.25 or more. "False" counts the other clips'
frames with a "cell phone" box. This comparison kept only each frame's six
strongest boxes of any class, so a weak phone box behind a "person" box was
dropped; the false counts are lower than a full count, the same way for
every model. The chosen model was then measured in full with
`pantilt.tools.evaluate` (see the main README's Performance section).

| Model | Input | Out 01 | Out 02 | Out 03 | Lab 01 | Found | False | Time |
|---|---|---|---|---|---|---|---|---|
| Dark rectangle, sides 85:160 ±10% | – | 9% | 3% | 15% | – | 25% | 48% of 8,343 | 4 ms |
| Same, perspective-corrected | – | 10% | 3% | 21% | – | 19% | 23% of 8,343 | 5 ms |
| YOLO11n | 320 | 77% | 64% | 6% | 31% | 54% | 20 | 19 ms |
| YOLO26n | 320 | 78% | 72% | 3% | 38% | 58% | 11 | 19 ms |
| YOLO26n | 640 | 84% | 77% | 2% | 30% | 60% | 9 | 50 ms |
| YOLO11s | 320 | 93% | 74% | 28% | 55% | 72% | 41 | 34 ms |
| **YOLO26s** | **320** | 73% | 77% | 10% | **59%** | 64% | **9** | 37 ms |
| YOLO26s | 640 | 78% | 59% | 8% | 66% | 65% | 23 | 90 ms |

What the comparison showed:
- **The dark-rectangle rule fails.** The 85:160 shape only holds when the
  phone faces the camera squarely and nothing covers it. Tilted away, the
  phone measured 2.4. With a hand over one end it measured 1.5, and the
  frame edge cuts it to anything. In the lab it fired on the dark window
  panel and on monitors (16:9 = 1.78, within 6% of 1.88). Its lab numbers
  are left out because most of its detections there were not the phone.
- **The small ("s") models matter most in the lab.** There the closed case
  is a dark slab in front of dark shelves and monitors, and the nano
  models found it about half as often.
- **A 640 input is not better than 320** and takes 2.5 times as long.
- **YOLO26s was chosen over YOLO11s.** YOLO11s finds more, but most of its
  false detections were the stress ball (Object B) called a "cell phone".
  In phone mode, holding up the stress ball could then take the lock.
- **Out of the lab, the misses are short.** Holding the last position for
  5 frames (what the tracker does when a detection is missed) covers 93% of
  the frames with the phone in view.
- **"Out 03" is hard for every model.** It is a dim room at 15 fps, looking
  down at a desk; even sharp frames are missed.

The detector adds two steps on top (see `pantilt/detection/yolo.py`):
- **Hysteresis:** 0.40 to take a new phone, 0.15 to keep one near its last
  position. Measured in full, this found the phone in 69% of in-view
  frames, against 64% for a fixed 0.25.
- **A dark-box check:** the full measurement showed the network calling the
  white stress ball a phone in 58 frames of the in-lab take, with or
  without hysteresis. At least 30% of a box must now be dark (V below 120),
  as the black case is; that removed 50 of them for 1 point of finding.

OpenCV 5.1 runs the same file about 1.7 times faster (21 ms for YOLO26s at
320), if the project moves to it.

## Licence

YOLO26 and its COCO weights are published by Ultralytics under the
AGPL-3.0 licence, and the phone model, trained from them on Ultralytics
Platform, under the same licence. Both are used here unmodified (only
exported to ONNX), for coursework.
