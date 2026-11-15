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
- Camera: Logitech C270 HD webcam, mounted on the rig, connected over USB. The
  tools find it by name. OpenCV numbers cameras in the order of their unique
  IDs, so the C270's number depends on what else is connected: on the
  development MacBook it is 0 and the built-in camera is 1. On macOS, the app
  you run the tools from (Terminal or VS Code) needs camera access: System
  Settings > Privacy & Security > Camera.
- No other sensors or hardware are used.

## Repository layout

| Path | Contents |
|---|---|
| `pantilt/` | The Python package: camera, detection, filtering, control, serial link, UI |
| `config/` | `default.yaml` (documented defaults) and `tuned.yaml` (values saved by the tuning tools) |
| `tests/` | Unit tests (`pytest`) |
| `firmware/PanTiltSerial/` | The provided firmware and its protocol guide, kept for reference only |
| `data/dataset/` | Labelled test clips of each object, in two sets by lighting: `in_lab/` and `out_of_lab/` ([details](#test-dataset)) |
| `data/recordings/` | The original recordings the clips are cut from (large, not in git) |
| `scripts/setup_env.sh` | Creates the Python environment |
| `tests/README.md` | What each test file and testing tool checks |
| `AI_PROMPT_LOG.md` | Record of every prompt given to the AI assistant and its full reply |

## Setup

Requires Python 3.10 or newer. FFmpeg is optional (`brew install ffmpeg`):
it makes smaller test clips.

On macOS or Linux, one command creates the environment in `.venv`, installs
the packages and runs the tests. It is safe to run again.

```bash
./scripts/setup_env.sh
source .venv/bin/activate          # in every new terminal
```

VS Code users can select `.venv/bin/python` as the interpreter (Command
Palette > Python: Select Interpreter), and new terminals will then activate
it automatically. By hand, or on Windows:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest                             # run the tests; see tests/README.md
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

### Calibrating for the lighting

Calibrate before each run, where the tracker will run and under the light it
will run in:

```bash
python -m pantilt.tools.calibrate --lighting in_lab --notes "lamp behind camera"
python -m pantilt.tools.detect                     # then check it, or start the tracker
```

1. Hold the ball over the small circle in the middle and press **Space**.
   For 6 s, keep it over the circle while moving it slowly from close to the
   camera out to arm's length and back. The ball looks different at each
   distance (see below), so it must be sampled at all of them.
2. Put the ball out of sight and press **Space**. For 4 s, show what will be
   in view while tracking: your hand, open and closed, moving around.
3. Review the new range live, with its mask in the corner. Then press **s**
   to save, **r** to redo or **q** to quit.

Saving writes the range to `config/tuned.yaml`, which the detection viewer
and the tracker load. It also adds a line to
`data/calibration/calibrations.csv`, recording when, under which lighting and
how well each calibration worked.

**Why calibrate:** the camera sees the same ball differently under different
light. These are the ball's pixels (5th / 50th / 95th percentile) in two
out-of-lab recordings:

| Recording | H | S | V | Default range finds the ball in |
|---|---|---|---|---|
| First video | 15 / 18 / 20 | 74 / 123 / 136 | 147 / 192 / 226 | 94% of frames |
| Second session (desk, daylight) | 10 / 13 / 19 | 52 / 83 / 126 | 171 / 223 / 241 | 21% of frames |

In the second session the ball sits among the skin colours of the hand, so the
default range missed it and once picked a fingertip instead. Two fixes that
would have avoided calibration were tried, and neither works:

- **Locking the camera:** OpenCV on macOS cannot lock the C270's exposure or
  white balance. Every property set is refused.
- **Correcting white balance in software:** scaling the colour channels so the
  white desk averages grey did not help. The background was already neutral,
  and the ball still measured hue 17 against 12.

**How the range is chosen** (`pantilt/calibration.py`):

1. Take the ball's hues from its coloured pixels. Grey highlights and the
   printed logo have no meaningful hue, so they are left out.
2. Try a few hue windows around those hues, and prefer the narrowest that
   keeps nearly as much of the ball as the widest. A wide window admits
   yellows and greens that the background sample may not have included.
3. For each window, score every pair of saturation and value floors exactly,
   using cumulative 2-D histograms. Find the lowest floors that keep the ball
   while letting through at most 0.05% of the background pixels.
4. Set the floors a small margin above those (saturation +5, value +20).
   They never go below saturation 30 or value 60, where hue and saturation
   are too noisy to rely on.
5. Run the full detector on the sampled frames. Scattered background pixels
   are harmless, but a few can clump into a ball-shaped blob. While any
   background frame gives a detection, tighten the background limit by a
   factor of 4 and refit.

If the ball and the background cannot be separated, the fit is marked poor and
not saved.

**Why the floors come from the background:** the first version raised the
floors as high as the ball sample allowed. A ball calibrated close to a light
got a value floor of 233 out of 255, and it was lost as soon as it moved
further away and looked darker. The sample shows the ball at only one
distance, so it should not set the floors. The background, which the range
must reject, should. With the change, the same kind of session gives a value
floor of 63.

**Why the ball must be sampled near and far:** the ball's colour changes with
distance, as measured in a take that moved it from near to far:

| Ball | Size | H | S | V |
|---|---|---|---|---|
| Near, over-exposed | 20–26 px radius | 23 | 60 | 238 |
| Middle | 17 px | 19 | 72 | 226 |
| Far, 1.2–2 m | 9–11 px | 20 | 100 | 160 |

A calibration sampled only close to the camera gave hue 23–32. In that take
it found the ball in 29% of the frames where it was in view, because the far
ball (hue 20) never got a strict seed. Sampled near and far, the range came
out as `H 15–29, S ≥ 39, V ≥ 150`. It found the ball in 80% of those frames
(81% with local leniency), and in every frame from 1.2 m to 2.0 m, with no
false detections: none in the 83 frames with the ball out of view and none
in 687 frames of other objects. Most of the remaining misses are a near ball
over-exposed to plain white, which no colour range can find (see the
lighting notes below). The in-view labels were corrected first: the Space
marks were about 1 s early, and colour thresholding showed where the ball
really left and came back. The first version of the tool could not sample a
far ball at all: its 17 px sampling disc was bigger than a ball 2 m away, so
those frames were skipped as "not on the ball". The disc is now 6 px.

On the second session's takes, calibration raised detection from 21% to 80%
of the frames of the ball take, and to 89% with local leniency (below), with
no false detections in 942 frames without the ball. The remaining misses are
mostly frames where the handheld camera was moving fast.

### Local leniency around the ball

Under strong light a near ball is over-exposed. These are measurements from a
recording, out from the centre of a ball about 100 px across:

| Part of the ball | H | S | V |
|---|---|---|---|
| Centre | 19 | 18 | 243 |
| Middle | 25 | 30 | 242 |
| Rim | 10 | 51 | 226 |

Only the rim still looks orange, so a single colour range sees a crescent,
which fails the roundness check. A far ball has the opposite problem: it is
darker and paler than when calibrated.

So the ping-pong ball's detector uses two ranges, the way Canny edge detection
links weak edges to strong ones:

1. **Find a seed with the strict range.** The calibrated range finds the
   ball, or any part of it, anywhere in the frame.
2. **Use a lenient range next to the seed.** Inside a disc 1.3 times the
   seed's size, a lenient range is also accepted. It covers paler or darker
   orange (the hue window widened by 8, saturation ≥ 40, value ≥ 60) and
   over-exposed pixels (value ≥ 200 with a trace of colour, any hue). The
   rest of the frame still needs the strict range.
3. **Reject leaks.** If the lenient growth reaches the edge of its disc, it
   has met something else, such as a hand, and is discarded.
4. **Never spoil a good blob.** The growth is used only if the result fills
   its enclosing circle at least as well as the strict blob alone. A
   recovered crescent becomes a fuller disc, while a finger or a patch of
   white desk makes a bulge.
5. **Hold briefly.** For 5 frames after a strict detection, the lenient range
   is also tried around the last position. Detections found this way do not
   restart the count, so it cannot follow something else for long.

The settings are under `ping_pong_ball` in `config/default.yaml`.

**Effect, measured on three recordings**, each with the same strict range,
with and without leniency:

| Recording | Ball found | False detections | Centre moved by leniency |
|---|---|---|---|
| Near, over-exposed ball (review phase) | 122 → 192 of 726 frames | none seen | Crescents corrected by up to 40 px |
| Desk session | 369 → 412 of 464 | 0 → 0 of 942 | Pale lower half recovered |
| First video (skin and ball share a hue) | 253 → 253 of 268 | 0 → 0 of 1,340 | 0 px in 95% of frames |

The fill-ratio rule (step 4) was added after the first version let fingers
pull the centre by up to 7 px in the first video.

**Lighting for a reliable run.** Over-exposure is a lighting problem, and the
detector can only partly undo it. The near ball's most saturated part, the
rim at S 51, sits close to the saturation floor that the hand forces in that
scene, so a near ball can go unseen. Better light helps more than any
threshold:

- **Light from a distance, not right behind the camera.** Brightness falls
  with the square of the distance from the lamp. With a lamp just behind the
  camera, a ball held near the camera is several times brighter than one at
  arm's length, and it over-exposes. Place the light 1.5–2 m from where the
  ball will move, or bounce it off a wall or the ceiling, so the ball looks
  about as bright near and far.
- **Lamp type:** use an LED with a fixed colour temperature (daylight,
  5000–6500 K) and good colour rendering (CRI 90+). Diffuse it (a softbox,
  or paper over the lamp) so the glossy ball shows a soft highlight rather
  than a white spot.
- **Steady light:** daylight from a window changes with clouds and the time
  of day, so a light you control keeps the calibration valid. Keep the window
  out of the background as well: a bright window makes the camera shorten its
  exposure, which darkens the ball.
- **Motion blur:** more even light lets the camera use a shorter exposure, so
  a ball moving at normal hand speed blurs less.

The lamp is part of the room, not the rig. The brief says no sensors or
hardware may be added to the rig, but check that a lamp is acceptable for the
demonstration. The system still works without one, by calibrating under
whatever light the lab has.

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

## Test dataset

Labelled recordings of each object, used to tune and test the detectors and
the tracker without the rig. Lighting changes how the objects look to the
camera, so the dataset is split into two sets, each in its own folder:

| Set | Folder | Lighting |
|---|---|---|
| In lab | [data/dataset/in_lab/](data/dataset/in_lab/) | The lab where the rig is demonstrated. Not recorded yet. |
| Out of lab | [data/dataset/out_of_lab/](data/dataset/out_of_lab/) | Other indoor lighting. |

Each set's folder holds:

| Path | Contents |
|---|---|
| `manifest.yaml` | Describes every clip: the source recording and frames it was cut from, the frames where the object is in view, and events worth testing on their own, such as the object touching the frame edge. The labels are written from it. |
| `clips/<clip>.mp4` | The clips: 640 px wide (the tracker's working width), H.264, no audio. |
| `labels/<clip>.csv` | One row per frame: `frame`, `source_frame`, `t_s` (seconds since the clip's first frame) and `in_view` (1 when the object is at least partly in view). |
| `sheets/<clip>.jpg` | A contact sheet: a thumbnail every 0.5 s, labelled with the clip time and source frame. The bar under each thumbnail is green when the object is in view, so the labels can be checked by eye. |
| `timestamps/<source>.csv` | The capture time of every frame, for takes made with the recording tool. |

A clip's name gives the object letter, the object and the take number, for
example `A_ping_pong_ball_01`. `N` clips contain no object, so every detection
in them is a false one. The original recordings stay out of git in
`data/recordings/<set>/`, and the manifest records each one's SHA-256.

### Out-of-lab set

| Clip | Object | Length | Covers |
|---|---|---|---|
| `A_ping_pong_ball_01` | A | 9.4 s | Ball entering and leaving at the edges, rising to the top edge with the palm and fist in view, then 0.5 s of empty wall |
| `B_stress_ball_01` | B | 17.1 s | Ball near and far, partly above the top edge, and a fast exit with motion blur. Before the ball appears, the top of a head shows at the edge |
| `N_no_object_01` | none | 3.7 s | Empty wall with a head moving at the edge |
| `C_phone_01` | C | 23.9 s | Front, back, landscape and edge-on views, often cut off by the edge. Auto-exposure swings while the phone fills the frame |

These clips come from one 54 s recording made on 2026-11-15 with the C270
(1080×720 at 30 fps). The camera was held still while each object was moved
by hand in front of a grey wall. The objects are close to the camera: the
ping-pong ball is about 100 px across, roughly 0.3 m away. The clips, labels
and contact sheets total 3.3 MB.

### Recording new takes

`pantilt.tools.record` records one take of each object with the C270 and adds
it to a set, with its labels:

```bash
python -m pantilt.tools.record --set in_lab --notes "lab lights, 0.5-2 m"
```

1. A preview window opens. Press **Enter** to start. After a 3 s countdown,
   take A (the ping-pong ball) records.
2. Move the object: slowly, then at normal hand speed, near (0.5 m) and far
   (2 m), held in the hand, out of the frame and back.
3. Press **Space** when the object leaves the view and again when it comes
   back. These marks become the take's `in_view` labels.
4. Press **Enter** to end the take. The next object's countdown starts. The
   order is A, B, C, then N: the background with your hands in view but no
   object.
5. **Esc** stops early. Finished takes are kept.

The tool then adds each take to the set's manifest and builds its clip,
labels and contact sheet. Check the contact sheets. If a Space mark was late,
correct `object_frames` in the manifest and run
`python -m pantilt.tools.dataset refresh --set in_lab`. Then commit
`data/dataset/in_lab/`.

Useful options (`--help` lists them all):

| Option | Effect |
|---|---|
| `--objects A C` | Record only some objects, in this order |
| `--duration 20` | End each take after 20 s instead of on Enter |
| `--camera 0` | Use this OpenCV camera number instead of finding the C270 by name |
| `--no-preview` | No window: press Enter in the terminal |

The tool measures the camera's real frame rate before it starts and warns if
it is low: in dim light the C270 lengthens its exposure, which lowers the
frame rate. In daylight indoors it delivered 30.1 fps.

### Checking and rebuilding

```bash
python -m pantilt.tools.dataset list -v      # each set: clips, in-view ranges, events
python -m pantilt.tools.dataset check        # do the clips and labels match the manifests?
python -m pantilt.tools.dataset refresh      # rewrite labels and sheets after editing a manifest
python -m pantilt.tools.dataset build --set out_of_lab   # re-cut clips from data/recordings/
```

Each command works on both sets unless `--set` is given. `build` checks each
recording's SHA-256 before cutting, so a clip can only be rebuilt from the
file it was first cut from. It uses FFmpeg if installed, and otherwise
OpenCV, which writes larger files. Both select frames by number, and the tests
confirm the cut is frame-accurate. To add a recording made another way, copy
it into `data/recordings/<set>/`, add it under `sources:` and its clips at the
end of the manifest, and run `build`.

## Development and testing tools

There is one rig in the lab, so the serial side can be developed and tested
without it.

| Tool | Command | Purpose |
|---|---|---|
| Mock board | `python -m pantilt.tools.mock_board` | Runs a fake PanTiltSerial board on a virtual serial port and prints each command it receives with the servo angles the real firmware would set. It follows the firmware's rules: boot delay, banner, 32-character limit, `OK` with no newline. macOS and Linux only. |
| Rig check | `python -m pantilt.tools.rig_check [--port PORT]` | Runs the USAGE.md test sequence (centre, pan ±0.5, tilt ±0.5) on the rig or the mock board, reports each `OK` and its round-trip time, and prompts you to record which way each axis moves. `--list` shows the serial ports. |

The unit tests (`pytest`) run the real serial client against the mock board
over a virtual serial port.

## Third-party libraries

| Library | Used for |
|---|---|
| NumPy | Array maths for images and filters |
| OpenCV (`opencv-python`) | Camera capture, image processing, drawing the overlay |
| pySerial | Serial communication with the Arduino |
| PyYAML | Reading the configuration file |
| pytest | Unit tests |
| FFmpeg (optional, command line) | Cutting the test clips as H.264 |

## Use of AI assistance

This project was developed with help from an AI coding assistant (Claude Code).
Every prompt and the assistant's full reply are recorded in
[AI_PROMPT_LOG.md](AI_PROMPT_LOG.md).
