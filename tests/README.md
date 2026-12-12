# Tests

The tests run without the rig or the camera, in a few seconds:

```bash
source .venv/bin/activate
pytest                          # everything
pytest tests/test_record.py     # one file
pytest -k skin                  # tests whose name contains "skin"
pytest -v                       # list every test by name
```

What stands in for the hardware:

- **Rig:** the serial tests talk to a mock PanTiltSerial board over a virtual
  serial port (macOS and Linux).
- **Camera:** the camera tests read video files.
- **Detector input:** the detector tests draw synthetic images with a ball of
  known position and size.
- **Clips and recordings:** the dataset and recording tests use videos whose
  frames carry their own frame number as a bar code, so a test can tell
  exactly which frames ended up in a clip.

Passing tests only matter if they would fail on a bug. Each change was checked
by breaking the code on purpose and confirming that a test fails. For example:
cutting one frame too many, letting skin through the colour range, or
ignoring the out-of-view marks. The pull request descriptions list these
checks.

## Test files

### Serial link to the rig

| File | What it checks |
|---|---|
| `test_protocol.py` | <ul><li>Commands are written as `"<pan> <tilt>\n"` with three decimals.</li><li>Values are clamped to -1..1, never written as `-0.000`, and NaN or infinity is refused.</li><li>The longest command fits the firmware's 32-character limit.</li><li>A copy of the firmware's parser accepts and rejects the same lines the Arduino does.</li></ul> |
| `test_mock_board.py` | The mock board behaves like the firmware:<ul><li>`OK` with no newline</li><li>CR, LF and CRLF line endings</li><li>no reply to an invalid line</li><li>over-long lines dropped (exactly 32 characters accepted)</li><li>input during the boot delay ignored</li><li>a silent board for timeout tests</li><li>the firmware's command-to-servo-angle mapping</li></ul> |
| `test_serial_link.py` | `RigLink` against the mock board:<ul><li>the start-up banner is discarded and every command is acknowledged</li><li>only the newest target is sent, at a capped rate (no flooding)</li><li>keepalive and hold dither</li><li>a missing `OK` is counted without stalling, and a late `OK` is not credited to the next command</li><li>home is sent on close</li><li>the link reconnects after a serial error</li><li>`DryRunLink` writes its CSV</li></ul> |

### Camera, geometry and configuration

| File | What it checks |
|---|---|
| `test_camera.py` | <ul><li>The video-file source: frames in order, real-time pacing, looping, a missing file.</li><li>Camera selection: `auto` finds the C270 by name and gives OpenCV's number for it. OpenCV numbers cameras by unique ID, not in ffmpeg's order, so the C270 is camera 0 on the development MacBook. It falls back to camera 0 when no C270 is found.</li></ul>The live webcam needs hardware, so it is checked with the tools below. |
| `test_geometry.py` | The pinhole camera model:<ul><li>no error at the image centre</li><li>right and up are positive</li><li>the frame edges sit at half the field of view, and the normalised error is ±1 there</li><li>the focal length</li><li>the angle is not linear in pixels</li></ul> |
| `test_config.py` | <ul><li>`config/default.yaml` loads.</li><li>Unknown keys are rejected, so a typo fails loudly instead of being ignored.</li><li>`tuned.yaml` overrides the defaults.</li><li>Saving one object's tuning keeps the others.</li></ul> |
| `test_overlay.py` | <ul><li>The overlay draws on a copy of the frame, and works with no detection.</li><li>The mask inset keeps the frame size.</li><li>The FPS meter converges.</li></ul> |

### Object A detection

| File | What it checks |
|---|---|
| `test_colour_detector.py` | For both colour profiles:<ul><li>the ball's centre and size are found</li><li>no ball gives no detection</li><li>the printed logo and highlight do not split the ball</li><li>a bar of the same colour is rejected, and specks are ignored</li><li>the larger of two balls is chosen</li><li>a ball partly out of frame is still found</li><li>detection runs well inside one frame's time</li></ul>For the ping-pong ball only:<ul><li>a small, distant ball is found</li><li>a hand holding the ball is never detected, in six skin colours. Three were measured from the recording (plain skin, highlights, shadows between the fingers), and each guards one of the three HSV floors.</li><li>skin-coloured and red clutter is ignored</li><li>hue ranges can wrap for red</li><li>click-to-sample gives a range that covers the ball and excludes skin</li></ul> |
| `scenes.py` | Helpers, not tests. They draw the synthetic scenes (background with clutter, shaded ball, hand) and hold the measured ball and skin colours. |
| `conftest.py` | Shared fixture: the synthetic background. |

### Object C detection

| File | What it checks |
|---|---|
| `test_yolo_detector.py` | With a scripted fake network:<ul><li>the letterbox keeps the aspect ratio and pads with grey</li><li>boxes map back to frame pixels, from YOLO26's end-to-end output and from older models' raw output (with NMS removing duplicates)</li><li>the network gets RGB scaled to 0–1</li><li>other classes are ignored, and boxes are clipped to the frame</li><li>hysteresis: a new phone needs 0.40; near the last one 0.15 is enough, for exactly `keep_frames` frames after the latest detection; a weak box far away is not taken, and `reset` forgets the lock</li><li>bad settings and a missing model file fail with a clear message</li></ul>A model trained on its own classes ("Phone") uses its names, and the `phone` profile uses that model without the dark check. With both real models (the phone model and the COCO one): the phone is found on the desk in a recorded frame, and nothing on the empty wall. |

### The CSRT lock and Object D

| File | What it checks |
|---|---|
| `test_csrt_lock.py` | On a synthetic scene (a chequered square moving over a shaded background):<ul><li>without a detector the lock waits for a box, then CSRT follows the square to within 3 px</li><li>with a detector it locks on after `after_frames` detections of the same object in a row (a miss, or a jump to something else, starts the count again), and from then on the detector no longer runs</li><li>when the square goes, CSRT reports it lost, and finds it again when it comes back near where it went (OpenCV's own CSRT never does)</li><li>`reset` drops the lock and looks again</li><li>boxes are kept in the frame and made at least 12 px; a ball locks on the square round its circle</li><li>the size cue comes from the detector, and a drawn box has none</li><li>the settings in `config/default.yaml`, and bad ones refused</li></ul>In the tracker: `l` locks and unlocks the current object, the object's key again drops the lock, `4` and a dragged box switch to Object D, the lock state is logged on every frame and the moment it takes hold in `events.csv`, and without opencv-contrib-python the keys say how to install it. `evaluate --lock` counts whether CSRT stays on the object. |

### Test dataset and recording

| File | What it checks |
|---|---|
| `test_dataset.py` | <ul><li>The manifest format: 17 kinds of mistake are rejected.</li><li>Cutting with FFmpeg and with OpenCV is frame-accurate.</li><li>Clip sizes are right, and the contact sheet has the right layout and in-view bars.</li><li>Labels: frame times, or capture times when there is a timestamps file, measured from the clip's first frame.</li><li>Adding to a manifest keeps its comments, and bad entries are rejected without changing the file.</li><li>Take numbers continue from the highest existing one.</li><li>The dataset command:<ul><li>`build`, `check`, `refresh` and `list` work</li><li>a recording with the wrong SHA-256 is refused</li><li>labels left out of date by a manifest edit are caught</li></ul></li></ul> |
| `test_dataset_files.py` | The committed dataset itself:<ul><li>both sets' manifests are valid</li><li>clip names match their objects</li><li>the out-of-lab set has objects A, B, C and a no-object clip</li><li>every clip and label file matches its manifest (frame count, size, in-view column)</li><li>every clip has a contact sheet</li></ul> |
| `test_record.py` | The recording tool:<ul><li>Enter, the countdown and the Space marks</li><li>Esc discards only the take in progress</li><li>`--duration`, and the same object twice</li><li>Space marks become the clip's in-view ranges</li><li>the C270 gets OpenCV's camera number, not ffmpeg's</li><li>unique session folders</li><li>an end-to-end run with a bar-coded video as the camera: no frame is lost or repeated between camera and built clip, countdown frames are not recorded, capture times and labels are written, and take numbers continue across sessions</li></ul> |
| `test_evaluate.py` | The evaluation tool:<ul><li>found and false detections are counted against the labels, and another object's clip counts every detection as false</li><li>the detector's memory is reset before each clip</li><li>a clip with more frames than labels is an error</li><li>the totals and the CSV</li><li>the command reads the real phone clips to the end, with the in-view labels at the clips' own frame offsets</li><li>`--clips-of` scores a variant profile on another object's clips</li><li>the CSV has the `--lock` check's columns</li></ul> |
| `videos.py` | Helpers, not tests. They write and read the bar-coded videos. |

## Testing tools

Some things need the real camera or rig, so they are checked with
command-line tools rather than unit tests. Each tool takes `--help`.

| Command | What it does |
|---|---|
| `python -m pantilt.tools.mock_board` | Runs a fake PanTiltSerial board on a virtual serial port and prints each command it receives, with the servo angles the firmware would set. Use it to try the serial side without the rig. |
| `python -m pantilt.tools.rig_check` | Runs the USAGE.md test sequence (centre, pan ±0.5, tilt ±0.5) on the rig or the mock board. It reports each `OK` and its round-trip time, and asks you which way each axis moved. |
| `python -m pantilt.tools.detect` | Shows live detection from the C270 with the overlay. `--tune` adds HSV sliders and click-to-sample, and `--source clip.mp4` runs on a recorded clip. On exit it prints the detection rate and timing. |
| `python -m pantilt.tools.record --set in_lab` | Records a labelled take of each object into the dataset (see the README's Test dataset section). |
| `python -m pantilt.tools.evaluate --object phone` | Runs an object's detector over every clip of the test dataset and reports the share of in-view frames found, the false detections and the time per frame. |
| `python -m pantilt.tools.dataset check` | Lists, checks and rebuilds the dataset's clips, labels and contact sheets. |
