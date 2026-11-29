# TODO

Deadline: **2026-12-12**. Submit the repository link and a 5-minute video.

Merged: #1 to #8.

## Object A: orange ping-pong ball

The detector is done (#2), and so are calibration and local leniency (#4).
Out of lab, a near-to-far take was found in 80% of the frames with the ball
in view, from 0.3 m to 2.0 m, with no false detections.

- [ ] **In-lab test**, under the lab lighting:
  1. Calibrate with `python -m pantilt.tools.calibrate --lighting in_lab`.
     Move the ball from close to the camera out to arm's length during the
     first step.
  2. Record the in-lab set with `python -m pantilt.tools.record --set in_lab`
     (A, B, C, then N). Press Space when the ball leaves the view and again
     when it comes back.
  3. Check the contact sheets, correct any late or early Space marks, and
     commit `data/dataset/in_lab/` and `data/recordings/in_lab/`.
  4. Measure the detection rate, false detections and distance range on the
     in-lab takes. Compare them with the out-of-lab results.
- [ ] **Pan-tilt test** on the rig. This needs the control loop (below).
  1. Run `python -m pantilt.tools.rig_check`. Confirm each axis moves the
     way the tracker expects and every command gets `OK`.
  2. Track the ball while moving it slowly, then at normal hand speed. Check
     that it stays near the centre, and that the rig holds still when the
     ball is lost.
  3. Log the centring error, frame rate and latency for the README's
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
  (87% in the lab) and 76% in a live test (MacBook camera). It replaced
  COCO's "cell phone" class (YOLO26s, 68%; 1-37% live), kept as
  `phone_coco`. A dark-rectangle (85:160) rule was tried first and rejected.
- [x] In the README, justify choosing a non-spherical object.
- [ ] False detections: in 16% of the other objects' frames a hand holding a
  ball near the face, or a laptop screen, is taken for a phone. Decide
  whether to raise the scores (0.80 / 0.60: 3% false, 81% found), or add a
  check, once the tracker is tested with the phone.
- [ ] Live in-lab test with the C270 and the pan-tilt rig, as for Object A.
- [ ] Optional: fine-tune the phone model on frames of this phone in its
  case, with the hands holding the balls and the laptop as background, to
  cut its false detections.

## Tracking and control

- [ ] **Control loop:** turn the pixel error into pan and tilt commands
  (incremental, with a deadband and a step limit), sent through `RigLink`.
  The overlay shows the commands. This completes the pass level end to end.
- [ ] **Rig calibration:** axis directions, pixels per command unit, and
  response time.
- [ ] **Kalman filter:** smooth the position, bridge missed frames and
  compensate for delay. Show its effect.
- [ ] **UI** to tune, switch objects and monitor.
- [ ] **Evaluation tool:** run a detector over the dataset clips and report
  the detection rate, false detections and timing.
- [ ] **Replay and simulator tools** that use recorded video and logged
  commands, with evidence of use.

## Documentation and submission

- [x] README (#6): design and architecture, information flow, detection
  performance and how it was measured.
- [ ] README: tracking performance (centring error, latency) once the
  control loop runs on the rig.
- [ ] File and function descriptions, and comments, kept up to date.
- [ ] 5-minute video.

## Housekeeping

- [x] Review and merge #1 to #7, with merge commits.
- [x] Review and merge #8: the out-of-lab takes from 2026-11-15 (sessions
  `165006`, `175221` and `181827`), with four takes' labels corrected.
- [x] Commit the original recordings (`data/recordings/`) and the screen
  recordings of live runs (`test_runs/`). Keep `config/tuned.yaml` out of
  git.
- [ ] Make the recorder use `pantilt.camera`'s camera lookup instead of its
  own copy (#2 and #3 are now merged).
