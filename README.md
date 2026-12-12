# Pan-Tilt Object Tracker

**PDE4446 Sensing and Control coursework 2**

**Bilal Baslar M01099599**

## Video to watch

**[Demo Video](https://youtu.be/lm-4tfFD4d4)**


**[Submited Explanation Video](https://youtu.be/HQTF5DoSdBo)**


**[AI Generated Explanation Video](https://youtu.be/z88Nnt-uyzw)**


---


## Objects tracked

| Object | Description | Detection approach |
|---|---|---|
| A | Orange ping-pong ball (40 mm) | Colour threshold in HSV, then a roundness check ([details](#object-a-orange-ping-pong-ball)) |
| B | Ping-pong-sized football-pattern stress ball | Black patches ringed by white, grouped, on a round outline ([details](#object-b-football-pattern-stress-ball)) |
| C | Mobile phone in a black folio case (non-spherical, own choice) | A YOLO26n network trained on phones, on the CPU ([details](#object-c-phone-in-a-black-folio-case)) |

### Approach

```mermaid
flowchart LR
    CAM["C270 camera<br/>640×480, 30 fps"] --> SRC["Frame source<br/>camera.py<br/>newest frame only"]
    SRC --> DET{"Detector for<br/>the chosen object"}
    CFG["config/default.yaml<br/>+ tuned.yaml"] --> DET
    CALT["calibrate tool"] --> CFG
    DET -->|"A: colour"| COL["colour.py<br/>strict range + local leniency"]
    DET -->|"B: pattern"| PAT["pattern.py<br/>patches + round outline"]
    DET -->|"C: yolo"| YOL["yolo.py<br/>YOLO26n phone model"]
    COL --> D["Detection<br/>centre, radius or box, confidence"]
    PAT --> D
    YOL --> D
    subgraph ENG["engine.py: one step per frame, on one thread"]
        GEO["geometry.py<br/>pixel error → angle"]
        KF["prediction.py<br/>rig model + Kalman filter<br/>aim ~0.3 s ahead"]
        CTL["control.py<br/>deadband, P step,<br/>rate limit, clamp"]
    end
    D --> GEO
    GEO -->|"object angle"| KF
    KF -->|"aim − command"| CTL
    GEO -.->|"prediction off (k)"| CTL
    CTL -.->|"commands sent"| KF
    CTL -->|"target pan, tilt<br/>-1.0 .. +1.0"| LINK["RigLink<br/>serial_link.py"]
    LINK -->|"'pan tilt' line, ≤ 50 Hz"| UNO["Arduino Uno<br/>PanTiltSerial firmware"]
    UNO -->|"OK"| LINK
    UNO --> SRV["Pan and tilt servos"]
    SRV -.->|"move the camera"| CAM
    D --> OVL["Overlay<br/>tools/track.py"]
    CTL --> OVL
    CTL --> LOG["Run log and bag<br/>runlog.py, bag.py"]
    LINK --> LOG
```
1. **Capture.** The newest frame is taken from the C270. Older frames are
   dropped, so the tracker never works on a backlog.
2. **Detection.** The chosen object's detector finds it and returns its
   centre, radius or box, and a confidence. Each object names its detector in
   the configuration, and the keys `1`, `2`, `3` switch between them.
3. **Geometry.** The pixel error from the image centre is converted to an
   angle with a pinhole model of the C270.
4. **Filtering and prediction.** A model of the rig, driven by the commands
   already sent, gives the camera's angle. Adding it to the image error gives
   the object's angle in the world. A constant-velocity Kalman filter on that
   angle smooths it, ignores a detection that jumps away from the prediction,
   bridges missed frames, and predicts where the object will be when a command
   sent now takes effect, about 0.3 s later.
5. **Control.** The controller moves the command a step towards that aim
   point, through a deadband, a proportional step, a rate limit and a clamp
   to the rig's soft limits. The engine decides the mode on every frame
   (tracking, coasting, holding and so on) and steers only while armed. With
   the prediction off (`k`), the controller steers by the raw angle error.
6. **Serial.** RigLink sends the newest target to the Arduino as
   `"<pan> <tilt>\n"`. The Arduino sets the servos and replies `OK`.
7. **Feedback, display and logging.** The servos turn the camera, which
   changes the next frame. The overlay shows the detection, the frame centre,
   the predicted aim point and the commands, and every frame, command and
   reply is logged on one clock.

## Implementation

| Path | Contents |
|---|---|
| `pantilt/` | The Python package ([modules](#modules)) |
| `pantilt/tools/` | Command-line tools ([list](#development-and-testing-tools)) |
| `config/` | `default.yaml` (documented defaults) and `tuned.yaml` (values saved by the tuning and calibration tools) |
| `models/` | The phone's YOLO networks as ONNX, with where they come from and why one was chosen ([models/README.md](models/README.md)) |
| `tests/` | Unit tests (`pytest`); [tests/README.md](tests/README.md) explains each file |
| `firmware/PanTiltSerial/` | The provided firmware and its protocol guide, kept for reference only |
| `data/dataset/` | Labelled test clips of each object, in two sets by lighting: `in_lab/` and `out_of_lab/` ([details](#test-dataset)) |
| `data/recordings/` | The original recordings the clips are cut from, at full quality: the out-of-lab ones (about 150 MB). The in-lab ones are kept out of git, as one is over GitHub's 100 MB file limit |
| `data/calibration/` | A log of every lighting calibration, created by the calibration tool |
| `data/logs/` | One folder per tracking run: video, per-frame log and every serial message. Kept out of git (the videos show people) |
| `docs/` | [test-dataset.md](docs/test-dataset.md): the test clips and how to record them; [estimators.md](docs/estimators.md): the predictive estimators compared, and why the Kalman filter was kept; [csrt-lock.md](docs/csrt-lock.md): the CSRT lock; `images/`: the README's figures |
| `scripts/` | `setup_env.sh` creates the Python environment; `make_mask_figures.py` draws the mask figures from the test clips |
| `TODO.md` | Remaining work |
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

### Quick start

```bash
source .venv/bin/activate
python -m pantilt.tools.calibrate --lighting in_lab    # fit the ping-pong ball's colour to the light
python -m pantilt.tools.detect                         # Object A live on the C270
python -m pantilt.tools.detect --object stress_ball    # Object B live
python -m pantilt.tools.rig_check                      # move the rig through its test sequence
python -m pantilt.tools.record --set in_lab            # record labelled test takes
python -m pantilt.tools.track                          # track A, B and C with the rig
```

Each tool takes `--help`.

### Tracking with the rig

```bash
python -m pantilt.tools.track              # the rig; starts disarmed, on Object A
python -m pantilt.tools.track --dry-run    # no rig: nothing is sent
```

All three objects are loaded at start, and the tracker lists them with
their keys. An object whose detector cannot load (for example a missing
model file) is listed as unavailable and refused; the others still work.
Switching object leaves the rig where it is and clears the old target.

| Key | Action |
|---|---|
| `a` | Arm the motors, or disarm them (the rig holds) |
| `space` | STOP: disarm at once and hold |
| `h` | Ramp home, then disarm |
| `1` `2` `3` | Object A (ping-pong ball), B (stress ball) or C (phone) |
| `-` `=` | Lower or raise the gain (0.5 to 8) |
| `k` | Kalman prediction on or off |
| `e` | Next estimator |
| `z` | Size-based gain on or off |
| `w` | Pause or resume recording the video |
| `m` | Show or hide the detection mask |
| `q` / `Esc` | Ramp home and quit |

`--a`, `--b` and `--c` choose other profiles from `config/default.yaml`
(for example `--c phone_coco`). Every run is recorded under `data/logs/`
(video, detections, commands and the board's replies);
`python -m pantilt.tools.bag info` and `python -m pantilt.tools.compare`
look at the newest run afterwards (or give a run's folder; quote a path
with a space in it).

When the object is lost, the rig holds. It follows the object's path for
up to 0.6 s only if the object was leaving at the edge of the view **and**
had been seen in 15 frames in a row (`follow_min_frames`): on the rig, a
ball tossed in the air and seen for a few frames flung the camera up to the
ceiling. The gain keys stop at 8: at 12 the commands swung three times a
second. The phone gets no size-based gain: that gain was tuned for balls,
and the phone, larger in the image, got the maximum on every frame.

### Detection viewer

Shows detection live, with the overlay, without moving the rig. [pantilt/tools/detect_lesson.md](pantilt/tools/detect_lesson.md) explains how its code works, step by step, with exercises:

```bash
python -m pantilt.tools.detect                     # the C270 (found by name), orange ball
python -m pantilt.tools.detect --source clip.mp4   # a recorded video
python -m pantilt.tools.detect --tune              # with HSV sliders
python -m pantilt.tools.detect --object phone         # Object C
python -m pantilt.tools.detect --object stress_ball   # Object B; press v for its debug view
```

Keys: `q` quit, `m` show/hide the mask, `v` show the detector's debug view full
size, `space` pause (detection keeps running on the paused frame, so you can
tune against a still image), `s` save the tuned values to `config/tuned.yaml`.
On exit it prints the detection rate and the median and maximum detection
time.

**Fine-tuning a colour by hand** (the calibration tool below is quicker for
the ping-pong ball):

1. Run with `python -m pantilt.tools.detect --tune` and pause on a frame with the ball in view.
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

[Calibration for the lighting](#calibration-for-the-lighting) explains why
this is needed and how the range is fitted.

### Checking the mask

The mask is the quickest way to see whether a colour range is right. It is
white where a pixel's colour is inside the range, and the detector then
takes the roundest, largest white blob as the ball. The calibration tool's
review step shows it in the bottom-right corner, and so does the detection
viewer (`python -m pantilt.tools.detect --tune`, then `m`).

![The detection viewer in the lab: the ball found (green circle), with the mask in the bottom-right corner](docs/images/mask_viewer.jpg)

*The detection viewer on the in-lab test clip, with the range used on the
rig. The mask (bottom right) holds one small blob, the ball, and nothing
else.*

A good mask has one white blob on the ball and no large blob anywhere
else, with the hand in view and the ball both near and at arm's length.
Below, the same frames are thresholded with the range used on the rig and
with one setting wrong at a time. A green circle marks a detection on the
ball and a red one a detection somewhere else. The counts at the bottom are
over 291 frames of the in-lab ball clip and 556 frames of the in-lab clip
with no ball.

![Masks of three in-lab frames: with the rig's range, with the saturation floor too low, the value floor too low, and the value floor too high](docs/images/mask_debugging.jpg)

| What the mask shows | Cause | What to change |
|---|---|---|
| One blob on the ball, nothing else large | The range is right | Save (`s`) |
| The hand or sleeve joins the ball in one big blob, and the centre moves off the ball | Saturation floor too low: pale skin and white cloth pass | Raise *S low* |
| Blobs on the background (plant pots, boxes, the robot arm's yellow emergency stop) | Value floor too low, or the hue window too wide | Raise *V low*, or narrow the hue window |
| The ball is only a small spot, and it is lost at arm's length or in shade | Value (or saturation) floor too high | Lower it, and check the ball near and far |
| Nothing at all | The hue window misses the ball | Click on the ball to sample it again |

With the value floor at 97, the range kept the ball but also passed the
plant pots, and it found a "ball" in all 556 frames without one. The range
used on the rig (`V ≥ 202`) found the ball in all 291 frames and nothing in
the 556. `scripts/make_mask_figures.py` draws both figures from the test
clips.


### Modules

| Module | Role |
|---|---|
| `camera.py` | Frame sources. The C270 is found by name and read on a background thread that keeps the newest frame; a video file can stand in for it |
| `detection/colour.py` | Object A: colour blob detector with local leniency |
| `detection/pattern.py` | Object B: pattern-ball detector |
| `detection/yolo.py` | Object C: YOLO network run by OpenCV's DNN module, with hysteresis (and an optional dark-box check) |
| `detection/__init__.py` | Builds the detector named in an object's settings |
| `calibration.py` | Fits Object A's colour range to the current lighting |
| `geometry.py` | Pinhole camera model: pixel position to angle |
| `engine.py` | The tracking loop, one step per frame: detect, predict, choose the mode, control, send. It draws nothing, so the live tracker and the tests run the same code |
| `prediction.py` | The rig model (where the camera points, from the commands sent) and the constant-velocity Kalman filter that predicts the object's angle |
| `estimators.py` | Six other estimators that can replace the Kalman filter, kept for comparison ([docs/estimators.md](docs/estimators.md)) |
| `control.py` | The controller: angle error to pan and tilt commands, with the rig's axis signs, scale and limits |
| `runlog.py`, `bag.py` | Run recording: one CSV row per frame and a summary, and every frame, command and reply on one clock with the video |
| `tools/track.py` | The live tracker: keys, overlay and recording around the engine |
| `overlay.py`, `metrics.py` | On-screen overlay and frame-rate meter |
| `protocol.py` | The PanTiltSerial command format and the firmware's parsing rules |
| `serial_link.py` | `RigLink`, the serial link to the Arduino; `DryRunLink` for runs without the rig |
| `mock_board.py` | A fake PanTiltSerial board on a virtual serial port |
| `config.py` | Loads `config/default.yaml` with `tuned.yaml` on top; rejects unknown settings |
| `dataset.py` | The test dataset: manifests, clip cutting and per-frame labels |

------

### **Object A: orange ping-pong ball**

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

**How the colour range was chosen.** The ball is held in a hand, and skin
is close to it in colour. With `detect --tune`, the HSV sliders were set by
hand until the ping-pong ball was the only white blob in the mask; then the
ball was moved around and the background checked
([Checking the mask](#checking-the-mask)). On the first recording, the
ball's pixels (5th / 50th / 95th percentile, in OpenCV HSV: hue 0–179,
saturation and value 0–255) were:

| Pixels | H | S | V |
|---|---|---|---|
| Ball | 17 / 18 / 20 | 84 / 124 / 139 | 164 / 201 / 227 |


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
outside the frame. This is not built.

Each floor has a test that uses a colour taken from these measurements:
shaded skin for the value floor, highlights for the saturation floor, and
tan and dark skin for the hue floor. Loosening any floor makes its test fail.

The first range was set from typical colours before any footage was recorded
(`H 5–22, S ≥ 160, V ≥ 150`, for a strongly saturated orange). It found the
ball in none of these frames. The current values come from one recording,
under one lighting condition and with one person's hand. Under the lab
lighting, recalibrate with the calibration tool (below) and check the mask
with the hand in view.

The ball is small: 40 mm is about 31 px across at 1 m from the C270 and about
10 px at 3 m, so `min_area_px` is 60.

Known limit: any round orange blob passes the colour and shape checks. While
tracking, the Kalman filter ignores a detection that jumps more than 10 deg
from where it predicts the ball ([Tracking and control](#whats-used-in-all-tracking-and-control)),
which removes a distractor seen for one frame. It does not remove one that
stays in view: on the rig the robot arm's yellow emergency stop was taken for
the ball, so keep it out of the view.

#### Calibration for the lighting

The calibration tool is described under
[Running](#calibrating-for-the-lighting); this is why it is needed and how it
works.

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
over-exposed to plain white, which no colour range can find: the light was
too close to the ball. The in-view labels were corrected first: the Space
marks were about 1 s early, and colour thresholding showed where the ball
really left and came back. The first version of the tool could not sample a
far ball at all: its 17 px sampling disc was bigger than a ball 2 m away, so
those frames were skipped as "not on the ball". The disc is now 6 px.

On the second session's takes, calibration raised detection from 21% to 80%
of the frames of the ball take, and to 89% with local leniency (below), with
no false detections in 942 frames without the ball. The remaining misses are
mostly frames where the handheld camera was moving fast.

#### Local leniency around the ball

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
| Live run with a near, over-exposed ball (screen recording) | 122 → 192 of 726 frames | none seen | Crescents corrected by up to 40 px |
| Desk session | 369 → 412 of 464 | 0 → 0 of 942 | Pale lower half recovered |
| First video (skin and ball share a hue) | 253 → 253 of 268 | 0 → 0 of 1,340 | 0 px in 95% of frames |

The fill-ratio rule (step 4) was added after the first version let fingers
pull the centre by up to 7 px in the first video.

----

### ***Object B: football-pattern stress ball***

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

**Results** are under [Performance](#object-b-detection): the ball was found
in 72% of frames in a live run with the C270. In the recorded takes there
were 5 false detections in 3,528 frames of the other objects, but 14 in 125
frames of black cables on a white desk.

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
  close ball this way. The cost is that the ball is found less often on a
  white desk, where its rim is faint (35% to 10%), and in the near-to-far
  take (54% to 43%). The tracker steers the rig to the
  detected centre, so a missed frame (the rig holds still) is better than a
  wrong centre.
- **Circle-fit bug fixed.** Three nearly collinear rim points gave a huge
  circle, whose tolerance let every point agree with it. Fixing this cut the
  false detections from 42 to 13 before the changes above, and to 5 after.

**Known limits:**
- The ball is reliable against a background up to arm's length.
- It is weaker close up and during fast moves.
- It is weak on a white desk: the ball's rim is faint against it, and
  black cables lying on it gave 14 false detections in 125 frames.
- More light helps: the live run at 30 fps found the far ball far more often
  than the recorded take at 15 fps.

#### CSRT lock (tested in simulation, not in the final video)

The stress-ball detector looks for the ball afresh in every frame, so it
misses the ball in some frames and is sometimes fooled by the background.
The CSRT lock works another way: find the ball once, then follow *that*
object with a visual tracker. It was built and tested in simulation, but
there was not time to add it to the rig runs or the final video.

CSRT is OpenCV's *Discriminative Correlation Filter with Channel and
Spatial Reliability* tracker (Lukežič et al., 2017). It learns how the
object looks from one box, then in each frame searches near its last
position for the best match and updates what it has learned.

1. **Find:** the stress-ball detector runs as usual. When it has found the
   ball in 3 frames in a row, in about the same place, the lock takes its
   box.
2. **Follow:** CSRT is started on that box and the detector stops. CSRT's
   box centre goes to the Kalman filter and the controller exactly as a
   detection would.
3. **Lost:** when CSRT's best match is not clear enough (peak-to-sidelobe
   ratio under 0.08), the frame counts as a miss, and the rig coasts or
   holds as usual. OpenCV's CSRT never finds an object again after one
   such frame, so the lock restarts it from the last frame where it was on
   the ball.
4. **End:** only the operator ends a lock: `l` turns it on and off, and the
   object's key (`2`) makes the detector look again. Dragging a box round
   anything with the mouse, or `4`, follows that instead (Object D).

**Simulated testing.** The tracker was run on the recorded test clips
without the rig (`python -m pantilt.tools.evaluate --object stress_ball
--lock`, and a dry run of the tracker on the clips). With the lock, the
stress ball was found in 91% of the frames with it in view, against 53%
with the detector alone. Where the lock started on the ball, CSRT stayed on
it in 98% and 96% of the checked frames. The weak point is the start: in
the in-lab clip the detector fired on the background before the ball
appeared, and the lock held on to that. So the lock should be started with
the ball in view, or by dragging a box round the ball. The same lock found
the phone in 96% of frames (88% without), at under half the time per
frame. Full results: [docs/csrt-lock.md](docs/csrt-lock.md). CSRT is in the
`opencv-contrib-python` build, which `requirements.txt` installs.

### Object C: phone in a black folio case

`pantilt/detection/yolo.py` finds the phone with a YOLO26n network trained
on phones only. It runs on the CPU through OpenCV's DNN module, in about
35 ms a frame, with no extra library.

**Why a phone.** The brief asks for a non-spherical third object. A phone
is one: it is flat and rectangular, so unlike a ball it looks different from
every side (front, back with the camera bump, edge-on), and its outline
changes as it turns. That makes it a harder test of the detector and of the
tracker, whose target point moves as the phone turns. It is also always at
hand for the demonstration, and a common object that pretrained networks
know. The black folio case makes it harder still: closed, it looks like a
dark wallet.

**First approach: a dark rectangle with the phone's shape.** The phone with
its case is 85 × 160 mm, a ratio of 1.88. A classical detector looked for
dark regions whose fitted rectangle has that ratio (±10%), also with a
perspective correction from the four corners. Measured on the test clips,
it found the phone in only 10–25% of the frames with it in view, and fired
in 23–48% of the frames without it:
- The ratio only holds when the phone faces the camera squarely and nothing
  covers it. Tilted away, it measured 2.4; with a hand over one end, 1.5.
  The frame edge cuts it to anything.
- Other dark rectangles pass the same test: in the lab, a dark window panel
  and the monitors (16:9 = 1.78, within 6% of 1.88).

**First network: COCO's "cell phone" class.** Eight YOLO models trained
on COCO (YOLO11 and YOLO26, nano and small, 320 and 640 input) were
compared on the same clips ([models/README.md](models/README.md)). The
best, YOLO26s at 320, found the phone in 69% of in-view frames, but called
the white stress ball a phone, so a dark-box check was added (at least 30%
of the box below V 120). Then a live test on a MacBook camera, the phone
held up in its case, found it in only 1% of frames in one run and 37% in
another: the network rarely saw a phone in that view at all.

**The network used: trained on phones.** A YOLO26n trained on a phone
dataset (one class, "Phone"; by kylehue on Ultralytics Platform, AGPL-3.0)
found the phone in 76% of the frames of the same live test. On the test
clips it finds 88% of in-view frames (87% in the lab), against 69%, and it
also finds the dim take that the COCO model missed (51% against 12%). Its
input is 480: as good as 640, the size it was trained at, in 70% of the
time; 320 lost the phone in the lab. The COCO model is kept as the
`phone_coco` profile for comparison.

**Pipeline:**

1. **Letterbox:** the frame is scaled to 480 px on its longer side and
   padded to a square, so it is not stretched.
2. **Network:** one box per anchor with a "Phone" score; overlapping boxes
   are merged (NMS).
3. **No dark-box check** for this model: its mistakes are hands and
   laptops, not white objects. For `phone_coco`, a "cell phone" box is
   kept only if at least 30% of its pixels are dark (HSV value below 120):
   the case is black, and the white stress ball, which that network
   sometimes calls a phone, is not. In the in-lab stress-ball take this
   cut its false detections from 58 to 8. The level was first 80, fitted
   to the C270 recordings, but a MacBook camera showed the black case grey
   (its darkest quarter at V 60, against V 16 on the C270) and V 80
   rejected half of the phone boxes.
4. **Hysteresis:** a new phone needs a score of 0.40. For 15 frames
   (0.5 s) after a detection, 0.15 is enough near the last position, so a
   phone that turns edge-on or is half covered is kept. (With the COCO
   model this found 73% of the in-lab frames, against 61% for one fixed
   threshold of 0.25.) The tracker centres on the box's centre.

**Known limits:**
- **False detections:** in 16% of the frames of the other objects' clips,
  something is taken for a phone, mostly a hand holding a ball up near the
  face, and a laptop screen. Once the tracker has the phone it follows the
  box nearest its last position, so this matters when the phone is lost
  or out of view. Raising the scores to 0.80 / 0.60 cuts these to 3% of
  frames but finds 81% instead of 88%.
- A dim room is still the hardest: the 15 fps take on a desk (out of lab,
  03) was found in 51% of frames.
- The network was trained on someone else's phone images; its scores on
  them (mAP50 0.95) say nothing about this phone, case and camera, which
  is why it was measured here.
- At 35 ms a frame, detection limits the tracker to about 28 fps with the
  phone, against the camera's 30.

----

### What's used in all? Tracking and control

The same tracking and control serve all three objects. They see only the detection's centre (and its size), so a new object needs only a new detector.

Two facts about the rig shape the design:

- **The firmware takes absolute positions, and the servos move to each one
  at full speed.** Sending each new detection's position directly would
  make the camera jump and overshoot. Any smoothing has to happen in this
  program.
- **The camera sees a command about 0.3 s after it is sent:** a 0.15–0.20 s
  delay, then a lag of 0.1–0.25 s while the servo turns
  (`python -m pantilt.tools.bag delay` on the recorded runs). A controller
  that steers to where the object *is* always arrives late, and a higher gain
  makes it swing. At a prediction gain of 12 the commands swung three times a second.

#### Controller: incremental P control (`control.py`)

The controller keeps the command, in degrees from home, and on every frame
moves it a fraction of the error towards the object. On each axis:

1. **Deadband with two thresholds.** The axis starts moving when the error
   exceeds 0.75 deg (about 10 px) and stops below 0.25 deg, so detection
   jitter does not make the servos hunt.
2. **Proportional step:** `1 − exp(−kp × dt)` of the error, with kp 3 per
   second (6 while predicting) and at most 12% in one frame. `dt` is the
   measured time between frames, so the behaviour is the same at 30 fps
   with the balls, at the lower rate with the phone, and at 15 fps in a dim
   room.
3. **Soft zone:** errors under 3 deg are corrected more gently (down to 30%
   of the gain), so the camera settles without twitching.
4. **Rate limit:** at most 60 deg/s, and a step may grow by at most 1.3 deg
   from one frame to the next. Slowing down is never limited.
5. **Clamp:** pan to ±0.9 and tilt to ±0.6 command units. The controller's
   own state is clamped, so it cannot wind up beyond the limits.

The gain can also follow the object's size in the image. A near ball moves
faster in angle, so it gets up to 1.5 times the gain. This is off for the
phone, whose box changes size as it turns. The controller moves only after
two detections in a row (`ACQUIRING`), so one false detection does not move
the rig.

**Why P and not PID.** The command builds up step by step, so the
controller already integrates. A still object settles exactly on the centre
with no integral term, and with nothing to wind up. A derivative term would
difference noisy pixel positions at 30 fps and amplify the noise. The
prediction below supplies the look-ahead a derivative would give, from a
filtered estimate and a model of the rig instead.

#### Prediction: rig model and Kalman filter (`prediction.py`)

- **Rig model.** Each command sent acts after the measured delay, then
  through a first-order lag. The model gives where the camera points now,
  including movement that has been commanded but cannot be seen yet. This
  is the idea of the Smith predictor (Smith, 1957).
- **World angle.** The filter works on the object's angle in the world: the
  image error plus the camera's angle from the model. The rig's own turning
  drops out of that sum, so the velocity the filter estimates is the
  object's, not the rig's. Without the rig model, the filter lost the
  object about a sixth of the time in simulation.
- **Kalman filter.** A constant-velocity filter on each axis (angle and
  angular velocity), written out in NumPy because it has only two states.
  It takes microseconds per frame. Its noise settings (acceleration 100,
  measurement 0.6 deg) were chosen so that a still object stays still.
  Settings tuned for error alone led a still ball by 1.2 deg, past the
  deadband, so the rig would twitch.
- **Aim point.** The filter predicts the angle at the moment a command sent
  now takes effect (now + delay + lag) and uses 80% of the predicted
  movement, because a hand reverses. Speeds under 4 deg/s count as zero.
  The controller then steers by *aim − command*. Movement already commanded
  counts at once, before the image shows it, which removes the overshoot
  that delay causes. At rest the model equals the command, so if the model
  is slightly wrong the rig still settles on the object.
- **Smoothing and gating.** A detection more than 10 deg from the prediction
  is ignored once, as a false detection, and believed if the next frame
  agrees. Normal scatter is far smaller: 1.4 deg at the 99th percentile on
  the recorded runs.
- **Missed frames.** For up to 0.15 s the rig steers by the prediction
  (`COASTING`), then it holds. It goes on along the object's path, for at
  most 0.6 s and slowing down (`FOLLOWING`), only if two things are true:
  the object was leaving at the edge of the view, and it had been seen in 15
  frames in a row. Otherwise the rig holds still.

Nine estimators were compared on recorded runs, inside the real controller
and with a simulated rig ([docs/estimators.md](docs/estimators.md)). The
rig model mattered most. The predicting estimators were within about
0.5 deg RMS of each other, so the constant-velocity Kalman filter was kept:
it is the standard model for this job, and its settings keep a still object
still. The `e` key switches estimator while running, for comparison on the
rig.

On the rig the prediction cut the centring error by 20–30% at the same
object speed ([Tracking on the rig](#tracking-on-the-rig)). The cost is
more corrections: in the 12 Dec run the pan command changed direction about
twice as often with the prediction (2.0 times a second against 1.0,
`python -m pantilt.tools.compare`).

#### Modes and safety (`engine.py`)

| Mode | When | What the rig does |
|---|---|---|
| `SEARCHING` | No object seen since arming | Holds |
| `ACQUIRING` | Seen, but not yet on two frames in a row | Holds |
| `TRACKING` | Detected | Steers towards the aim point |
| `COASTING` | Missed for up to 0.15 s | Steers by the prediction |
| `FOLLOWING` | Left at the edge after a steady track | Goes on along its path for up to 0.6 s, slowing |
| `HOLDING` | Lost | The command is frozen; RigLink resends it so the servos keep holding |
| `HOMING` | `h`, or on quitting | Ramps home at 30 deg/s |

Safety checks:

- The tracker starts **disarmed**. It refuses to arm a real rig until the
  axis directions have been measured (`rig_steptest`), or while the serial
  link is down.
- `space` disarms at once and holds. Quitting ramps home instead of
  letting the closing port jump the servos.
- If the serial link drops, the tracker disarms. The board restarts at
  home, so the rig model is reset to home too, and the old target is
  replaced so that the link does not jump back to it when the board
  returns.
- Commands are limited twice: by the controller's soft limits and the rate
  limit, and by RigLink to -1.0 .. +1.0. NaN and infinity are refused at
  both. The gain keys are limited to 0.5–8.

## Performance

Detection is measured on the recorded test dataset and live; tracking on
the rig ([Tracking on the rig](#tracking-on-the-rig)).

### Tracking on the rig

An A/B run on 12 Dec (`python -m pantilt.tools.track --ab 20`): the Kalman
prediction switched on and off every 20 s of armed time, with all three
objects in turn, moved by hand from still to fast. Only the 104-419 s
stretch at the default gains is used (P gain 3, prediction gain 6; the
gains were changed after it). Error is the angle between the object and the
image centre, in frames where the object was tracked. Found is the share of
armed frames with a detection, so it falls when the object was out of view.

| Object | Prediction | Armed (s) | Found | Error median | Error p95 | Object speed median |
|---|---|---|---|---|---|---|
| A, ping-pong ball | off | 94 | 84% | 9.3 deg (126 px) | 21.5 deg | 23 deg/s |
| A, ping-pong ball | on | 91 | 93% | 7.3 deg (99 px) | 17.6 deg | 26 deg/s |
| B, stress ball | off | 44 | 79% | 9.5 deg | 22.1 deg | 19 deg/s |
| B, stress ball | on | 50 | 68% | 7.6 deg | 16.7 deg | 22 deg/s |
| C, phone | off | 13 | 98% | 8.5 deg | 20.5 deg | 17 deg/s |
| C, phone | on | 7 | 57% | 6.5 deg | 16.4 deg | 19 deg/s |

The object moved faster with the prediction on, so the fair comparison is
at the same speed. Median error (deg) by the object's speed:

| Object speed | A off | A on | B off | B on |
|---|---|---|---|---|
| 5-15 deg/s | 5.7 | 4.4 | 7.2 | 5.4 |
| 15-30 deg/s | 8.2 | 6.6 | 9.0 | 6.2 |
| over 30 deg/s | 12.3 | 9.8 | 12.2 | 9.7 |

The prediction cuts the error by 20-30% at every speed above 5 deg/s.
Below 5 deg/s both are 4-5 deg. The phone's on and off times are too short
to compare by speed.

**Checked by eye** (30 detections sampled per object from the same
stretch): ping-pong ball 29 right (one was the robot arm's yellow emergency
stop), phone 30, stress ball 21 (the others were the robot arm, a sign and
the table). The stress ball's figures include those false locks.

**The 9 Dec run** (7 minutes, all three objects, no A/B) gave the changes
listed under [Tracking with the rig](#tracking-with-the-rig):
- A ball tossed in the air, seen for a few frames, was followed up to the
  ceiling, where the rig held. All 13 follows that lost the object came
  after 11 or fewer detections in a row; the two that found it again,
  after 56 and 275.
- With the prediction gain at 12, the commands swung about 3.6 deg three
  times a second, at the speed limit on 9 frames in 10. The servos
  smoothed most of it (the camera moved about 0.5 deg).
- The phone, filling about 24% of the frame, always got the size gain's
  maximum (1.5 times).
- When it was nearly still, the object was held within 0.5-1.5 deg of the
  centre. A hand moving at normal speed was followed about 0.3-0.4 s behind.

### Object A detection

| Recording | Colour range | Ball found (frames in view) | False detections |
|---|---|---|---|
| First video: wall, ball ~0.3 m away | Default | 252 / 268 (94%) | 0 in 1,354 frames without it |
| Desk session: daylight, moving camera | Calibrated, local leniency | 412 / 464 (89%) | 0 in 942 |
| Near-to-far take: 0.3–2.0 m, dim room, 15 fps | Calibrated near and far, local leniency | 436 / 541 (81%) | 0 in 83 with the ball out of view; 0 in 687 of other objects |

Most of the misses are of two kinds:
- a ball cut off by the frame edge;
- a near ball over-exposed to plain white, which no colour range can find.

### Object B detection

| Recording | Ball found (frames in view) | False detections | Notes |
|---|---|---|---|
| Live run with the C270 at 30 fps | 72% of 1,293 | 1 in 235 frames without the ball | ~79% near, middle and far (to arm's length); 58% close up; 61% during fast moves |
| First video: ball against the wall | 86% of 463 | 0 in 50 with the ball out of view | Near and middle distance |
| Near-to-far take | 43% of 329 | 0 in 32 with the ball out of view | Far ball at 1.2–2 m, 15 fps, motion blur |
| Desk session: ball on a white desk | 10% of 468 | **14 in 125** before the ball appears | The rim is faint, white against white; the false detections are on black cables |
| All recorded takes of the other objects | – | 5 in 3,528 | None in the empty-background takes |

The live run used the first settings. Both later changes (wider grouping and
a limited memory fallback) were made from what it showed; see
[Object B](#object-b-football-pattern-stress-ball). The recorded takes were
measured with the final settings.

### Object C detection

Measured with `python -m pantilt.tools.evaluate --object phone` on every
frame of every clip, with the final settings.

| Recording | Phone found (frames in view) | False detections | Notes |
|---|---|---|---|
| In the lab: turned through every view in front of the shelves and monitors | 87% of 436 (COCO model 73%) | 0 in 106 with it out of view | |
| First video: turned through every view against the wall, often at the frame edge | 96% of 677 (73%) | 0 in 40 | |
| Desk session: lying on a white desk among cables | 91% of 231 (80%) | – | |
| Dim room, 15 fps, looking down at a desk | 51% of 145 (12%) | 0 in 61 | |
| All clips of the other objects and of no object | – | 1,316 in 8,343 (12) | Mostly a hand holding a ball up near the face, and a laptop screen |

The COCO model's figures (in brackets) are with its dark-box check;
`python -m pantilt.tools.evaluate --object phone_coco --clips-of phone`.

### Speed and frame rate

| Item | Measured |
|---|---|
| Object A detection | about 1–2 ms per 640×480 frame |
| Object B detection | 4.4 ms median, 10 ms at the 95th percentile |
| Object C detection | 35 ms median, 44 ms at the 95th percentile (YOLO26n phone model at 480 on an M1 Pro CPU, OpenCV 4.14) |
| Camera frame rate | 30.1 fps in daylight; 15 fps in a dim room, where the C270 lengthens its exposure |
| Serial round trip (command to `OK`) | 4.0 ms median on the rig, none missed (10,833 commands); about 0.5 ms to the mock board |
| Tracker frame rate on the rig | 30 fps with the balls; 20-21 fps with the phone (its network takes 31-33 ms) |
| Rig delay (command to camera turning) | pan about 0.15 s, then a lag of about 0.16 s; tilt about 0.15 s, then 0.16-0.26 s (`python -m pantilt.tools.bag delay`, 9 Dec run) |

### How these were measured

- **Recorded takes:** each frame has an `in_view` label in the test dataset.
  The detector runs through the clip in order, as it would live, and every
  frame is counted. A false detection is a detection in a frame labelled
  out of view, or in a clip of another object or of no object.
  `python -m pantilt.tools.evaluate --object NAME` does this for any object
  (used for Object C). The labels say only whether the object is in view,
  not where, so the overlay on the clips was also checked by eye.
- **Live runs:** measured from a screen recording of the detection viewer,
  with the frames read in order. A frame counts as a detection when the
  viewer drew its green circle and did not show "NO TARGET".
- **Distances:** estimated from the ball's size in pixels, using the C270's
  estimated field of view.
- **Speed:** the detectors' own timing, as a median over each clip. The
  camera frame rate comes from the capture timestamps.
- **Rig runs:** every run's `frames.csv` holds each frame's detection,
  error, mode and commands. `python -m pantilt.tools.compare` splits the
  frames by the condition that was steering. The by-speed table was worked
  out from the same file: the object's speed is that of its angle in the
  world (the image error plus the camera's angle from the rig model), over
  7 frames. The detections were checked by eye on frames sampled from the
  run's video.

## Test dataset

Labelled recordings of each object, used to tune and test the detectors and
the tracker without the rig. Lighting changes how the objects look to the
camera, so the dataset is split into two sets, each in its own folder:

| Set | Folder | Lighting |
|---|---|---|
| In lab | [data/dataset/in_lab/](data/dataset/in_lab/) | The lab where the rig is demonstrated. |
| Out of lab | [data/dataset/out_of_lab/](data/dataset/out_of_lab/) | Other indoor lighting. |

The files in each set, every clip, and how to record new takes and rebuild
the clips: [docs/test-dataset.md](docs/test-dataset.md).

## Development and testing tools

There is one rig in the lab, so as much as possible is developed and tested
without it. Each tool takes `--help`.

| Tool | Command | Purpose |
|---|---|---|
| Mock board | `python -m pantilt.tools.mock_board` | Runs a fake PanTiltSerial board on a virtual serial port. It prints each command it receives with the servo angles the real firmware would set, and follows the firmware's rules: boot delay, banner, 32-character limit, `OK` with no newline. macOS and Linux only. |
| Rig check | `python -m pantilt.tools.rig_check [--port PORT]` | Runs the USAGE.md test sequence (centre, pan ±0.5, tilt ±0.5) on the rig or the mock board. It reports each `OK` and its round-trip time, and asks you to record which way each axis moves. `--list` shows the serial ports. |
| Rig step test | `python -m pantilt.tools.rig_steptest [--save] [--by-eye]` | Steps each axis and measures, with the rig's own camera, which way it turns, the degrees per command unit, the delay and the rise time. `--save` writes the result to `config/tuned.yaml`; `--by-eye` only asks which way each axis moved. |
| Tracker | `python -m pantilt.tools.track [--dry-run] [--source FILE]` | The live tracker ([Tracking with the rig](#tracking-with-the-rig)). With `--dry-run --source FILE` it runs the whole loop on a recorded video and logs the commands it would have sent, without the rig. `--ab 20` switches the prediction on and off every 20 s of armed time, and `--ab 15 --estimators all` rotates through the estimators. |
| Bag | `python -m pantilt.tools.bag info\|delay\|play [RUN]` | Looks into a recorded run (the newest by default): message rates and reply times (`info`); the rig's delay, lag and degrees per unit, fitted from how the background moves against the commands sent (`delay`); the video replayed with its commands (`play`). |
| Compare | `python -m pantilt.tools.compare [RUN ...]` | Splits a run's frames by what was steering (no prediction, or each estimator) and gives the centring error, share found, object speed, command reversals and jitter on a still object for each, with a plot (`comparison.png`). |
| Prediction evaluation | `python -m pantilt.tools.predict_eval RUN ...` | Replays recorded runs without the rig. It checks how well the prediction foresees the error 0.25 s ahead, and simulates the controller and rig following the object's recorded path, with the rig mismodelled on purpose and detections removed. |
| Estimator study | `python -m pantilt.tools.estimator_study RUN ...` | Runs every estimator inside the real predictor and controller on recorded runs, tuned on some runs and scored on a held-out one ([docs/estimators.md](docs/estimators.md)). |
| Detection viewer | `python -m pantilt.tools.detect [--object NAME] [--source FILE]` | Live detection from the C270 or a video, with the overlay, a debug view (`v`) and, for colour objects, HSV sliders with click-to-sample. Prints the detection rate and timing on exit. |
| Calibration | `python -m pantilt.tools.calibrate` | Fits the ping-pong ball's colour range to the current lighting, from a sample of the ball and one of the scene without it. |
| Evaluation | `python -m pantilt.tools.evaluate --object NAME [--set SET] [--csv FILE]` | Runs an object's detector over every clip of the test dataset and reports the share of in-view frames found, the false detections and the time per frame. |
| Recorder | `python -m pantilt.tools.record --set in_lab` | Records a labelled take of each object into the test dataset. |
| Dataset | `python -m pantilt.tools.dataset list\|check\|build\|refresh` | Lists, checks and rebuilds the dataset's clips, labels and contact sheets. |
| Environment | `./scripts/setup_env.sh` | Creates or updates `.venv` and runs the tests. |

The unit tests (`pytest`) cover all of these without hardware. The serial
client runs against the mock board over a virtual serial port, the detectors
run on synthetic scenes drawn from the recordings, and the dataset tools run
on generated videos. The tests themselves were checked by breaking the code
on purpose (mutation testing) and confirming that a test fails each time. [tests/README.md](tests/README.md) explains
what each test file checks.

How the tools were used, before and between rig sessions:

- **Detection:** every detection figure under [Performance](#performance)
  comes from the test dataset, through `evaluate` or the viewer. The phone
  network was chosen by running two networks over the same clips
  ([models/README.md](models/README.md)).
- **The rig's numbers:** the axis directions came from `rig_steptest`, and
  the delay and lag in `config/default.yaml` from `bag delay` on the first
  recorded rig runs (25 Nov).
- **The prediction:** the Kalman filter and its settings were chosen with
  `estimator_study` and `predict_eval` on four recorded runs, before it
  steered the real rig ([docs/estimators.md](docs/estimators.md)).
- **Fixes from the rig runs:** the 9 Dec run's log and video showed the
  tossed ball that was followed to the ceiling, the swinging at a high
  gain, and the phone's size gain. These led to the
  follow rule, the gain limit and no size gain for the phone.
- **The prediction's effect on the rig:** the 12 Dec run, made with
  `track --ab 20` and measured with `compare`
  ([Tracking on the rig](#tracking-on-the-rig)).


## Third-party libraries

| Library | Used for |
|---|---|
| NumPy | Array maths for images and filters |
| OpenCV (`opencv-contrib-python`) | Camera capture, image processing, drawing the overlay, and the CSRT tracker (in the contrib build only) |
| pySerial | Serial communication with the Arduino |
| PyYAML | Reading the configuration file |
| pytest | Unit tests |
| Phone model weights (kylehue on Ultralytics Platform, AGPL-3.0) | The phone detector's network: YOLO26n trained on phones; used unmodified as ONNX ([models/README.md](models/README.md)) |
| YOLO26s weights (Ultralytics, AGPL-3.0) | The first phone detector, trained on COCO, kept for comparison. The `ultralytics` package was used, outside the project, to export both networks |
| FFmpeg (optional, command line) | Cutting the test clips as H.264 |

## Use of AI assistance

This project was developed with help from an AI coding assistant (Claude Code).
Every prompt and the assistant's full reply are recorded in
[AI_PROMPT_LOG.md](AI_PROMPT_LOG.md).
