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
