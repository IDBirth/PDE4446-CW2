# Test dataset

Labelled recordings of each object, used to tune and test the detectors and
the tracker without the rig. The [README](../README.md#test-dataset) gives the
two sets; this page describes their files, every clip, and how to record,
check and rebuild them.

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
in them is a false one. The manifest records each original recording's
SHA-256. The out-of-lab recordings are committed in
`data/recordings/out_of_lab/`; the in-lab ones are not (one is 198 MB, over
GitHub's 100 MB limit for a file), but their clips are.

## Out-of-lab set

| Clip | Object | Length | Covers |
|---|---|---|---|
| `A_ping_pong_ball_01` | A | 9.4 s | Ball entering and leaving at the edges, rising to the top edge with the palm and fist in view, then 0.5 s of empty wall |
| `B_stress_ball_01` | B | 17.1 s | Ball near and far, partly above the top edge, and a fast exit with motion blur. Before the ball appears, the top of a head shows at the edge |
| `N_no_object_01` | none | 3.7 s | Empty wall with a head moving at the edge |
| `C_phone_01` | C | 23.9 s | Front, back, landscape and edge-on views, often cut off by the edge. Auto-exposure swings while the phone fills the frame |
| `A_ping_pong_ball_02` | A | 15.5 s | Ball on the desk among cables while the handheld camera moves. In this daylight it reads pale (hue 13), close to skin |
| `B_stress_ball_02` | B | 19.8 s | The camera pans over the desk for 4 s before the ball appears in the hand, then the ball on the desk among cables. The ping-pong ball shows briefly in the background |
| `C_phone_02` | C | 7.7 s | Phone placed on the desk, then lying still beside a laptop |
| `N_no_object_02` | none | 4.8 s | Desk with cables and a laptop |
| `A_ping_pong_ball_03` | A | 41.6 s | Near to far: over-exposed close to the camera, and 1.2–2 m away |
| `B_stress_ball_03` | B | 24.1 s | Near the top edge, far (1.2–2 m), then close and over-exposed with the hand |
| `C_phone_03` | C | 13.7 s | Phone held and turned; a head leaves at the edge before it appears |
| `N_no_object_03` | none | 8.0 s | Wall with a head at the edge and an arm moving through |
| `A_ping_pong_ball_04` | A | 31.5 s | Close and over-exposed, then at arm's length and beyond; leaves the view four times |

The clips come from four sessions, all recorded on 2026-11-15 with the C270:

| Clips | Recorded | Scene |
|---|---|---|
| `_01` | One 54 s video (1080×720, 30 fps), cut into clips | Grey wall, camera held still, objects close: the ping-pong ball is about 100 px across, roughly 0.3 m away |
| `_02` | Recording tool, 30 fps | White desk with black cables in daylight, handheld camera |
| `_03` | Recording tool, 15 fps (a dim room) | Grey wall beside a staircase, camera fixed, objects moved from near to about 2 m |
| `A_ping_pong_ball_04` | Recording tool, 20 fps on average | The same wall and camera position as `_03` |

In four takes the Space marks were missing or early, so the in-view labels
were corrected after recording. Comments in the manifest record how each
was found. The set's clips, labels and contact sheets total 32 MB.

## In-lab set

Recorded on 2026-11-17 with the recording tool, at 30 fps, under the lab
lighting in front of the lab's shelves and monitors.

| Clip | Object | Length | Covers |
|---|---|---|---|
| `A_ping_pong_ball_01` | A | 43.8 s | Ball held and moved in front of the shelves; in view for the first 1,005 frames, then closed in the hand |
| `B_stress_ball_01` | B | 87.6 s | Ball in view only in frames 348–377 and 1942–2613 (702 frames). In between, a robot car with coloured jumper wires is worked on in front of the camera, and a person walks past in the background: a hard test of false detections |
| `C_phone_01` | C | 18.0 s | Front, back, edge-on and landscape views in front of the shelves and monitors; in view in frames 42–54 and 103–525 |
| `N_no_object_01` | none | 18.5 s | The lab background with hands in view |

The Space marks were off in the A, B and C takes, so their in-view labels
were corrected frame by frame; the manifest's comments say how. The set's
clips, labels and contact sheets total 43 MB.

## Recording new takes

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
labels and contact sheet. Check the contact sheets: in the first sessions
some Space marks were missed or about 1 s early. If a mark is wrong, correct
`object_frames` in the manifest and run
`python -m pantilt.tools.dataset refresh --set in_lab`. Then commit
`data/dataset/in_lab/`. The recordings in `data/recordings/in_lab/` stay out
of git.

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

## Checking and rebuilding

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
