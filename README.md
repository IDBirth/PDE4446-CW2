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
- Camera: Logitech C270 HD webcam, mounted on the rig, connected over USB. On
  a MacBook the built-in camera is device 0 and the C270 is usually device 1,
  so the tools find the C270 by name instead of opening device 0. On macOS,
  the app you run them from (Terminal or VS Code) needs camera access: System
  Settings > Privacy & Security > Camera.
- No other sensors or hardware are used.

## Repository layout

| Path | Contents |
|---|---|
| `pantilt/` | The Python package: camera, detection, filtering, control, serial link, UI |
| `tests/` | Unit tests (`pytest`) |
| `firmware/PanTiltSerial/` | The provided firmware and its protocol guide, kept for reference only |
| `data/dataset/` | Labelled test clips of each object, in two sets by lighting: `in_lab/` and `out_of_lab/` ([details](#test-dataset)) |
| `data/recordings/` | The original recordings the clips are cut from (large, not in git) |
| `scripts/setup_env.sh` | Creates the Python environment |
| `tests/README.md` | What each test file and testing tool checks |
| `AI_PROMPT_LOG.md` | Record of every prompt given to the AI assistant and its full reply |

## Setup

Requires Python 3.10 or newer. FFmpeg is optional (`brew install ffmpeg`):
it makes smaller test clips and lets the tools find the C270 by name on macOS.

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

_To be completed._

## Design and architecture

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
| `--camera 1` | Use this camera instead of finding the C270 by name |
| `--no-preview` | No window: press Enter in the terminal |

The tool measures the camera's real frame rate before it starts and warns if
it is low: in dim light the C270 lengthens its exposure, which lowers the
frame rate. In daylight indoors it delivered 29.9 fps.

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

_To be completed._

## Third-party libraries

| Library | Used for |
|---|---|
| NumPy | Array maths for images and filters |
| OpenCV (`opencv-python`) | Camera capture, image processing, drawing the overlay |
| pySerial | Serial communication with the Arduino |
| PyYAML | Reading the configuration file |
| pytest | Unit tests |
| FFmpeg (optional, command line) | Cutting the test clips as H.264, and finding the C270 by name on macOS |

## Use of AI assistance

This project was developed with help from an AI coding assistant (Claude Code).
Every prompt and the assistant's full reply are recorded in
[AI_PROMPT_LOG.md](AI_PROMPT_LOG.md).
