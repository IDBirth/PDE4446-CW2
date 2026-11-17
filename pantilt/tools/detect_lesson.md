# Lesson: how the detection viewer works (detect.py)

[detect.py](detect.py) shows what a detector finds in each frame, from the webcam or from a recorded video, with the tracking overlay drawn on top. It never sends commands to the rig, so you can use it to check detection and, with `--tune`, to adjust and save the colour settings.

## Try it first

From the repository root, with the `.venv` activated, run the viewer on a recorded clip. No camera is needed:

```bash
python -m pantilt.tools.detect --source data/dataset/out_of_lab/clips/A_ping_pong_ball_01.mp4 --loop
```

The terminal prints `Source: 640x426 at 30 FPS. Object: A: orange ping-pong ball. Press q to quit.` and a window called **Detection** opens. Look for:

- a white cross at the centre of the frame: where the tracker will try to keep the ball;
- a green circle round the ball, a red dot at its centre and a yellow line from the cross to the dot;
- text at the top left: the object's name, its position, its error from the centre in pixels and degrees, the FPS (frames per second) and the detection time;
- `NO TARGET` in red when nothing is detected, and grey boxes round any other *blobs* (patches of the right colour) that passed the checks.

Click the window so it has the keyboard, then try `space` (pause: `PAUSED` appears), `m` (a small *mask* in the corner: a black-and-white picture where white marks the pixels of the right colour), `v` (the mask full size) and `q` (quit). After `q` the terminal prints a one-line summary. `--loop` restarts the clip at its end, so the window stays open until you quit.

`config/tuned.yaml` holds your latest calibration (17 November, made just before the in-lab recordings), and the viewer always loads it on top of `config/default.yaml`. With the file as it is at the time of writing, the ball is found in 43.6% of this clip's frames; with `default.yaml` alone, in 89.7%. So many `NO TARGET` frames here are expected.

**Which settings the numbers use.** So that anyone gets the same results, every detection result in this lesson was measured with `default.yaml` alone (`load_config(tuned_path=None)`), unless it says otherwise. With your `tuned.yaml`, several come out differently; the differences are noted where they matter. To compare in the viewer, move the file aside for a moment (`mv config/tuned.yaml ~/tuned-off.yaml`), and put it back before you run the tracker (`mv ~/tuned-off.yaml config/tuned.yaml`).

### Warning: `s` overwrites your calibration

With `--tune`, pressing `s` writes the object's whole current profile, all 18 fields, into `config/tuned.yaml` at once, with no confirmation ([config.py:56](../config.py#L56)). This replaces whatever the calibration tool saved for that object, and nothing is added to `data/calibration/calibrations.csv`, so the log no longer matches the file. From then on that entry overrides every `default.yaml` setting for the object. If `config/tuned.yaml` does not exist yet, `s` creates it; to undo, delete the file. Otherwise copy the file before a tuning session, and copy it back if you change your mind:

```bash
cp config/tuned.yaml ~/tuned-backup.yaml     # before
cp ~/tuned-backup.yaml config/tuned.yaml     # to undo a save
```

## The big picture

```text
command line: --source --object --tune --loop --fast
config/default.yaml, then config/tuned.yaml on top (load_config)
        v
argparse  ->  make_detector  ->  profile + detector (sharing one profile)
        v
open_source  ->  frame source (webcam or video file)
CameraModel(frame size from the source, field of view from the config)
windows: "Detection" (plus "Tuning" sliders and the mouse, with --tune)
        v
+--------------------- one pass per frame shown ---------------------+
| 1 read    frame = source.read()              skipped while paused  |
| 2 tune    click-to-sample, read_sliders()    only with --tune      |
| 3 detect  result = detector.detect(frame.image)                    |
| 4 count   frames, found, detect_ms           skipped while paused  |
| 5 draw    draw_overlay, mask_inset, sampler.draw                   |
| 6 show    cv2.imshow: hand the picture to the window               |
| 7 keys    cv2.waitKey(1): update the window, handle clicks and     |
|           sliders, then read a key: q or Esc, m, v, space, s       |
+--------------------------------------------------------------------+
        |  q or Esc, end of video, no camera frame, or an error
        v
finally: source.close() and cv2.destroyAllWindows()
summary line (only after a normal exit, and only if a frame was counted)
```

| Piece | Names | Comes from |
|---|---|---|
| Settings | `load_config`, `CameraConfig`, `ColourProfile`, `save_tuned_object` | [config.py](../config.py) |
| Choosing and building a detector | `DETECTORS`, `make_detector` | [`detection/__init__.py`](../detection/__init__.py) |
| The detectors | `ColourBlobDetector`, `PatternBallDetector` | [colour.py](../detection/colour.py), [pattern.py](../detection/pattern.py) |
| Sampled pixels to a colour range | `suggest_hsv_range` | [colour.py](../detection/colour.py) |
| What a detector returns | `Detection`, `DetectionResult` | [base.py](../detection/base.py) |
| Frames | `open_source`, `WebcamSource`, `VideoFileSource`, `Frame` | [camera.py](../camera.py) |
| Pixels to degrees | `CameraModel` | [geometry.py](../geometry.py) |
| Frame rate | `FpsMeter` | [metrics.py](../metrics.py) |
| Drawing | `draw_overlay`, `mask_inset` | [overlay.py](../overlay.py) |
| Windows, sliders, mouse, keys | `namedWindow`, `createTrackbar`, `setMouseCallback`, `imshow`, `waitKey` | OpenCV (`cv2`) |

Seven of these names never appear in detect.py's code: `ColourBlobDetector`, `PatternBallDetector`, `Detection`, `DetectionResult`, `WebcamSource`, `VideoFileSource` and `Frame`. They reach it through `make_detector`, `detector.detect` and `open_source`. (The `"Detection"` in the file is the window's name.)

## Two ideas you need first

### HSV, and why the detector thresholds in it

OpenCV holds an image as a NumPy array indexed `[row, column]`, that is `[y, x]`. A colour image has a third axis of three *channels*, in *BGR* order (blue, green, red), so its `shape` is `(height, width, 3)` and its `ndim` (number of axes) is 3. A black-and-white mask holds one number per pixel: its `shape` is `(height, width)` and its `ndim` is 2. This lesson writes sizes as width x height (640 x 426) and shapes as (426, 640, 3). The detector converts each pixel's BGR to *HSV*:

- **Hue** (H): which colour it is, as an angle round the colour wheel (red 0 degrees, yellow 60, green 120, blue 240). Each number in an 8-bit image is one byte, 0 to 255, which cannot hold 0-359, so OpenCV stores half the angle, 0-179. This ball's yellow-orange, about 36 degrees, is stored as about 18. That is why the `H` sliders stop at 179 while `S` and `V` go to 255.
- **Saturation** (S): how strong the colour is, from 0 (grey) to 255.
- **Value** (V): how bright it is, from 0 (black) to 255.

*Thresholding* means keeping the pixels whose H, S and V all lie between `hsv_low` and `hsv_high`. The result is a *mask*: a black-and-white image where white means "in range". HSV is used because, in the words of [colour.py:22](../detection/colour.py#L22), "Hue separates the colour from brightness, so shading on the ball matters less than it would in RGB." The hand is the main risk: [default.yaml:29](../../config/default.yaml#L29) records the ball at H 17-20, S 84-139, V 164-227 and skin at H 6-18, S 26-99, V 66-165, so hue removes most skin and the S and V floors remove the skin highlights that reach the ball's hue. Hue goes round in a circle, so `H low` greater than `H high` is allowed: it means a range that wraps past 179 back to 0, which red needs ([colour.py:112](../detection/colour.py#L112)).

### How OpenCV's window loop works: imshow only draws when waitKey runs

OpenCV's window functions are called *HighGUI*. `cv2.imshow` only hands a picture to the window. Its own documentation says it "should be followed by a call to cv::waitKey or cv::pollKey to perform GUI housekeeping tasks that are necessary to actually show the given image and make the window respond to mouse and keyboard events". The window is drawn, and keys, mouse clicks and slider moves are handled, only inside `waitKey`. That explains several things in detect.py:

- The loop calls `waitKey(1)` on every pass, even while paused, or the window would stop updating and responding.
- The click handler, `Sampler.on_mouse` ([Sampler](#sampler-click-or-drag-lines-95-127)), runs during `waitKey`. The loop acts on the click at the start of the next pass, through `take()`.
- `waitKey` only works when an OpenCV window is active, so a key typed into the terminal is not seen. Click the image window first.

## Walk through main()

The file defines its `--tune` helpers first and `main()` last. This part reads the top of the file and then `main()`, which every run uses; [Live tuning](#live-tuning---tune) comes back to the helpers.

### The docstring and imports (lines 1-42)

The docstring at the top ([detect.py:1](detect.py#L1)) is the tool's manual: usage lines, keys and the click-to-sample steps. Its first line is reused as the `--help` description through `__doc__.splitlines()[0]` ([detect.py:148](detect.py#L148)). `from __future__ import annotations` ([detect.py:26](detect.py#L26)) makes Python keep type hints such as `tuple[int, int] | None` as plain text instead of evaluating them. Apart from `argparse` (the options) and `statistics` (the summary's median) from the standard library, the other imports are the pieces in the table above.

Importing the file only defines names. Lines 26-140 hold imports, constants, functions and a class, and `main()` runs only from the last two lines, `if __name__ == "__main__": raise SystemExit(main())` ([detect.py:250](detect.py#L250)). That test is true only when the file is run as a program (`python -m pantilt.tools.detect`). So a script can import `Sampler` or `sample_hsv` and try them without opening anything, which is what the exercises below do. `main()` returns 0, and `raise SystemExit(...)` makes that the program's exit status.

`WINDOW = "Detection"` and `TUNING = "Tuning"` ([detect.py:41](detect.py#L41)) are window names. OpenCV identifies a window by its name, so every call that refers to one window (`namedWindow`, `createTrackbar`, `getTrackbarPos`, `setTrackbarPos`, `setMouseCallback`, `imshow`) passes one of these two constants; `waitKey` and `destroyAllWindows` take no name.

### main(): the options (lines 143-158)

```python
    config = load_config()
    objects = [name for name, obj in config["objects"].items()
               if obj.get("detector", "colour") in DETECTORS]

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", help="webcam index, 'auto' (finds the C270) or a video "
                                         "file (default: from config)")
    parser.add_argument("--object", default=objects[0], choices=objects,
                        help="object to detect")
```

`main()` ([detect.py:143](detect.py#L143)) starts with `load_config()`, which reads `config/default.yaml` and merges `config/tuned.yaml` over it when that file exists. *argparse* is Python's standard module for reading command-line options. The `--object` choices are the objects in the YAML whose `detector` (default `colour`) this code knows, in file order, and the first, `ping_pong_ball`, is the default. An object that names an unknown detector is left out, so asking for it gives a clean argparse error instead of a crash later. `--tune`, `--loop` and `--fast` are on/off flags. `parser.parse_args(argv)` reads the real command line when `argv` is `None`, so a script can call `main([...])` with its own list.

### main(): detector, source and camera model (lines 160-174)

```python
    cam_cfg = CameraConfig.from_dict(config["camera"])
    profile, detector = make_detector(config["objects"][args.object])
    if args.tune and not isinstance(profile, ColourProfile):
        parser.error(f"--tune is for colour objects; {args.object} uses the "
                     f"{profile.detector} detector")

    source = open_source(args.source if args.source is not None else cam_cfg.source,
                         cam_cfg.width, cam_cfg.height, cam_cfg.fps,
                         realtime=not args.fast, loop=args.loop)
    camera = CameraModel(source.width, source.height, cam_cfg.hfov_deg, cam_cfg.vfov_deg)
```

- `make_detector` reads the object's `detector:` key and returns a profile plus a detector built from it. The detector keeps a reference to that same profile object, which is what makes live tuning work ([one shared profile](#live-tuning-one-shared-profile-object)).
- The sliders only fit colour objects, so `--tune` with the stress ball stops here with `error: --tune is for colour objects; stress_ball uses the pattern detector` and exit status 2, before any file, camera or window is opened.
- `open_source` opens a camera when the source is a whole number, a string of digits or `auto`, and a video file otherwise. Width, height and frame rate are only requests to a camera; `realtime` and `loop` only matter for files.
- The *camera model* ([geometry.py](../geometry.py)) converts pixel positions to angles. It takes the frame size from the source, not the config: a camera may pick a different size from the one asked for, and a file has its own (this clip is 640 x 426). Built from the config's 640 x 480, it would put the centre at y = 240 instead of 213 and call a centred ball 27 pixels and 2.01 degrees off. Only the *field of view*, the angle the camera sees from edge to edge (45.2 x 34.7 degrees in the config), comes from the config.
- Lines 170-174 print the start-up lines. Only a webcam source has a `name`, so the `Camera: ...` line appears for cameras only.

### main(): windows and state (lines 176-189)

`cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)` makes the Detection window take the image's own size, so a click position is also a pixel position in `frame.image`. With `--tune`, `create_sliders` opens the Tuning window ([the slider table](#the-slider-table-lines-44-92)) and `cv2.setMouseCallback(WINDOW, sampler.on_mouse)` sends the Detection window's mouse events to the Sampler. Then the state ([detect.py:183](detect.py#L183)):

```python
    fps = FpsMeter()
    show_mask = args.tune
    full_debug = False
    paused = False
    frame = None
    detect_ms: list[float] = []
    frames = found = 0
```

`fps` measures the loop's rate; `show_mask` (the `m` key) starts on with `--tune`; `full_debug` is the `v` key; `paused` is space; `frame` holds the current frame, which stays on screen while paused; `detect_ms`, `frames` and `found` feed the summary.

### main(): the loop (lines 191-238)

**Steps 1 and 2: read, then tune** ([detect.py:193](detect.py#L193)).

```python
            if not paused or frame is None:
                frame = source.read()
                if frame is None:
                    print("End of video." if not source.live else "No frame from camera.")
                    break
            if args.tune:
                selection = sampler.take()
                if selection is not None:
                    pixels = sample_hsv(frame.image, selection, profile)
                    if pixels is not None:
                        low, high = suggest_hsv_range(pixels)
                        set_hsv_sliders(low, high)
                        print(f"Sampled {pixels.shape[0] * pixels.shape[1]} px: "
                              f"HSV low {list(low)}, high {list(high)}")
                read_sliders(profile)
```

A new frame is read unless paused. On the first pass `frame` is `None`, so a frame is always read. `read()` returns `None` at the end of a file, or when a camera gives nothing for 1 second, and the loop stops. Step 2 runs only with `--tune`; [Live tuning](#live-tuning---tune) explains the helpers it calls. A finished click or drag is sampled and [`suggest_hsv_range`](../detection/colour.py#L46) turns the pixels into a range: the middle 90% of the hues plus 4 on each side, saturation and value floors at the 5th percentile minus 40 and minus 60, and both ceilings at 255. The six HSV sliders jump to it, then `read_sliders` copies all ten sliders into the profile. Because the order is set, then read, then detect, the detection on this same pass already uses the sampled range.

**Steps 3 and 4: detect, then count** ([detect.py:209](detect.py#L209)).

```python
            result = detector.detect(frame.image)
            if not paused:
                frames += 1
                found += result.best is not None
                detect_ms.append(result.elapsed_ms)
```

Detection runs on every pass, paused or not, but only new frames are counted. `found += result.best is not None` adds `True` (1) or `False` (0). `elapsed_ms` is timed inside the detector, so it leaves out reading, drawing and waiting.

**Steps 5 and 6: draw and show** ([detect.py:215](detect.py#L215)).

```python
            extra = ["PAUSED"] if paused else []
            base = frame.image
            if full_debug and result.mask is not None:
                base = (result.mask if result.mask.ndim == 3
                        else cv2.cvtColor(result.mask, cv2.COLOR_GRAY2BGR))
            view = draw_overlay(base, camera, result, title=profile.label,
                                fps=fps.tick(), extra_lines=extra)
            if show_mask and not full_debug and result.mask is not None:
                view = mask_inset(view, result.mask)
            sampler.draw(view)
            cv2.imshow(WINDOW, view)
```

`result.mask` is the detector's picture of what it saw. For a colour object it has one channel (`ndim == 2`): white where the colour is in range. For the stress ball it is already a colour picture (`ndim == 3`): the frame darkened, dark pixels blue, accepted patches red and rim points yellow ([pattern.py:300](../detection/pattern.py#L300)). With `v` the mask replaces the camera image as the background, and the corner inset is hidden. `draw_overlay` draws in colour, so a one-channel mask is first turned into a three-channel grey picture with `COLOR_GRAY2BGR`. `draw_overlay` and `mask_inset` draw on copies, so `frame.image` stays clean: a paused frame can be detected again and click-sampled without picking up the drawings. `fps.tick()` is called here, once per pass.

**Step 7: keys** ([detect.py:227](detect.py#L227)).

```python
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break
            if key == ord("m"):
                show_mask = not show_mask
            elif key == ord("v"):
                full_debug = not full_debug
            elif key == ord(" "):
                paused = not paused
            elif key == ord("s") and args.tune:
                path = save_tuned_object(args.object, profile.to_dict())
                print(f"Saved {args.object} to {path}")
```

`cv2.waitKey(1)` does two jobs. First, it is where OpenCV actually draws the window and handles mouse clicks and slider moves: `imshow` only handed the picture over, and `Sampler.on_mouse` runs inside this call ([How OpenCV's window loop works](#how-opencvs-window-loop-works-imshow-only-draws-when-waitkey-runs)). That is why it runs on every pass, even while paused. Second, it waits briefly (at least 1 ms) for a key and returns its code, or -1 if none was pressed. `& 0xFF` keeps only the lowest 8 bits. This is a common OpenCV habit, because the full key code depends on the window system (`cv2.waitKeyEx` returns it, and its documentation calls it "implementation specific"). Here `& 0xFF` also turns -1 into 255, which matches no key. `ord("q")` is 113 and 27 is Esc. Uppercase `Q` is 81, so it does not quit. `s` saves only with `--tune`, and then overwrites your calibration at once, with no confirmation ([warning](#warning-s-overwrites-your-calibration)); without `--tune` the key is silently ignored.

### main(): cleanup and summary (lines 239-247)

```python
    finally:
        source.close()
        cv2.destroyAllWindows()

    if frames:
        print(f"{frames} frames, object found in {100.0 * found / frames:.1f}%, "
              f"detection median {statistics.median(detect_ms):.2f} ms, "
              f"max {max(detect_ms):.2f} ms.")
    return 0
```

`try ... finally` makes the `finally` block run however the loop ends: `q`, Esc, end of video, no camera frame, an error, or Ctrl+C. So the camera is always released and the windows closed. The `try` starts only after the source and windows are open, so a failure while opening them is not covered. The summary runs only after a normal exit with at least one counted frame; `if frames:` also avoids dividing by zero. The *median* is the middle value of the sorted times, so one slow frame barely moves it. The *max* is usually the first frame: the first `detect()` in a process is slow, 8.0 to 8.8 ms in fresh test runs against a median of about 1.5 ms.

## Follow one frame

Here is frame 40 of `A_ping_pong_ball_01.mp4` going through one pass, played in real time without `--tune`. The numbers come from running `main()` headlessly (window functions replaced by stand-ins, the trick in Exercise 3) with `config/default.yaml` only. Your window may not match this trace: with the `tuned.yaml` at the time of writing, frame 40 gives a small 144-pixel blob at (404.3, 263.8), radius 10.0, inside the ball's outline near its upper right edge. A range fitted for the lab catches only part of the ball in this out-of-lab clip.

1. **Read.** `source.read()` sleeps until 40/30 = 1.333 s after the first frame, then returns a `Frame` with `index` 40, `t` 1.3333 s and an image array of shape (426, 640, 3): 426 rows of 640 pixels, 3 channels each.
2. **Tune.** Skipped: no `--tune`.
3. **Detect.** The colour detector returns `best` at (382.16, 301.23) with radius 47.76 px, confidence 0.714 (for this detector, the confidence is the blob's circularity), bounding box (337, 257, 95, 87) and an area of 5446 pixels. There is 1 candidate, and the mask is a one-channel array of shape (426, 640).
4. **Count.** `frames` becomes 41 (frames 0 to 40) and `found` 35, so a quit here would print `41 frames, object found in 85.4%, ...`.
5. **Draw.** The camera model turns the position into an error from the centre, then into angles. In a pinhole camera the *focal length* is the distance from the pinhole to the image; *fx* and *fy* give it in pixels, worked out from the field of view.

   ```text
   centre       (640 / 2, 426 / 2)            = (320.0, 213.0)
   pixel error  (382.16 - 320, 213 - 301.23)  = (+62.16, -88.23)   right of and below centre
   fx = 320 / tan(45.2 / 2 deg)               = 768.75 px
   fy = 213 / tan(34.7 / 2 deg)               = 681.77 px
   yaw   = atan(+62.16 / 768.75)              = +4.62 deg
   pitch = atan(-88.23 / 681.77)              = -7.37 deg
   ```

   The y error is `centre - y`, because image rows count downwards: a positive y error means above the centre ([geometry.py:10](../geometry.py#L10)). The degree figures for this clip are rough: the config's field of view is for the camera's 4:3 (640 x 480) picture, but this clip comes from its 16:9 1280 x 720 mode, cropped to 3:2 (1080 x 720) and scaled down to 640 x 426 ([manifest.yaml](../../data/dataset/out_of_lab/manifest.yaml#L23)). The pixel errors are exact. The text panel on this pass read:

   ```text
   A: orange ping-pong ball
   pos  (382.2, 301.2) px   conf 0.71
   err  x  +62.2 px  +4.6 deg   y  -88.2 px  -7.4 deg
   30.0 FPS   detect  1.5 ms
   ```

   The last line changes from run to run. In ten headless runs the first `detect()` took about 8 ms, well before frame 1 was due at 33.3 ms, so the meter's second reading was already close to 30 (28 to 35), and it read 29.9 to 30.9 at frame 40 ([The FPS moving average](#the-fps-moving-average)).
6. **Show.** `cv2.imshow("Detection", view)` hands the 640 x 426 picture to the window.
7. **Keys.** If no key is pressed, `waitKey(1)` returns -1, `& 0xFF` makes it 255, nothing matches, and the next pass reads frame 41.

## Live tuning (--tune)

### The slider table (lines 44-92)

A *trackbar* is OpenCV's name for a slider. It lives in a window, and its position is a whole number from 0 up to a maximum. All ten sliders are described by one table ([detect.py:44](detect.py#L44)):

```python
# (trackbar name, profile field, index into the HSV triple or None, maximum)
SLIDERS = [
    ("H low", "hsv_low", 0, 179),
    ("H high", "hsv_high", 0, 179),
    ("S low", "hsv_low", 1, 255),
    ("S high", "hsv_high", 1, 255),
    ("V low", "hsv_low", 2, 255),
    ("V high", "hsv_high", 2, 255),
    ("Min area", "min_area_px", None, 5000),
    ("Min circ %", "min_circularity", None, 100),
    ("Open iters", "open_iters", None, 5),
    ("Close iters", "close_iters", None, 5),
]
```

The *profile* holds the detector settings for one tracked object (a `ColourProfile`, [config.py:98](../config.py#L98)), for example `hsv_low = (15, 85, 120)`. Each row gives a slider's name, the profile field it sets, which of the three H, S, V numbers it is (index 0, 1 or 2) for an HSV field, and the slider's maximum.

The first six rows are the colour range (see [HSV](#hsv-and-why-the-detector-thresholds-in-it)). The other four are checks and clean-up. *Min area* is the smallest blob, in pixels, that counts. *Min circ %* is the lowest *circularity*: a roundness score, 4π × area / perimeter², which is 1.0 for a perfect circle. *Open iters* and *Close iters* set how strongly the mask is cleaned: opening removes small specks and closing fills small holes ([colour.py:24](../detection/colour.py#L24)).

Three functions read the table, and the slider's name links them:

- `create_sliders` ([detect.py:59](detect.py#L59)) opens the Tuning window and makes one trackbar per row, starting at the profile's current value. Circularity is a fraction (0.55) but a trackbar holds whole numbers, so it is shown as a percentage (55). `createTrackbar` needs a *callback*, a function OpenCV calls when the slider moves; `lambda _: None` is a function that does nothing, because the loop reads every slider itself on each pass.
- `read_sliders` ([detect.py:71](detect.py#L71)) copies the slider positions back into the profile. With `--tune` it runs on every pass of the loop.
- `set_hsv_sliders` ([detect.py:87](detect.py#L87)) moves only the six HSV sliders. Click-to-sample uses it.

```python
def read_sliders(profile: ColourProfile) -> None:
    """Copy the slider positions into the detector profile."""
    low, high = list(profile.hsv_low), list(profile.hsv_high)
    for name, field, idx, _ in SLIDERS:
        value = cv2.getTrackbarPos(name, TUNING)
        if field == "hsv_low":
            low[idx] = value
        elif field == "hsv_high":
            high[idx] = value
        elif field == "min_circularity":
            profile.min_circularity = value / 100.0
        else:
            setattr(profile, field, value)
    profile.hsv_low, profile.hsv_high = tuple(low), tuple(high)
```

The HSV triples are tuples, which cannot be changed in place, so `read_sliders` copies them into lists, fills in the slider values and stores them back as tuples. `setattr(profile, field, value)` sets the field whose name is in `field`. Because circularity goes through a whole-number slider, it comes back rounded to whole percent: 0.554 becomes 0.55 (Exercise 3). A new whole-number setting needs only a new row. A new fractional setting would also need a conversion like circularity's, because `int(value)` turns 0.5 into 0.

### Sampler: click or drag (lines 95-127)

`Sampler` ([detect.py:95](detect.py#L95)) turns mouse events into a selected box. With `--tune`, OpenCV calls its `on_mouse` method ([detect.py:105](detect.py#L105)) for every mouse event in the Detection window, during `waitKey`, with the event type and the mouse position in image pixels. The Sampler keeps three things: `start` (where the button went down), `current` (where the mouse is now) and `selection` (the finished box, as `x0, y0, x1, y1`).

```python
    def on_mouse(self, event, x, y, flags, param) -> None:
        if event == cv2.EVENT_LBUTTONDOWN:
            self.start = self.current = (x, y)
        elif event == cv2.EVENT_MOUSEMOVE and self.start:
            self.current = (x, y)
        elif event == cv2.EVENT_LBUTTONUP and self.start:
            x0, y0 = self.start
            if abs(x - x0) < 3 and abs(y - y0) < 3:            # a click, not a drag
                p = self.PATCH
                self.selection = (x - p, y - p, x + p + 1, y + p + 1)
            else:
                self.selection = (min(x, x0), min(y, y0), max(x, x0) + 1, max(y, y0) + 1)
            self.start = self.current = None
```

- **Click or drag.** If the mouse moved less than 3 pixels in both x and y between press and release, it is a click: the selection is an 11 x 11 patch (`PATCH = 5` pixels each side) centred on the *release* point. Otherwise it is a drag, and the selection is the box between the two corners, whichever way you dragged.
- **The `+ 1`.** It makes `x1` and `y1` *exclusive* (one past the last pixel), so `image[y0:y1, x0:x1]` takes exactly the box, including the pixel under the mouse. The rows (y) come first because an image is indexed `[row, column]`.
- **No clamping.** A click at (2, 3) gives (-3, -2, 8, 9), partly outside the image. `sample_hsv` deals with that.

`take()` ([detect.py:119](detect.py#L119)) hands a finished selection over once and then forgets it: `selection, self.selection = self.selection, None`. With `--tune`, the loop calls `take()` on every pass. If it kept returning the same selection, every pass would sample again and reset the HSV sliders, undoing any adjustment made after the click. `draw()` ([detect.py:124](detect.py#L124)) shows the box being dragged as a thin cyan rectangle.

### sample_hsv: from a box to HSV pixels (lines 130-140)

`sample_hsv` ([detect.py:130](detect.py#L130)) returns the HSV values of the pixels inside a selection, blurred the way the detector blurs them:

```python
    h, w = image.shape[:2]
    x0, y0, x1, y1 = selection
    x0, x1 = max(0, x0), min(w, x1)
    y0, y1 = max(0, y0), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        return None
    k = profile.blur_ksize | 1
    blurred = cv2.GaussianBlur(image, (k, k), 0) if profile.blur_ksize > 1 else image
    return cv2.cvtColor(blurred[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
```

1. **Clamp** the box to the image, and return `None` if nothing is left. Without the clamp, NumPy would read negative numbers as "count from the far end": `img[-2:9, -3:8]` on a 640 x 480 image is empty, and `cvtColor` then fails with an error.
2. **Blur like the detector.** A *Gaussian blur* replaces each pixel with a weighted average of its neighbours, which smooths out sensor noise. The detector blurs before it thresholds ([colour.py:185](../detection/colour.py#L185)), so the range should be fitted to blurred pixels too. `blur_ksize | 1` (a bitwise OR with 1) makes the *kernel size*, the width of the averaging window, an odd number, which `GaussianBlur` requires: 4 becomes 5 and 5 stays 5.
3. **Blur first, crop second**, as the detector blurs the whole frame. Blurring only the small crop would treat its edge as the image's edge, so any pixel within 2 pixels of it could come out different; only the inner 7 x 7 = 49 of a click patch's 121 pixels are sure to match.
4. **Convert** the crop from BGR to HSV (see [HSV](#hsv-and-why-the-detector-thresholds-in-it)).

### Live tuning: one shared profile object

`make_detector` builds the detector from the profile it returns, and the detector stores that very object (`self.profile = profile`, [colour.py:178](../detection/colour.py#L178)); `detector.profile is profile` is `True`. This works because Python assignment never copies an object: `self.profile = profile` gives the same `ColourProfile` a second name, so a change made through one name is seen through the other. Had `make_detector` built the detector from a copy, the sliders would change a profile that nothing reads. Each pass, `read_sliders(profile)` changes that object's fields just before `detector.detect(...)`, and the detector reads its settings from `self.profile` on every call. So a slider move takes effect on the next detection with nothing rebuilt (Exercise 3 shows it).

One exception: the hold search ([Detectors that remember](#detectors-that-remember-earlier-frames)) uses a wider range whose S and V floors never rise above 40 and 60 (`local_min_sat`, `local_min_val`), however high the `S low` and `V low` sliders go, and which also accepts any bright pixel (V 200 or more, S 8 or more). With `config/default.yaml` alone and the video paused on frame 55 of `A_ping_pong_ball_01`, raising `V low` to 250 left no in-range pixels, but the ball was still reported for 5 more calls before it was lost. (With the current `tuned.yaml` the hold search finds nothing on that frame, so the ball is lost at once.)

## Behaviour over time

### What pause really does

| On each pass | Normal | Paused |
|---|---|---|
| Read a new frame | yes | no: the same `frame` is reused |
| Click-to-sample and `read_sliders` (with `--tune`) | yes | yes |
| `detector.detect` | yes | yes, on the same image |
| Count `frames`, `found`, `detect_ms` | yes | no |
| Draw, `fps.tick()`, `imshow`, `waitKey` | yes | yes |

So the sliders can be tuned on a still image, and the summary counts each frame once. In a headless test of 30 frames, 300 paused passes and 60 more frames, the detector ran 390 times and the summary said `90 frames`. Three side effects:

- **The FPS number climbs.** Nothing waits for a frame any more, so the loop spins faster: a few hundred FPS in headless tests (about 340 with window stand-ins that do nothing, about 225 when the `waitKey` stand-in waits 1 ms). On screen it depends on how fast the window updates.
- **A real-time video races after you resume.** The video source does not know about the pause: detect.py simply stops calling `read()`, while the clock the source paces against keeps running ([next section](#real-time-pacing-of-videos-and---fast)). After a 1 s pause about 30 frames are already overdue, so they come back to back with no wait (33 of the next 40 in a headless run of `main()`, 30 when only reading the file), and the clip plays fast for a moment. No frame is skipped. A webcam, by contrast, keeps capturing during a pause, and you see the newest frame as soon as you resume.
- **The detection on a paused frame can still change**, because the detectors remember earlier calls ([Detectors that remember](#detectors-that-remember-earlier-frames)).

### Real-time pacing of videos, and --fast

A video file can be read much faster than it was recorded. With `realtime=True` (detect.py's default: it passes `realtime=not args.fast`, so `--fast` turns it off; `VideoFileSource` and `open_source` themselves default to `False`), `VideoFileSource.read()` holds each frame back until its moment comes ([camera.py:171](../camera.py#L171)). Frame number `i` belongs at `t = i / fps` seconds into the video. At the first read the source notes the clock time that matches the start of the video (`_start_wall`), and from then on each frame is due at `_start_wall + t`; `read()` sleeps only if the frame is early. Because every due time is measured from that one starting point, time spent processing is absorbed instead of added: with 10 ms of work per frame, 60 frames took 1.981 s, against 2.949 s for a plain `sleep(1/fps)` after each frame. Measured: 60 frames take 1.975 s in real time and 0.014 s with `--fast`, and `Frame.t` is the same either way. Pacing never skips a frame. If the loop is slower than the clip, the video plays in slow motion, where a live camera would skip frames instead. `--fast` and `--loop` have no effect on a camera.

### Reading only the newest camera frame

A camera delivers frames on its own clock, 30 a second, whether or not the loop is ready for them. Suppose the main loop read every frame itself and needed longer than 33 ms per pass: it would fall further behind with every frame. In a model with 50 ms of work per frame, such a loop was showing frames more than 3 s old after 10 s. So [`WebcamSource`](../camera.py#L72) reads the camera on a *background thread*: a second line of work in the same program, running alongside the main loop. The thread only reads frames, and puts each one in a single slot, replacing the one before ([camera.py:117](../camera.py#L117)). `read()` in the main loop takes the frame in the slot, so it always gets the newest one (never more than 16.7 ms old in the model). Frames it never saw are counted in `source.dropped`, which detect.py does not show. Because two threads use the slot, it is guarded by a `threading.Condition` ([camera.py:103](../camera.py#L103)). This acts as a lock, so only one thread touches the slot at a time, and it also lets `read()` sleep until the thread signals a new frame. If 1 s passes with no new frame, the loop ends with "No frame from camera." For a tracker, a fresh frame matters more than every frame.

### The FPS moving average

[`FpsMeter.tick()`](../metrics.py#L20) measures the time since its last call, turns it into a rate (1 / time), and moves the shown value 10% of the way towards it: `fps = 0.1 * instant + 0.9 * fps`. This is an *exponential moving average*. Unrolled, the shown value is 0.1 × the newest rate + 0.09 × the one before + 0.081 × the one before that, and so on. Each older reading counts 0.9 times as much as the next newer one, so old readings fade away smoothly instead of dropping out. One odd pass moves the number by only a tenth of the difference, so it does not jump about. The cost is lag. After a drop from 30 to 15 FPS, the reading goes 28.5, then 27.15, and so on. It is past half-way (22.2) after 7 passes and 90% of the way (16.5) after 22 passes, about 1.5 s at 15 FPS. The first call has nothing to measure from and returns 0.0, so the first frame shows ` 0.0 FPS`; the second call takes its rate as it is.

Because `tick()` runs once per pass, it measures the *loop*, not the camera, and an odd early value can stay visible for a while. In headless runs the first pass ended well before frame 1 was due, so the start was smooth ([Follow one frame](#follow-one-frame)). But if the first pass takes longer than 1/30 s, frame 1 is already due when it ends, so the second tick comes soon after the first: 12.4 ms later gives 80.6 FPS, and at a steady 30 FPS after that the meter still reads 49.6 at frame 10 and 30.8 at frame 40.

### Detectors that remember earlier frames

The colour detector uses two ranges. The **strict range** is the one on your sliders, `hsv_low` to `hsv_high`; it finds blobs anywhere in the frame. The **lenient range** ([colour.py:121](../detection/colour.py#L121)) is wider: its hue window is 8 wider on each side, its S and V floors are at most 40 and 60 (`local_min_sat` and `local_min_val` in the YAML; lower only if the sliders are lower), and any very bright pixel (V 200 or more) with a trace of colour also counts. It is used in only two places, both switched on by `local_leniency`, which the ping-pong ball's profile sets and the tennis ball's does not. Right next to a blob the strict range found, it adds the shaded or washed-out parts of the ball (**lenient growth**). And for 5 calls (`hold_frames`) after the strict range last found the ball, it is tried around the last position (the **hold search**).

Both detectors keep memory between calls. The colour detector keeps its last detection and a count of calls since the last detection found by the strict range (`_since_seed`), which limits the hold search. The pattern detector has a similar memory for 8 calls, and also keeps a random number generator for its circle fit, *RANSAC*, which tries random sets of rim points and keeps the circle most points agree on ([pattern.py:30](../detection/pattern.py#L30)). detect.py never calls `reset()`, so this memory carries over a pause and across a `--loop` restart. Each paused pass counts as a call:

- With `config/default.yaml` alone, paused on frame 188 of `A_ping_pong_ball_02`, which only the hold search found, eight repeats gave `Y Y Y Y - - - -`: the ball vanished from a still image. (With the current `tuned.yaml` that frame has no detection.)
- Paused on frame 105 of `B_stress_ball_02`, the circle moved on each pass, (456.3, 57.0) r 24.7, then (455.4, 56.9) r 25.0, then (456.4, 56.6) r 25.3, then nothing, because each call draws new random points.
- With `--loop`, the second pass of `B_stress_ball_01` differed from the first on 193 of its 513 frames.

## Things that can surprise you

| What you see | Why |
|---|---|
| `s` overwrote my calibration | See [the warning](#warning-s-overwrites-your-calibration). |
| `s` does nothing | It saves only with `--tune` ([detect.py:236](detect.py#L236)). |
| A click samples a slightly different picture from the one you clicked on | Without a pause, the click is handled on the next pass, after the next frame is read. On this clip the ball moves about 9 pixels a frame. Pause first ([why](#how-opencvs-window-loop-works-imshow-only-draws-when-waitkey-runs)). |
| `H low` is above `H high` after sampling something red | That is a range wrapping past 179, which is correct. Swapping the two sliders would select every other colour ([HSV](#hsv-and-why-the-detector-thresholds-in-it)). |
| With `--tune`, pressing `m` hides the mask | The inset starts on with `--tune` (`show_mask = args.tune`). `v` also hides it ([more](#main-windows-and-state-lines-176-189)). |
| The FPS reads 0.0 at the start and climbs while paused | It is the loop's rate, smoothed, not the camera's frame rate ([more](#the-fps-moving-average)). |
| The video races after you resume | The real-time clock kept running during the pause ([more](#what-pause-really-does)). |
| No summary after Ctrl+C | The `finally` block closes everything, but the summary only follows a normal exit ([more](#main-cleanup-and-summary-lines-239-247)). |
| The found percentage looks too good or too bad | It counts any detection, false or held ones included, out of every counted frame, including frames where the ball is out of view. It also depends on `config/tuned.yaml` ([more](#try-it-first)). |
| The ping-pong mask shows pixels outside the slider range | The mask is shown after clean-up: closing fills small holes, so a few pixels outside the range are white on almost every frame (267 of the 282 frames of `A_ping_pong_ball_01`, a median of 13 pixels). Large areas outside the range come from the lenient range (growth next to the ball, or the hold search): 5 of the 282 frames with `default.yaml` alone, 62 with the current `tuned.yaml` ([more](#detectors-that-remember-earlier-frames)). |
| `--source Auto` or `--source -1` fails with FileNotFoundError | Only a string of digits or the exact word `auto` means a camera; anything else is a file name ([camera.py:233](../camera.py#L233)). |

## Exercises

Exercises 1 to 5 run without a camera or a window. Run them from the repository root with the `.venv` activated.

**Exercise 1 (observe).** Run `python -m pantilt.tools.detect --help`. Which line of detect.py produces the sentence under the usage lines? Where do the three `--object` names come from, and why is `ping_pong_ball` the default? Does this command open a window?

<details><summary>Answer</summary>

The sentence is the docstring's first line, taken by `__doc__.splitlines()[0]` at [detect.py:148](detect.py#L148). The names are the objects in the merged config whose detector exists ([detect.py:145](detect.py#L145)), in YAML order, and the default is `objects[0]`; `default.yaml` lists `ping_pong_ball` first and says "The first object listed is the default." No window opens: `--help` exits inside `parse_args` (line 158), before `open_source` (line 166) and `namedWindow` (line 176).

</details>

**Exercise 2 (predict).** Predict the `Sampler` selection for: (a) a click at (100, 50); (b) a press at (100, 50) released at (103, 50); (c) a drag from (50, 60) to (10, 20); (d) a click at (2, 3). Then predict how many pixels `sample_hsv` takes from (d) on a 640 x 480 frame, and what it does with a box that is fully off the image. Run:

```bash
python - <<'EOF'
import cv2
import numpy as np
from pantilt.config import ColourProfile
from pantilt.tools.detect import Sampler, sample_hsv

DOWN, MOVE, UP = cv2.EVENT_LBUTTONDOWN, cv2.EVENT_MOUSEMOVE, cv2.EVENT_LBUTTONUP

def gesture(*events):
    s = Sampler()
    for ev, x, y in events:
        s.on_mouse(ev, x, y, 0, None)       # call the mouse handler directly
    return s.take(), s.take()               # take() twice

print("a", gesture((DOWN, 100, 50), (UP, 100, 50)))
print("b", gesture((DOWN, 100, 50), (MOVE, 103, 50), (UP, 103, 50)))
print("c", gesture((DOWN, 50, 60), (MOVE, 30, 40), (UP, 10, 20)))
print("d", gesture((DOWN, 2, 3), (UP, 2, 3)))
img = np.full((480, 640, 3), (40, 140, 230), np.uint8)   # a plain orange 640x480 frame
print("d sampled:", sample_hsv(img, (-3, -2, 8, 9), ColourProfile()).shape)
print("off the image:", sample_hsv(img, (700, 10, 710, 20), ColourProfile()))
print("d without the clamp:", img[-2:9, -3:8].shape)
EOF
```

<details><summary>Answer</summary>

```text
a ((95, 45, 106, 56), None)
b ((100, 50, 104, 51), None)
c ((10, 20, 51, 61), None)
d ((-3, -2, 8, 9), None)
d sampled: (9, 8, 3)
off the image: None
d without the clamp: (0, 0, 3)
```

(a) is the 11 x 11 patch. (b) moved 3 pixels, so it became a drag box only 4 x 1 pixels big. (c) gives the same corners whichever way you drag, with the `+ 1`. (d) reaches outside the image, because the Sampler does not clamp; `sample_hsv` cuts it to 8 x 9 = 72 pixels (shape (9, 8, 3): 9 rows of 8). The second `take()` is always `None`: a selection is handed over once. A box fully off the image gives `None`, which `main()` silently ignores. Without the clamp the slice would be empty, and `cvtColor` would raise an error.

</details>

**Exercise 3 (predict).** Profile values go to sliders and back. Predict what `min_circularity = 0.554` becomes, what the `H` sliders show for a red range from 171 to 8, and whether a detector built before the sliders moved sees the new range. detect.py calls OpenCV through the name `cv2` at the top of its module, and looks that name up each time one of its functions runs. The script replaces `detect.cv2` with a stand-in whose slider functions only read and write a dictionary, `bars`, which plays the part of the Tuning window. The real OpenCV functions are never called, so no window can open. The lesson's headless runs use the same trick.

```bash
python - <<'EOF'
import types
import pantilt.tools.detect as detect
from pantilt.config import ColourProfile
from pantilt.detection.colour import ColourBlobDetector

bars = {}   # slider name -> [position, maximum]: plays the part of the Tuning window

def create_trackbar(name, window, value, maximum, callback):
    bars[name] = [value, maximum]

def set_trackbar_pos(name, window, pos):
    bars[name][0] = pos

detect.cv2 = types.SimpleNamespace(
    WINDOW_NORMAL=0, namedWindow=lambda *args: None, createTrackbar=create_trackbar,
    getTrackbarPos=lambda name, window: bars[name][0], setTrackbarPos=set_trackbar_pos)

p = ColourProfile(hsv_low=(15, 85, 120), hsv_high=(25, 255, 255), min_area_px=60,
                  min_circularity=0.554, open_iters=1, close_iters=2)
detector = ColourBlobDetector(p)             # built once, as make_detector does
detect.create_sliders(p)
print({name: v[0] for name, v in bars.items()})
detect.read_sliders(p)
print("after read_sliders:", p.hsv_low, p.hsv_high, p.min_area_px, p.min_circularity)
detect.set_hsv_sliders((171, 160, 140), (8, 255, 255))      # a wrapped (red) range
detect.read_sliders(p)
print("wrapped range: H low slider", bars["H low"][0], "H high slider", bars["H high"][0],
      "->", p.hsv_low, p.hsv_high)
print("the detector sees:", detector.profile.hsv_low, detector.profile.hsv_high,
      "same object:", detector.profile is p)
EOF
```

<details><summary>Answer</summary>

```text
{'H low': 15, 'H high': 25, 'S low': 85, 'S high': 255, 'V low': 120, 'V high': 255, 'Min area': 60, 'Min circ %': 55, 'Open iters': 1, 'Close iters': 2}
after read_sliders: (15, 85, 120) (25, 255, 255) 60 0.55
wrapped range: H low slider 171 H high slider 8 -> (171, 160, 140) (8, 255, 255)
the detector sees: (171, 160, 140) (8, 255, 255) same object: True
```

0.554 is shown as 55 and read back as 0.55, so `s` would save 0.55. The red range sits on the sliders as `H low` 171 above `H high` 8, and the detector reads that as a range that wraps past 179. The detector was never rebuilt, yet it sees the new range, because `detector.profile` and `p` are one object ([one shared profile](#live-tuning-one-shared-profile-object)).

</details>

**Exercise 4 (predict).** Predict the first FPS reading, and what happens when passes come 4 ms apart, as when paused. Then predict the error that a camera model sized 640 x 480 would report for a ball at the centre of a 640 x 426 clip. Run:

```bash
python - <<'EOF'
from pantilt.geometry import CameraModel
from pantilt.metrics import FpsMeter

fps = FpsMeter()
# 4 frames 1/30 s apart (a paced video), then passes 4 ms apart (paused: no waiting)
times = [0.0, 1 / 30, 2 / 30, 3 / 30, 3 / 30 + 0.004, 3 / 30 + 0.008, 3 / 30 + 0.012]
print("FPS shown:", [round(fps.tick(now=t), 1) for t in times])
for w, h in ((640, 426), (640, 480)):
    cam = CameraModel(w, h, 45.2, 34.7)
    ex, ey = cam.pixel_error(320, 213)
    yaw, pitch = cam.angle_error(320, 213)
    print(f"{w}x{h}: centre {cam.centre}, ball at (320, 213) -> "
          f"({ex}, {ey}) px, ({yaw:.2f}, {pitch:.2f}) deg")
EOF
```

<details><summary>Answer</summary>

```text
FPS shown: [0.0, 30.0, 30.0, 30.0, 52.0, 71.8, 89.6]
640x426: centre (320.0, 213.0), ball at (320, 213) -> (0.0, 0.0) px, (0.00, 0.00) deg
640x480: centre (320.0, 240.0), ball at (320, 213) -> (0.0, 27.0) px, (0.00, 2.01) deg
```

The first tick is 0.0 and the second takes the first rate as it is. When passes speed up, the reading climbs 10% of the way per pass, not in one jump. The wrongly sized model reports a centred ball as 27 pixels and 2.01 degrees above the centre, which is why line 169 uses `source.width` and `source.height`.

</details>

**Exercise 5 (predict).** `PATCH` is a class attribute: one value, stored on the class, that every `Sampler` reads as `self.PATCH`. So a script can change it without editing detect.py. Add `Sampler.PATCH = 10` on the line after the imports in the Exercise 2 script. Predict the selection for a click at (100, 50) and how many pixels it samples, then run it.

<details><summary>Answer</summary>

Line `a` becomes `((90, 40, 111, 61), None)`: a 21 x 21 box, so with `PATCH = 10` in detect.py a click in the viewer would print `Sampled 441 px` away from the edges. Line `d` becomes `((-8, -7, 13, 14), None)`; the other lines do not change. Nothing to undo: the change lived only in the script.

</details>

**Exercise 6 (observe, viewer).** Run the clip from [Try it first](#try-it-first). Pause for a few seconds with `space`, watching the FPS, then resume and watch the ball. Press `m`, then `v`, then `v` again. Quit with `q`. Why did the FPS change while paused? Why did the video race after you resumed? Does the summary's frame count include the paused time?

<details><summary>Answer</summary>

While paused, `source.read()` is skipped, so nothing waits for the next frame and the loop spins much faster; the FPS shows the loop's rate. The real-time clock in `VideoFileSource` kept running, so after resuming the overdue frames came without waiting until the video caught up. The count leaves out paused passes ([detect.py:210](detect.py#L210)); with `--loop` it does include every pass through the clip. `m` showed the small mask, `v` replaced the picture with the full mask and hid the inset, and the second `v` brought the inset back, because `show_mask` was still on.

</details>

**Exercise 7 (observe, viewer, `--tune`).** Back up `config/tuned.yaml` first (see [the warning](#warning-s-overwrites-your-calibration) under Try it first). Then run:

```bash
python -m pantilt.tools.detect --source data/dataset/out_of_lab/clips/A_ping_pong_ball_01.mp4 --loop --tune
```

Note where the ten sliders start. Pause on a frame where the ball is large and clear, and click its centre. What does the terminal print, and which sliders move? Then resume. While the ball moves, click once just inside its back edge (the side it is moving away from), and compare the printed range with your paused click. Quit with `q` without pressing `s`. Why does the docstring say to pause first?

<details><summary>Answer</summary>

The sliders start at your profile's values: with the current `tuned.yaml`, H 19 and 28, S 47 and 255, V 97 and 255, Min area 60, Min circ % 55, Open 1 and Close 2. The click prints a line such as `Sampled 121 px: HSV low [15, 84, 140], high [23, 255, 255]`; that one came from a click at the ball's centre on paused frame 40 in a headless test, and your numbers depend on where you click. 121 is the 11 x 11 patch. Only the six HSV sliders move, and `S high` and `V high` go to 255. The detection on the next pass already uses the new range. Without a pause, a click is handled on the next pass, after the next frame has been read, so on a moving ball the patch is cut from a frame where the ball has moved on (9.5 pixels between frames 40 and 41 here). Near the back edge the patch then takes in wall, and the range comes out much wider. In a headless test, a click at (420, 301) gave `S low` 57 when sampled from frame 40 but `S low` 1 from frame 41; on frame 41 the first range let 2 pixels outside the ball through, the second 5232. Paused, the sampled frame is the one you see. If you pressed `s` by mistake, copy your backup back.

</details>

**Exercise 8 (change code, viewer).** Show the frame number on the overlay by changing line 215 ([detect.py:215](detect.py#L215)) like this:

```diff
-            extra = ["PAUSED"] if paused else []
+            extra = [f"frame {frame.index}"] + (["PAUSED"] if paused else [])
```

Before running the Try it first command again, predict what the number shows while paused, and at the end of the 282-frame clip with `--loop`.

<details><summary>Answer</summary>

While paused the number stays still, because no new frame is read. At the end of the clip it does not go back to 0: after `frame 281` comes `frame 282`, then `frame 283`, because `VideoFileSource` rewinds the file but keeps counting ([camera.py:165](../camera.py#L165)). Undo it by changing the line back. `git restore pantilt/tools/detect.py` also works, but it discards every uncommitted change in the file, so run `git diff pantilt/tools/detect.py` first.

</details>

## Self-check quiz

1. Why does a slider move change the detection without the detector being rebuilt?
2. You click on the ball without pausing. Whose pixels are sampled?
3. What does `cv2.waitKey(1) & 0xFF` give when no key is pressed, and why does nothing happen?
4. Which of read, detect, count, draw and `waitKey` still happen on a paused pass?
5. Why is `CameraModel` built from `source.width` and `source.height` rather than from the config?
6. What does "object found in 85.4%" in the summary measure, and what does it not measure?
7. Why does `sample_hsv` blur the whole frame and then crop, rather than blur the crop?
8. Why must `waitKey` be called on every pass, even while paused?

<details><summary>Answers</summary>

1. The detector holds the same profile object that `read_sliders` changes (assignment does not copy it), and reads it on every call. `read_sliders` runs just before `detect` on each pass.
2. The next frame's, because the click is handled at the start of the next pass, after `source.read()`. When paused, it is the frame you see.
3. 255 (from -1), which is none of the key codes the loop checks for.
4. Detect, draw and `waitKey`. Reading and counting are skipped.
5. The real frame size can differ from the requested one, and a file has its own size. A model with the wrong size puts the centre in the wrong place: 27 pixels off for this clip.
6. The share of counted (unpaused) frames with any detection. It is not accuracy: a false detection counts as found, and frames without the ball are in the total.
7. To get the same blurred numbers the detector thresholds. Blurring only the crop could change any pixel within 2 pixels of its edge: all but the inner 49 of a click patch's 121 pixels.
8. OpenCV draws the window and handles keys, clicks and sliders only inside `waitKey`. Without it the window would not update or respond.

</details>

## Where to go next

- [colour.py](../detection/colour.py): the colour detector, its lenient growth and hold search, and `suggest_hsv_range`.
- [pattern.py](../detection/pattern.py): the stress-ball detector and its debug picture.
- [base.py](../detection/base.py) and [`detection/__init__.py`](../detection/__init__.py): `Detection`, `DetectionResult` and `make_detector`.
- [camera.py](../camera.py): the newest-frame thread, real-time pacing and looping.
- [overlay.py](../overlay.py): everything drawn on the picture. [geometry.py](../geometry.py): pixels to degrees. [metrics.py](../metrics.py): the FPS meter.
- [config.py](../config.py) and [default.yaml](../../config/default.yaml): loading, merging and saving settings. [calibrate.py](calibrate.py) is the other tool that writes `config/tuned.yaml`.
- Tests of the pieces detect.py uses: [test_overlay.py](../../tests/test_overlay.py), [test_geometry.py](../../tests/test_geometry.py), [test_config.py](../../tests/test_config.py), [test_camera.py](../../tests/test_camera.py), [test_colour_detector.py](../../tests/test_colour_detector.py) (including `suggest_hsv_range`), [test_local_leniency.py](../../tests/test_local_leniency.py) (the hold search) and [test_pattern_detector.py](../../tests/test_pattern_detector.py). No test imports detect.py itself; [tests/README.md](../../tests/README.md) lists it as a tool checked by hand.
