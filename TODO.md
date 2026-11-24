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

Merged: #1 to #9. In progress:

- The strict stress-ball detector and a Kalman tracker, on
  `feature/stress-ball-strict-kalman`. The independent checks did not finish,
  so its numbers still need confirming before its PR.
- A plan for the console and the tracking logic, waiting for approval.
  Nothing is built until then.

## Against the brief

Where the project stands on each requirement of the brief. "On a branch"
means built but not merged yet.

| Grade | Requirement | State |
|---|---|---|
| Pass | A git repository with more than one commit | Done |
| Pass | Detect Object A and show its position on screen | Done for the orange ping-pong ball (#2, #4). **The assessment uses a tennis ball, which is not tested yet** |
| Pass | Turn the position into pan and tilt commands in -1.0 to +1.0 | Not started. `pantilt/geometry.py` already gives the pixel and angle error |
| Pass | Send the commands over serial, so that the camera moves in response to the object (it need not track well yet) | The serial link is done (#1), but nothing drives it from the camera yet |
| Pass | Show this in the video | Not started |
| Good | Keep Object A roughly centred while it is moved slowly | Needs the control loop and the tennis ball |
| Good | Detect and track Object B too, with a simple way to switch objects or tune the detection | Detection built (#5), but it gives many false detections in the lab. A stricter version is on a branch. `--object` picks the object at start; `--tune` works for the colour objects only. Tracking needs the control loop |
| Good | Smoother tracking, not jumping straight to each new position: for example, filter the position and use P or PID control | The Kalman filter is on a branch. The controller is not started |
| Good | Sensible serial: commands in range, no flooding, use of the `OK` | Done in `RigLink` (#1). Tested on the mock board, not on the rig yet |
| Good | Hold steady when the object is not detected | Needs the control loop |
| Good | Overlay of the detection, the frame centre and the commands sent | Detection and centre done. The commands need the control loop |
| Good | Centring error and frame rate, logged and reported in the README | Needs runs on the rig. Detection times are in the README |
| Good | Regular commits with clear messages, split into independent logical parts | Done so far |
| Excellent | Reliable, smooth tracking of A and B at normal hand speed, with little jitter or overshoot | Needs the control loop and the tennis ball, then tuning |
| Excellent | A Kalman filter that smooths, bridges missed frames and compensates for delay, with its effect shown | On a branch, for the stress ball only, with a tool that measures the effect. Delay compensation needs the rig's latency, which is not measured yet |
| Excellent | Track Object C, not spherical: why it was chosen, how its shape affects detection and tracking, and why the method suits real time | Object chosen and takes recorded. The detector is not started |
| Excellent | A UI to tune parameters, switch objects and monitor the system while it runs | Being planned |
| Excellent | Tools that check the system without the rig, from recorded video and logged commands, with evidence of use | Partly. The recorder, dataset tools, calibration and viewer are merged. The scoring and simulated-pan scripts were never committed and must be rebuilt. Logged commands need the control loop |
| Excellent | Git branches for separate strands of work | Done: a branch and a PR for each feature |

The brief's rules: all code in Python (the console too), the firmware
unchanged, nothing added to the rig, and all sensing from the rig's camera.

## Next, in order

1. **Book rig time now:** there is one rig in the lab, and the National Day
   holiday falls around 2 December (check the campus calendar). Then
   **stress-ball branch:** check its numbers, test it live, and merge its PR.
2. **Control loop**, once the plan is approved. It is the last code the
   pass level needs (the tennis ball and the video are still to do):
   - turn the object's position into rig commands, with a controller;
   - hold steady when the object is lost;
   - show the commands on the overlay, and log them;
   - measure which way each axis moves, and how many degrees one command
     step is;
   - a simulator, to test all of this without the rig.
3. **Tennis ball:** get one, then calibrate, record in-lab takes and measure.
4. **Console:** switch between A, B and C while running, with Record, Tune,
   Learn (how each detector works) and Monitor.
5. **Object C** detector, with the reasoning for the approach.
6. **Measurements on the rig,** for each object: centring error, frame
   rate and latency, and the Kalman filter on and off. Report them in the
   README.
7. **Housekeeping:** commit the in-lab takes, and rebuild the scoring
   tool inside the repository.
8. **Documentation and the video** (below).

## Object A: tennis ball

The brief's Object A is a tennis ball, and it allows similar objects during
development, so the detector was developed with an orange ping-pong ball.
The detector is done (#2), and so are calibration and local leniency (#4).
Out of the lab, a near-to-far take of the ping-pong ball was found in 80% of
the frames with the ball in view, from 0.3 m to 2.0 m, with no false
detections.

- [ ] **Tennis ball:** get one, and test it as the ping-pong ball was tested.
  1. Let the recorder and the dataset take a tennis ball as Object A. Now
     they map `A` to `ping_pong_ball` (`OBJECT_LETTERS` in
     `pantilt/dataset.py`).
  2. Calibrate with `python -m pantilt.tools.calibrate --object tennis_ball
     --lighting in_lab`. Move the ball from close to the camera out to arm's
     length during the first step.
  3. Record in-lab takes with `python -m pantilt.tools.record --set in_lab`.
     Press Space when the ball leaves the view and again when it comes back.
  4. Check the labels, then measure the detection rate, false detections and
     distance range.
- [ ] **In-lab test** of the ping-pong ball, under the lab lighting. The
  in-lab set (A, B, C and N) was recorded on 2026-11-17.
  1. Check the contact sheets and correct any late or early Space marks,
     then commit the set (see Housekeeping).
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

- [ ] Detector. Test YOLO's "cell phone" class first: closed in its case,
  the phone looks like a wallet. It must run in real time alongside the
  tracker.
- [ ] In the README, explain why this object was chosen, how its shape
  affects detection and tracking (its outline changes as it turns), and why
  the method suits a real-time system.
- [ ] In-lab test and pan-tilt test, as for Object A. Its in-lab take was
  recorded on 2026-11-17.

## Tracking and control

- [ ] **Control loop:** turn the pixel error into pan and tilt commands
  (incremental, with a deadband and a step limit), sent through `RigLink`.
  The overlay shows the commands. This is the last code the pass level needs.
  Hold steady when the object is lost, and log every command sent.
- [ ] **Rig calibration:** axis directions, pixels per command unit, and
  response time.
- [ ] **Kalman filter:** smooth the position, bridge missed frames and
  compensate for delay. Show its effect.
- [ ] **Console**, the brief's UI: switch between A, B and C while running,
  with Record, Tune, Learn (how each detector works) and Monitor.
- [ ] **Evaluation tool:** run a detector over the dataset clips and report
  the detection rate, false detections and timing.
- [ ] **Replay and simulator tools** that use recorded video and logged
  commands, with evidence of use. The brief suggests a mock rig that plots
  the commands it receives; the mock board does not plot them yet.

## Documentation and submission

- [x] README (#6): design and architecture, information flow, detection
  performance and how it was measured.
- [x] A lesson on how the detection viewer works (#9).
- [ ] README: carry the design and the information flow on through
  filtering and control to the serial commands, once they exist.
- [ ] README: justify the method for each object (with the tennis ball as
  Object A), the filter and the controller, for a real-time system.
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
- [ ] Commit the in-lab set of 2026-11-17 (`data/dataset/in_lab/` and
  `data/recordings/in_lab/`), its calibration-log line and that day's screen
  recording in `test_runs/`. `B_stress_ball.avi` (198 MiB) is over GitHub's
  100 MiB limit for a file, so it needs Git LFS, a smaller encoding, or to
  stay out of git. The calibration line's lighting column is empty.
- [ ] Make the recorder use `pantilt.camera`'s camera lookup instead of its
  own copy (#2 and #3 are now merged).
