# Pan-Tilt Object Tracker

PDE4446 Sensing and Control coursework, 2026–27.

A Python vision system that detects an object in the camera image and steers a
pan-tilt rig to keep it centred while the object is moved by hand. All code runs
on the computer. The Arduino runs the provided, unmodified
[PanTiltSerial firmware](firmware/PanTiltSerial/), which accepts absolute pan and
tilt positions over serial.

> **Status:** in development. Sections marked _to be completed_ are filled in as
> each part is built and measured.

## Objects tracked

| Object | Description | Detection approach |
|---|---|---|
| A | Orange ping-pong ball (40 mm) | Colour threshold in HSV, then a roundness check ([details](#object-a-orange-ping-pong-ball)) |
| B | Ping-pong-sized football-pattern stress ball | _to be completed_ |
| C | Mobile phone (non-spherical, own choice) | _to be completed_ |

## Hardware

- Pan-tilt rig: two hobby servos on an Arduino Uno running PanTiltSerial
  (115200 baud, commands `"<pan> <tilt>\n"` in -1.0 to +1.0, replies `OK`).
- Camera: Logitech C270 HD webcam, mounted on the rig, connected over USB.
- No other sensors or hardware are used.

## Repository layout

| Path | Contents |
|---|---|
| `pantilt/` | The Python package: camera, detection, filtering, control, serial link, UI |
| `config/` | `default.yaml` (documented defaults) and `tuned.yaml` (values saved by the tuning tools) |
| `tests/` | Unit tests (`pytest`) |
| `firmware/PanTiltSerial/` | The provided firmware and its protocol guide, kept for reference only |
| `AI_PROMPT_LOG.md` | Record of every prompt given to the AI assistant and its full reply |

## Setup

Requires Python 3.10 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest                             # run the test suite
```

## Running

### Detection viewer

Shows detection live, with the overlay, without moving the rig:

```bash
python -m pantilt.tools.detect                     # webcam 0, orange ping-pong ball
python -m pantilt.tools.detect --source clip.mp4   # a recorded video
python -m pantilt.tools.detect --tune              # with HSV sliders
python -m pantilt.tools.detect --object tennis_ball
```

Keys: `q` quit, `m` show/hide the mask, `space` pause (detection keeps running
on the paused frame, so you can tune against a still image), `s` save the tuned
values to `config/tuned.yaml`. On exit it prints the detection rate and the
median and maximum detection time.

**Tuning on new footage or lighting:**

1. Run with `--tune` and pause on a frame with the ball in view.
2. Click on the ball, or drag a box over it. The HSV sliders are set from the
   colours under the mouse: the middle 90% of the sampled hues plus a small
   margin, and saturation and value from just below the sampled minimum up to
   255.
3. Check the mask (`m`): the ball should be one white blob and the hand
   black. Raise *S low* if skin shows.
4. Press `s` to save.

On macOS the first run asks for camera access for your terminal or editor. If
the camera does not open, allow it in System Settings > Privacy & Security >
Camera.

## Design and architecture

### Object A: orange ping-pong ball

`pantilt/detection/colour.py` finds the ball by colour. The ball is a strongly
saturated orange and, as a sphere, looks the same from every side, so neither
its colour nor its outline changes as it moves or spins. Colour thresholding
costs about a millisecond per frame. For each frame:

1. Gaussian blur to suppress sensor noise.
2. Convert to HSV and keep pixels in the tuned hue, saturation and value
   range. Hue separates colour from brightness, so shading on the ball matters
   less than in RGB.
3. Morphological opening removes specks. Closing fills the printed logo and
   highlights so the ball is a single blob.
4. Contours that are too small, too large, or not round enough are rejected.
   Roundness is the circularity 4π·area/perimeter², which is 1.0 for a circle.
5. The remaining blob with the largest area × circularity is the target. Its
   centroid (from image moments) is the point to centre.

**Why saturation matters more than hue.** The ball is moved by hand, and skin
has the same hue as orange. These typical colours, converted to OpenCV HSV
(hue 0–179, saturation and value 0–255), show where the separation comes from:

| Colour | H | S | V |
|---|---|---|---|
| Orange ball, lit side | 13 | 225 | 255 |
| Orange ball, shaded side | 12 | 235 | 166 |
| Orange ball, warm light | 14 | 195 | 255 |
| Skin, light | 12 | 80 | 233 |
| Skin, medium | 10 | 122 | 198 |
| Skin, tan | 13 | 139 | 176 |
| Skin, dark | 14 | 190 | 141 |
| Wooden table | 13 | 153 | 150 |
| Red object | 0 | 217 | 200 |

Hue cannot tell the ball from skin or wood (all 10–14), so the default range
(`H 5–22, S ≥ 160, V ≥ 150`) relies on the other two channels. Saturation
excludes light to tan skin and wood, which fall below S = 160 while the ball
sits well above it. Very dark skin reaches S = 190, close to the ball, but it is
darker, so the value floor of 150 excludes it while keeping the ball's shaded
side (V ≈ 166). The roundness check does **not** catch this case: a dark hand
that passes the thresholds merges with the ball into a blob that is still
round enough (circularity ≈ 0.65), and the detected centre moves about 30 px
towards the palm. In synthetic tests, raising the value floor from 110 to 150
cut that error from 31 px to 0.5 px. Both margins are thin (ball 166, floor
150, skin 141), so the range is a starting point to be tuned on footage from
the lab, checking the mask with the hand in view.

The ball is small: 40 mm is about 31 px across at 1 m from the C270 and about
10 px at 3 m, so `min_area_px` is 60.

Known limit: any round orange blob passes the colour and shape checks. The
tracker will reject such distractors by gating detections against the Kalman
filter's predicted position (planned).

A tennis-ball profile (`--object tennis_ball`) is also provided, because the
coursework brief names a tennis ball as Object A.

### Camera geometry

`pantilt/geometry.py` converts the object's pixel position into its angle off
the camera axis with a pinhole model, f = (width / 2) / tan(HFOV / 2). The
C270's field of view is estimated from Logitech's 55° diagonal figure (about
45.2° × 34.7° at 640×480) until it is measured on the rig.

_To be completed: the flow of information from camera capture through
detection, filtering and control to the serial commands sent to the rig._

## Performance

_To be completed: centring error, frame rate and latency for each object, and
how each was measured._

## Development and testing tools

_To be completed._

## Third-party libraries

| Library | Used for |
|---|---|
| NumPy | Array maths for images and filters |
| OpenCV (`opencv-python`) | Camera capture, image processing, drawing the overlay |
| pySerial | Serial communication with the Arduino |
| PyYAML | Reading the configuration file |
| pytest | Unit tests |

## Use of AI assistance

This project was developed with help from an AI coding assistant (Claude Code).
Every prompt and the assistant's full reply are recorded in
[AI_PROMPT_LOG.md](AI_PROMPT_LOG.md).
