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
| B | Ping-pong-sized football-pattern stress ball | Black patches ringed by white, grouped, on a round outline ([details](#object-b-football-pattern-stress-ball)) |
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
python -m pantilt.tools.detect                     # the C270 (found by name), orange ball
python -m pantilt.tools.detect --source clip.mp4   # a recorded video
python -m pantilt.tools.detect --tune              # with HSV sliders
python -m pantilt.tools.detect --object tennis_ball
python -m pantilt.tools.detect --object stress_ball   # Object B; press v for its debug view
```

Keys: `q` quit, `m` show/hide the mask, `v` show the detector's debug view full
size, `space` pause (detection keeps running on the paused frame, so you can
tune against a still image), `s` save the tuned values to `config/tuned.yaml`. On exit it prints the detection rate and the
median and maximum detection time.

**Tuning on new footage or lighting:**

1. Run with `--tune` and pause on a frame with the ball in view.
2. Click on the ball, or drag a box over it. The HSV sliders are set from the
   colours under the mouse: the middle 90% of the sampled hues plus a small
   margin, and saturation and value from just below the sampled minimum up to
   255.
3. Check the mask (`m`): the ball should be one white blob and the hand
   black. If bright, yellowish skin shows, raise *S low*; if shaded skin
   between the fingers shows, raise *V low*.
4. Press `s` to save.

On macOS the first run asks for camera access for your terminal or editor. If
the camera does not open, allow it in System Settings > Privacy & Security >
Camera.

## Design and architecture

### Object A: orange ping-pong ball

`pantilt/detection/colour.py` finds the ball by colour. As a sphere, the ball
looks the same from every side, so neither its colour nor its outline changes
as it moves or spins, and colour thresholding costs about a millisecond per
frame. For each frame:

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

**How the colour range was chosen.** The ball is held in a hand, and skin is
close to it in colour, so the range was measured on recorded footage rather
than guessed. In 45 frames of the recorded ping-pong ball clip (one every
0.2 s, scaled to 640 px wide), pixels within 0.75 radii of the ball's centre
were taken as ball, and warm-coloured pixels more than 1.3 radii away as skin.
The 5th, 50th and 95th percentiles in OpenCV HSV (hue 0–179, saturation and
value 0–255) were:

| Pixels | H | S | V |
|---|---|---|---|
| Ball | 17 / 18 / 20 | 84 / 124 / 139 | 164 / 201 / 227 |
| Skin | 6 / 11 / 18 | 26 / 62 / 99 | 66 / 124 / 165 |

On the C270 the ball is a pale yellow-orange, so hue does most of the work:
the hue floor of 15 removes about 82% of the skin pixels. The other two floors
each remove a different group of what remains:

- Yellowish highlights on the skin reach the ball's hue but are weakly
  saturated, so the saturation floor of 85 removes them.
- Shaded skin between the fingers passes hue and saturation but is dark
  (V 52–97), so the value floor of 120 removes it. This cuts the skin that
  gets through from 1.5% to 0.003% of skin pixels.

The default range, `H 15–25, S ≥ 85, V ≥ 120`, keeps 93.5% of the ball's
pixels, and the morphological closing fills the gaps. Run over every frame of
the recording (1,622 frames at 640 px wide), it gave:

| Frames | Count | Result |
|---|---|---|
| Ball fully in view | 175 | 173 detected (98.9%) |
| Ball cut off by the frame edge | 93 | 79 detected (85%) |
| No ball (stress ball, phone or empty wall, often with a hand in view) | 1,354 | 0 false detections |

Almost all the misses are frames where the edge cuts off part of the ball, so
its outline fails the roundness check. Fitting a circle to the visible arc
would recover these, and would place the centre where it really is, even
outside the frame (planned).

Each floor has a test that uses a colour taken from these measurements:
shaded skin for the value floor, highlights for the saturation floor, and
tan and dark skin for the hue floor. Loosening any floor makes its test fail.

The first range was set from typical colours before any footage was recorded
(`H 5–22, S ≥ 160, V ≥ 150`, for a strongly saturated orange). It found the
ball in none of these frames. The current values come from one recording,
under one lighting condition and with one person's hand. Under the lab
lighting, re-tune with the click-to-sample tool and check the mask with the
hand in view.

The ball is small: 40 mm is about 31 px across at 1 m from the C270 and about
10 px at 3 m, so `min_area_px` is 60.

Known limit: any round orange blob passes the colour and shape checks. The
tracker will reject such distractors by gating detections against the Kalman
filter's predicted position (planned).

A tennis-ball profile (`--object tennis_ball`) is also provided, because the
coursework brief names a tennis ball as Object A.

### Object B: football-pattern stress ball

`pantilt/detection/pattern.py` finds the stress ball with plain image
processing, in about 4 ms a frame. A neural detector (YOLO) was considered
first, but it needs a far heavier model for every frame.

**Why not colour.** The ball is white with black patches, and neither colour
picks it out of a scene:
- Near the camera, an over-exposed hand is as white as the ball.
- Cables, hair and a phone are as black as the patches.

**What it looks for.** What only the ball has is the pattern: small, compact
black patches, each completely surrounded by white, several together on a
round outline. Earlier versions, compared side by side on the recordings,
showed what each step has to handle:

| Approach | What went wrong |
|---|---|
| Fixed brightness levels for black and white | A near, over-exposed ball's patches only drop to brightness ~100, so they are not "black" |
| "Darker or brighter than the local average" | Every edge in the image turned into a black–white pair |
| Black patches ringed by white, alone | Also matched a printed logo, an eye and a camera lens |
| Patches grouped on a round outline | The ball itself, as below |

**Pipeline:**

1. **Patches:** blobs of pixels clearly darker than their surroundings (an
   adaptive threshold). A blob is kept only if:
   - it is compact, not a line or ragged;
   - the ring around it is mostly colourless and much brighter than the
     patch;
   - that ring scales with the patch, so a lens's thin bright rim inside a
     black phone does not count.
2. **Groups:** patches close together form a group, and a detection needs at
   least two. One dark spot ringed by white (an eye, a logo) is not a ball.
3. **Outline:**
   - The patches give a rough circle.
   - Rays from its centre find the rim: the biggest brightness step with
     white inside and background, not another patch, outside.
   - A robust circle fit (RANSAC) keeps the circle most rim points agree on.
4. **Memory:** for 8 frames after a detection, one patch near the last
   position is enough. A far ball's patches are 1–2 px wide and usually only
   one survives.

**Results.** "Found" is the share of frames with the ball in view.

| Test | Found | False detections | Notes |
|---|---|---|---|
| **Live run with the C270** (30 fps) | **72%** of 1,293 frames | 1 in 235 frames without the ball | ~79% near, middle and far (to arm's length); 58% close up; 61% during fast moves |
| First video, ball against the wall | 87% | – | near and middle distance |
| Near-to-far take | 43% | – | far ball at 1.2–2 m, 15 fps, motion blur |
| Desk session, ball on a white desk | 10% | – | the rim is faint, white against white |
| 2,897 frames without the stress ball | – | 5 | none in the empty-background takes |

The live run was measured from a screen recording of the detection viewer. A
frame counts as a detection when the viewer drew its green circle and did not
show "NO TARGET".

**Changes made from the measurements:**
- **Grouping widened from 2.5 to 3 times the patches' size.** On a football,
  neighbouring pentagons are about 2.2 times their size apart when facing the
  camera, and further apart towards the edge. At 2.5, a close ball's patches
  often did not group. The change recovered 126 of the 363 frames the live
  run missed, and took the near-to-far take from 28% to 54%, with no extra
  false detections.
- **Memory fallback limited to small balls.** When the memory finds a patch
  but no outline, it reports the ball at the patch with its last size. That
  is now done only for balls up to 12 px in radius. For a near ball, one
  patch can sit by the edge: the live run showed circles placed well off a
  close ball this way. The cost is that a ball on a white desk, whose rim is
  faint, is found less often (31% to 10%). The tracker steers the rig to the
  detected centre, so a missed frame (the rig holds still) is better than a
  wrong centre.
- **Circle-fit bug fixed.** Three nearly collinear rim points gave a huge
  circle, whose tolerance let every point agree with it. Fixing this cut the
  false detections from 42 to 13 before the changes above, and to 5 after.

**Known limits:**
- The ball is reliable against a background up to arm's length.
- It is weaker close up and during fast moves.
- It is weak on white surfaces.
- More light helps: the live run at 30 fps found the far ball far more often
  than the recorded take at 15 fps.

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
