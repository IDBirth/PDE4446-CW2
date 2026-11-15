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
| A | Tennis ball | _to be completed_ |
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
| `tests/` | Unit tests (`pytest`) |
| `firmware/PanTiltSerial/` | The provided firmware and its protocol guide, kept for reference only |
| `data/dataset/` | Recorded test clips of each object, their manifest and contact sheets ([details](#test-dataset)) |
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

_To be completed._

## Design and architecture

_To be completed: the flow of information from camera capture through
detection, filtering and control to the serial commands sent to the rig._

## Performance

_To be completed: centring error, frame rate and latency for each object, and
how each was measured._

## Test dataset

Recorded footage of each object, used to tune and test detection without the
rig. [data/dataset/manifest.yaml](data/dataset/manifest.yaml) describes it. For
each clip it gives the source frames the clip was cut from, the frames where
the object is in view, and events worth testing on their own, such as the
object touching the frame edge.

| Clip | Object | Length | Covers |
|---|---|---|---|
| `A_ping_pong_ball_01` | A | 9.4 s | Ball entering and leaving at the edges, rising to the top edge with the palm and fist in view, then 0.5 s of empty wall |
| `B_stress_ball_01` | B | 17.1 s | Ball near and far, partly above the top edge, and a fast exit with motion blur. Before the ball appears, the top of a head shows at the edge |
| `N_no_object_01` | none | 3.7 s | Empty wall with a head moving at the edge, so every detection is a false one |
| `C_phone_01` | C | 23.9 s | Front, back, landscape and edge-on views, often cut off by the edge. Auto-exposure swings while the phone fills the frame |

The clips come from one 54 s recording (1080×720, 30 fps) made on 2026-11-15
with the Logitech C270. The camera was held still while each object was moved
by hand in front of a grey wall. The clips are scaled to 640 px wide, the
tracker's working width, and re-encoded as H.264 without audio. The clips and
contact sheets total 3.3 MB. The original recording is kept out of git in
`data/recordings/`, and the manifest records its SHA-256.

Each clip has a contact sheet in [data/dataset/sheets/](data/dataset/sheets/),
with a thumbnail every 0.5 s labelled with the time in the clip and the source
frame number. The bar under each thumbnail is green when the manifest says the
object is in view, so the manifest's ranges can be checked by eye.

```bash
python -m pantilt.tools.dataset list -v    # clips, object ranges and events
python -m pantilt.tools.dataset check      # do the clips match the manifest?
python -m pantilt.tools.dataset build      # re-cut the clips from data/recordings/
```

`build` checks the recording's SHA-256 before cutting, so a clip can only be
rebuilt from the file it was first cut from. It uses FFmpeg if it is
installed. Otherwise it falls back to OpenCV, which needs no extra install but
writes larger files. Both select frames by number, and the tests confirm that
the cut is frame-accurate.

To add a recording:

1. Copy it into `data/recordings/`.
2. Add it under `sources:` in the manifest, with its SHA-256
   (`shasum -a 256 FILE`).
3. Add its clips. The next take of an object is `_02`.
4. Run `build`.

**Limits of this recording:** the objects are close to the camera, and there
is only one lighting condition. The ping-pong ball is about 100 px across,
roughly 0.3 m away. Recordings at 1–2 m and under the lab lighting are still
needed.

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
| FFmpeg (optional, command line) | Cutting the test clips as H.264 (`pantilt.tools.dataset build`) |

## Use of AI assistance

This project was developed with help from an AI coding assistant (Claude Code).
Every prompt and the assistant's full reply are recorded in
[AI_PROMPT_LOG.md](AI_PROMPT_LOG.md).
