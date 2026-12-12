# The CSRT lock and Object D

The tracker's detectors look for their object afresh in every frame: the
ping-pong ball by its colour, the stress ball by its black patches, the
phone with a neural network. The CSRT lock adds the other way of following
an object: find it once, then follow *that* object with a visual tracker
and stop looking for the object class at all.

Code: `pantilt/detection/csrt.py` (`CsrtLock`), keys and mouse in
`pantilt/tools/track.py`, measurement in `pantilt/tools/evaluate.py --lock`.

## What CSRT is

CSRT is OpenCV's implementation of the *Discriminative Correlation Filter
with Channel and Spatial Reliability* (Lukežič et al., CVPR 2017). It is
given a box once. It learns a correlation filter from what is inside the
box (histograms of edge directions, colour names and grey levels), with a
mask that leaves out the background in the box's corners. In each new frame
it searches near the object's last position, takes the place with the
strongest response as the object, and updates the filter a little so that
it keeps up as the object turns or the light changes.

It knows how the object looked, not what it is. That is its strength (it
follows anything, including objects no detector here knows) and its
weakness (it can slide onto the hand holding the object, or onto the
background, and still report a match).

## Using it

| Key or option | What it does |
|---|---|
| `l` | CSRT lock on or off for the current object (A, B or C). With it on, the object's detector runs until it has found the object on 3 frames in a row, in about the same place; then CSRT alone follows it. |
| `1` `2` `3` | As before, switch object. The key of the object already in use drops its lock, and its detector looks again. Use it when the lock is on the wrong thing. |
| `4` | Object D: anything. The screen says "CSRT: drag a box". |
| drag a box with the mouse | At any time, on any object: switch to Object D and follow what is in the box. |
| `track --lock B` | Start with the lock on for B (any of `ABC`). |

The top right of the window shows the lock's state: `CSRT: finding it`
(the detector is looking), `CSRT LOCKED`, `CSRT LOST` (no clear match in
this frame) or `CSRT: drag a box`. A CSRT box is drawn as a rectangle, where
the ball detectors draw a circle.

Each frame's lock state is in the run log (`frames.csv`, column `lock`), and
`events.csv` records when the lock took hold and on which box.

CSRT is in `opencv-contrib-python`, not in plain `opencv-python`. The two
share the `cv2` folder, so replace one with the other:

    pip uninstall opencv-python
    pip install -r requirements.txt

`scripts/setup_env.sh` does this for an existing environment.

## How the lock works

1. **Finding the object.** The detector runs as usual and its detections
   steer the rig. Each detection that lies within the object's own size of
   the previous one adds to a count; a miss, or a jump to somewhere else,
   starts it again. At 3 (`lock.after_frames`, a tenth of a second) the lock
   takes the detection's box: the square round a ball's fitted circle, or
   the phone's box, at least 12 px each way and kept inside the frame.
2. **Following it.** CSRT is started on that box in that frame. From the
   next frame on the detector no longer runs. CSRT's box centre is the
   measurement that the Kalman prediction and the controller use, exactly
   as a detection would be.
3. **Losing it.** CSRT calls the object lost when its best match is not
   clear enough: its peak-to-sidelobe ratio is under `lock.psr_threshold`.
   The rig then coasts, follows or holds, as for a missed detection.
   OpenCV's CSRT never finds an object again after one such frame: it then
   searches round the point (-1, -1). So the lock keeps the last frame
   where CSRT was on the object and, after a miss, starts a new CSRT there,
   which looks for the object where it was last seen.
4. **Ending it.** Only the operator ends a lock: the object's key again, `l`,
   or another object.

The size-based gain uses the CSRT box as it uses a detection, for the balls.
The phone gets none, as before, and neither does Object D: a box drawn round
an unknown object says nothing about its distance.

### The threshold

`psr_threshold` decides how clear a match must be. It was chosen on the
stress-ball and ping-pong clips (`evaluate --lock`, own clips):

| Threshold | Stress ball: found | on the ball | reported with it out of view | Ping-pong: found | on the ball |
|---|---|---|---|---|---|
| 0.035 (OpenCV's default) | 98% | 51% | 2033 of 2137 frames | 100% | 74% |
| **0.08** | 91% | 65% | 1819 of 2137 | 72% | 74% |
| 0.15 | 29% | 97% | 1633 of 2137 | 44% | 99% |

"Found" is the share of frames with the object in view where the lock
reported it; "on the ball" is defined below.

The totals mix clips where the lock started on the ball with clips where it
started on a false detection (below). On the two stress-ball clips where it
started on the ball, 0.08 stopped CSRT reporting the background as the ball
after the ball had left (0 of 82 frames, down from 35) and found the ball as
often (100% and 88%, against 100% and 89%). At 0.15 it lost the ball in
most frames.

## Measured on the dataset

`python -m pantilt.tools.evaluate --object NAME --lock` runs the lock over
every clip of the test dataset (both sets: 17 clips, 10,039 frames), as the
tracker would live: the detector finds the object, then CSRT alone follows
it to the end of the clip. The lock is reset at the start of each clip.

The labels say only whether the object is in view, not where it is, and a
CSRT box is never "missing" in the way a detection is. So a second copy of
the detector runs alongside as a check. **On object** is the share of the
frames CSRT followed, where the check also found the object, in which
CSRT's centre was on it: inside the check's circle (at least 8 px) or inside
its box. **False** counts reports with the object out of view in its own
clips, and reports in the other objects' clips.

| Object | | Found | False, own clips | False, other clips | On object | Time per frame (median) |
|---|---|---|---|---|---|---|
| A ping-pong ball | detector | 75% | 0 of 516 | 3 of 6,724 | | 1.1 ms |
| | **lock** | 72% | 309 of 516 | 3 of 6,724 | 74% | 1.2 ms |
| B stress ball | detector | 53% | 1,566 of 2,137 | 1,648 of 5,940 | | 12.9 ms |
| | **lock** | 91% | 1,819 of 2,137 | 2,235 of 5,940 | 65% | 9.1 ms |
| C phone | detector | 88% | 0 of 207 | 1,316 of 8,343 | | 45.9 ms |
| | **lock** | 96% | 41 of 207 | 4,208 of 8,343 | 73% | 18.9 ms |

On object, clip by clip:

| Object | in_lab 01 | out_of_lab 01 | 02 | 03 | 04 |
|---|---|---|---|---|---|
| A ping-pong ball | 96% | 62% | 7% | 85% | 87% |
| B stress ball | 30% | 98% | 0% | 96% | |
| C phone | 19% | 95% | 96% | 78% | |

The times were measured with three evaluations running at once, so compare
them within the table only. With the lock, the detector stops running once
CSRT has taken over. CSRT's own time grows with the box: about 2 ms a frame
on a 16 px box, 13.5 ms on a 120 px stress ball, and about 25 ms on the
phone.

The stress ball's 0% and 30% are locks that started on the wrong thing
(the low ping-pong and phone clips are CSRT sliding off the object). In
`B_stress_ball_02` (out of lab) the stress-ball detector fired on black
cables before the ball came, and in the lab clip it fires on the background
in 1,552 of the 1,930 frames without the ball, so the lock took one of
those before the ball came (at 0.2 s and 1.7 s) and kept it. Waiting for
more detections in a row did not help: at 10 and at 30 the in-lab clip
still locked on to the background, because those false detections are
steady. Replaying that clip in the tracker, pressing `2` before the ball
appeared locked on to the background again 0.1 s later.

## What this means

* **Stress ball (B):** worth using, with care. Where the lock started on
  the ball, it was found in 100% and 88% of the frames with it in view
  (the detector alone: 86% and 43%) and CSRT stayed on it in 98% and 96%.
  But the detector's false detections are locked on to just as readily.
  Turn the lock on (or press `2`) only while holding the ball in front of
  the camera, or drag a box round the ball (Object D), which skips the
  detector altogether. If `CSRT LOCKED` is on the wrong thing, press `2`
  with the ball in view.
* **Phone (C):** found more often (96% against 88%) and at under half the
  time per frame, since the network stops running. CSRT stayed on it out of
  the lab (95%, 96%, 78%) but slid off it in the lab clip (19%).
* **Ping-pong ball (A):** not worth it. Its detector is already better
  (75% found, with 3 false detections in all the other clips); CSRT loses
  the small, fast ball or slides onto the hand holding it.
* **Anything else (D):** drag a box. It is also the safest way to start on
  the stress ball in the lab.
* **When the object leaves:** CSRT either lets go (the rig holds) or
  settles on the background where the object was (the rig centres on that
  patch and stays there). On the stress-ball clips where it locked on the
  ball it let go every time; on the ping-pong ball's lab clip it never did.
  Press the object's key to look again.

## Not done yet

- A rig run with the lock. Everything above is from the recorded clips,
  where the camera did not move by itself.
- The lock could re-check its object now and then with the detector, and
  let go if they disagree. The operator does that job for now, as asked.
