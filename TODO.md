# TODO

Deadline: **2026-12-12**. Submit the repository link, with a README that
gives the approach, the measured performance and how to run the project,
and a 5-minute video with a voice-over: an overview of the solution, and
the system working on the pan-tilt rig.

The marks are 25% each for approach (the methods for each object, justified
for a real-time system), implementation (including safety checks, such as
limiting commands and handling lost detections and serial errors),
performance (how well each object is kept centred, and the user interface,
judged from the demonstration and the reported measurements) and
documentation.

Merged: #1 to #13. In progress:

- #14 (`feature/three-objects`): tracking A, B and C in one run.
  `fix/rig-run-findings` builds on it with the fixes from the 9 Dec rig run,
  the rig results in the README, the tracking design, and the in-lab takes
  (merged from `data/in-lab-takes`).
- The strict stress-ball detector and a Kalman tracker, on
  `feature/stress-ball-strict-kalman`. The independent checks did not finish,
  so its numbers still need confirming before its PR.

## Against the brief

Where the project stands on each requirement of the brief. "On a branch"
means built but not merged yet.

| Grade | Requirement | State |
|---|---|---|
| Pass | A git repository with more than one commit | Done |
| Pass | Detect Object A and show its position on screen | Done for the orange ping-pong ball (#2, #4) |
| Pass | Turn the position into pan and tilt commands in -1.0 to +1.0 | On a branch (`feature/control-loop`): `pantilt/control.py`. Axis signs measured on the rig: + pan turns left, + tilt turns up |
| Pass | Send the commands over serial, so that the camera moves in response to the object (it need not track well yet) | On a branch: `python -m pantilt.tools.track`. The rig followed the ball on 2026-11-25 |
| Pass | Show this in the video | Not started |
| Good | Keep Object A roughly centred while it is moved slowly | Done with the ping-pong ball on the rig: within 0.5-1.5 deg when nearly still; 4-6 deg median at 5-15 deg/s (README, Tracking on the rig) |
| Good | Detect and track Object B too, with a simple way to switch objects or tune the detection | Detection built (#5), but it gives many false detections in the lab. A stricter version is on a branch. The tracker switches A, B and C with `1`, `2`, `3` while running; `--tune` in the viewer works for the colour objects only |
| Good | Smoother tracking, not jumping straight to each new position: for example, filter the position and use P or PID control | On a branch: incremental P control with a deadband, speed limits and a gain that follows the object's size, and a Kalman prediction. The prediction is not tested on the rig yet |
| Good | Sensible serial: commands in range, no flooding, use of the `OK` | Done in `RigLink` (#1). On the rig every command got its `OK` (median 4 ms) |
| Good | Hold steady when the object is not detected | On a branch: the command freezes; an object that leaves fast at the edge is followed for up to 0.6 s first (`docs/estimators.md`) |
| Good | Overlay of the detection, the frame centre and the commands sent | On a branch: commands, mode, link, gain and the predicted aim point |
| Good | Centring error and frame rate, logged and reported in the README | Logged for every run on a branch (`data/logs/`). Not in the README yet |
| Good | Regular commits with clear messages, split into independent logical parts | Done so far |
| Excellent | Reliable, smooth tracking of A and B at normal hand speed, with little jitter or overshoot | Tracked on the rig (9 and 12 Dec): 6-10 deg median at hand speed with the prediction, about 0.3-0.4 s behind a moving hand. The stress ball locks onto the lab's robot arm at times |
| Excellent | A Kalman filter that smooths, bridges missed frames and compensates for delay, with its effect shown | On two branches: the stress ball's image tracker, and the control loop's prediction. The rig's delay is measured (0.20 s plus about 0.1 s of lag). The effect is shown on recordings; on the rig it is the test below |
| Excellent | Track Object C, not spherical: why it was chosen, how its shape affects detection and tracking, and why the method suits real time | Detector built: a YOLO26n trained on phones finds it in 88% of in-view frames of the recorded takes, in 35 ms a frame, and worked live on the C270. The README explains the choice. Tracking it on the rig is still to do |
| Excellent | A UI to tune parameters, switch objects and monitor the system while it runs | Partly: the tracker switches A, B and C, arms, stops, changes the gain and switches the prediction while running. The console is still to do |
| Excellent | Tools that check the system without the rig, from recorded video and logged commands, with evidence of use | Partly. Merged: the recorder, dataset tools, calibration and viewer. On a branch: every run is recorded with its commands and replies (`bag`), and tools measure the delay, replay runs and compare estimators on them. The stress ball's scoring script must be rebuilt |
| Excellent | Git branches for separate strands of work | Done: a branch and a PR for each feature |

The brief's rules: all code in Python (the console too), the firmware
unchanged, nothing added to the rig, and all sensing from the rig's camera.

## Next, in order

1. **Book rig time now:** there is one rig in the lab, and the National Day
   holiday falls around 2 December (check the campus calendar). Then
   **stress-ball branch:** check its numbers, test it live, and merge its PR.
2. **Rig test of the Kalman prediction** (see Tracking and control), then
   open the control loop's PR.
3. **Console:** switch between A, B and C while running, with Record, Tune,
   Learn (how each detector works) and Monitor.
4. **Object C:** track it on the rig, and settle its false detections
   (see Object C).
5. **Measurements on the rig,** for each object: centring error, frame
   rate and latency, and the Kalman filter on and off. Report them in the
   README.
6. **Housekeeping:** rebuild the scoring tool inside the repository.
7. **Documentation and the video** (below).

## Object A: orange ping-pong ball

The detector is done (#2), and so are calibration and local leniency (#4).
Out of the lab, a near-to-far take of the ping-pong ball was found in 80% of
the frames with the ball in view, from 0.3 m to 2.0 m, with no false
detections. The project tracks the ping-pong ball, the stress ball and the
phone; no tennis ball.

- [ ] **In-lab test** of the ping-pong ball, under the lab lighting. The
  in-lab set (A, B, C and N) was recorded on 2026-11-17.
  1. Done: the late and early Space marks are corrected and the set is
     committed.
  2. Measure the detection rate, false detections and distance range on the
     in-lab takes. Compare them with the out-of-lab results.
- [ ] **Recalibrate for each lighting,** and before each rig session. On
  2026-11-17 the local `config/tuned.yaml` found the ball in 84.3% of the
  in-view frames of the in-lab `A_ping_pong_ball_01` (58.7% with the
  defaults), but in 64.2% of the out-of-lab one (94.4% with the defaults),
  with no false detections. That file does not match the calibration log:
  saving with `s` in the viewer writes no log line.
- [ ] **Pan-tilt test** on the rig. This needs the control loop (below).
  1. Run `python -m pantilt.tools.rig_check`. Confirm each axis moves the
     way the tracker expects and every command gets `OK`.
  2. Track the ball while moving it slowly, then at normal hand speed. Check
     that it stays near the centre, and that the rig holds still when the
     ball is lost.
  3. Check that the tilt does not sag while the rig holds still. The
     firmware lets go of each servo 1 s after its last new position.
     `RigLink` can resend the target to take hold again (`keepalive_s`), or
     move it very slightly each time so the servos never let go
     (`hold_dither`). Check that neither makes the picture shake.
  4. Log the centring error, frame rate and latency for the README's
     Performance section.
- [ ] **Lighting for the demonstration:**
  - Light from 1.5–2 m away, or bounced off a wall or ceiling.
  - Check the camera runs at 30 fps. It dropped to 15 fps in a dim room.
  - Check that a near ball is not blown out to white.
  - Ask whether a room lamp is allowed. The brief bans extra hardware on the
    rig.
- [ ] **Ball cut off by the frame edge:** fit a circle to the visible arc.
  Now 85% of those frames are detected.

## Object B: football-pattern stress ball

- [x] Detector (#5): black patches on a round outline. Found in 72% of the
  frames in a live run with the C270.
- [ ] Fewer false detections on black cables over a white desk: 14 in the
  125 frames before the ball appears in `B_stress_ball_02`.
- [ ] In-lab test and pan-tilt test, as for Object A.

## Object C: phone in a black folio case

- [x] Detector: a YOLO26n trained on phones ("Phone"), at a 480 input,
  with hysteresis. Found in 88% of in-view frames of the recorded takes
  (87% in the lab) and 76% in a live test (MacBook camera); it worked well
  live on the C270 (2026-12-01). It replaced COCO's "cell phone" class
  (YOLO26s, 68%; 1-37% live), kept as `phone_coco`. A dark-rectangle
  (85:160) rule was tried first and rejected. It runs in 35 ms a frame.
- [x] In the README, explain why this object was chosen, how its shape
  affects detection and tracking (its outline changes as it turns), and why
  the method suits a real-time system.
- [ ] False detections: in 16% of the other objects' frames a hand holding a
  ball near the face, or a laptop screen, is taken for a phone. Decide
  whether to raise the scores (0.80 / 0.60: 3% false, 81% found), or add a
  check, once the tracker is tested with the phone.
- [ ] In-lab test and pan-tilt test with the C270 and the rig, as for
  Object A. Its in-lab take was recorded on 2026-11-17.
- [ ] Optional: fine-tune the phone model on frames of this phone in its
  case, with the hands holding the balls and the laptop as background, to
  cut its false detections.

## Tracking and control

All on `feature/control-loop` unless marked.

- [x] **Control loop:** incremental P control with a deadband, speed limits
  and a gain that follows the object's size, sent through `RigLink`, shown
  on the overlay and logged. Tracked the ping-pong ball on 2026-11-25.
- [x] **Rig calibration:** axis directions (`rig_steptest --by-eye`), and the
  delay and degrees per command unit from the recorded runs
  (`python -m pantilt.tools.bag delay`).
- [x] **Run recorder:** every run keeps its video, detections, commands and
  the board's replies on one clock (`pantilt/bag.py`).
- [x] **Kalman prediction** with a rig model, and nine estimators compared on
  the recordings (`docs/estimators.md`).
- [x] **Rig runs with all three objects** (9 and 12 Dec): an A/B run showed
  the prediction cutting the error by 20-30% at the same object speed
  (README, Tracking on the rig). Fixes from the 9 Dec run: follow a lost
  object only after 15 detections in a row, gain keys stop at 8, no size
  gain for the phone, and `compare` finds the newest run.
- [x] **CSRT lock and Object D** (`feature/csrt-lock`, 12 Dec): `l` (or
  `track --lock B`) lets an object's detector find it, then OpenCV's CSRT
  tracker alone follows it until the object's key is pressed again; `4`, or
  a box dragged with the mouse, follows anything. Measured on the dataset
  with `evaluate --lock` (docs/csrt-lock.md). Needs opencv-contrib-python.
- [ ] **Rig test of the CSRT lock** with the stress ball: lock only with the
  ball in view, or drag a box round it, because in the lab the stress-ball
  detector's false hits on the background get locked on and kept.
- [ ] **Rig test of the prediction.** Book about 50 minutes. Each run is
  recorded in `data/logs/`; say when it is done.
  1. Step test, twice: `python -m pantilt.tools.rig_steptest`, then with
     `--dither 0.002`. Aim at a still, detailed scene. It checks whether the
     servos letting go (after 1 s) explain the tilt step that did not move
     and the camera moving with no command, and it measures tilt's delay.
  2. A/B run of about 2 minutes: `python -m pantilt.tools.track --ab 20`.
     Repeat the same moves in each 20 s block: the ball still for 5 s, slow
     sweeps, normal hand speed, sudden stops, and one fast exit at the edge
     of the view.
  3. `python -m pantilt.tools.compare data/logs/<run>`: the table and
     `comparison.png`, with and without the prediction, for the README.
  4. The other estimators (six were within 0.5 deg of the Kalman filter on
     the recordings): `python -m pantilt.tools.track --ab 15 --estimators all`,
     two full rotations (about 4 minutes), the same moves in every block.
     Then `compare` gives one column per estimator. If one is clearly
     better, make it the default (`prediction.estimator`).
  5. `python -m pantilt.tools.bag delay`: if the rig's delay or degrees per
     unit differ from `config/default.yaml`, update them and rerun
     `python -m pantilt.tools.predict_eval` on the new runs.
  6. Watch for hunting or buzzing with the ball still. If it does, lower the
     gain with `-`, or switch the prediction off with `k`.
  7. Then the same for the stress ball and the phone.
- [x] **Kalman filter for the stress ball's detections** (on
  `feature/stress-ball-strict-kalman`): confirms, smooths and bridges missed
  frames in the image. Its numbers still need checking.
- [ ] **Console**, the brief's UI: switch between A, B and C while running,
  with Record, Tune, Learn (how each detector works) and Monitor.
- [ ] **Evaluation tool:** run a detector over the dataset clips and report
  the detection rate, false detections and timing.
- [x] **Replay and simulator tools** that use recorded video and logged
  commands: `bag play`, `bag delay`, `predict_eval`, `estimator_study` and
  `compare`. The brief also suggests a mock rig that plots the commands it
  receives; the mock board still does not plot them.

## Documentation and submission

- [x] README (#6): design and architecture, information flow, detection
  performance and how it was measured.
- [x] A lesson on how the detection viewer works (#9).
- [ ] README: carry the design and the information flow on through
  filtering and control to the serial commands, once they exist.
- [ ] README: justify the method for each object, the filter and the
  controller, for a real-time system.
- [ ] README: update Setup and Running for the tracker, the console and
  Object C.
- [ ] README: tracking performance for each object once the control loop
  runs on the rig (centring error, frame rate, latency, jitter and
  overshoot, slowly and at normal hand speed), and how each was measured.
- [ ] README: for every library and pre-trained model used, say why it is
  used, what it gives and why it fits.
- [ ] File and function descriptions, and comments, kept up to date.
- [ ] 5-minute video with a voice-over: an overview of the solution, then
  the system on the rig with each object.

## Housekeeping

- [x] Review and merge #1 to #7, with merge commits.
- [x] Review and merge #8: the out-of-lab takes from 2026-11-15 (sessions
  `165006`, `175221` and `181827`), with four takes' labels corrected.
- [x] Commit the original recordings (`data/recordings/`) and the screen
  recordings of live runs (`test_runs/`). Keep `config/tuned.yaml` out of
  git.
- [x] Commit the in-lab set of 2026-11-17 (`data/dataset/in_lab/`, with
  corrected labels), its calibration-log line (lighting filled in as
  `in_lab`) and that day's screen recording in `test_runs/`. The original
  recordings stay out of git: `B_stress_ball.avi` (198 MiB) is over
  GitHub's 100 MiB limit for a file.
- [ ] Make the recorder use `pantilt.camera`'s camera lookup instead of its
  own copy (#2 and #3 are now merged).
