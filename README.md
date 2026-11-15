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
