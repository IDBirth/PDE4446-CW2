# AI prompt log: PDE4446 CW2

Every prompt given to the AI assistant (Claude Code, Anthropic) during this
coursework, with the assistant's full written reply. Prompts and replies are
copied verbatim from the session transcript by a hook, not retyped. Each entry
also lists the actions the assistant took (commands run, files read or edited).

<!-- entry:c541c8a5-a4fb-4be6-a5d2-8130b4064f22 -->
## Prompt 1

_2026-11-08 18:02_

**Prompt**

> This is a course work task to be submited, log each prompt and answer fully to the file and set up a git repo under PDE4446 CW2.
>
> The repo we will use is this during the CW:
> https://github.com/MrRox1337/PanTiltSerial.git
>
> I have done a similar project, you can see my logic here:
> /Users/bilalbaslar/Documents/MDX/PDE4446-2/Logi and old work Data base/amdetector_tracking_logic_2026-11-06.zip
>
> During this CW we will connect to the Arduino Uno and the tracking and ect needed from the CW will be done over serial ports.

**Answer**

I'll start by looking at the workspace and your previous project's logic.

The remote is reachable. I'll clone it into `PDE4446 CW2` and extract your old logic into the scratchpad so I can read it.

The course repo is cloned, and USAGE.md says the Arduino firmware is fixed, so our work stays on the PC side and talks to the Uno over serial. I'm now reading the parts of your old project that carry over: the PID framing controller, the target lock, and the notes on what should drive the motors.

No Arduino is connected right now, and the GitHub account IDBirth can pull from MrRox1337/PanTiltSerial but can't push. For the prompt log I'll set up a hook that saves each prompt and my full reply automatically, and I'm loading the config skill to do it.

Real prompts are flagged as human in the transcript, and skill text is marked meta, so I can isolate exactly what you typed. I'm writing a stdlib-only Python script that rebuilds each turn by prompt ID, so re-running it is safe and fixes any partial reply.

Now a pipe test, writing to a scratch copy of the log first so I can inspect the output before it touches the repo:

The format works and a repeat run changes nothing. Three of my earlier messages seem to be missing from the transcript, so I'm searching for where they're stored.

I found that some of my in-between messages are stored as narration-signed thinking blocks, while real reasoning blocks are stored empty. I'm now checking that the signature marker can be read reliably.

The split is clean: every `narration` block has text and every real reasoning block is empty. I'll update the script to include narration blocks in the answer and keep excluding reasoning.

The editor's only complaints are line-length style warnings (E501), which don't affect a helper script that sits outside the coursework repo. Re-running the test:

Narration is now included and the re-run replaced the existing entry in place. Next I'll hook the script into both Stop and SessionEnd.

The hook ran cleanly and created AI_PROMPT_LOG.md, so the last check has passed. Next I'll check the repo state and save the project context for future sessions.

The repo is set up and your prompts and answers are being logged, but the logging won't switch on until you open `/hooks` once (details below).

**Repo**
- The course repo is cloned into [PDE4446 CW2/](.) on `main`. Nothing is committed yet; the only new file is the log.
- Your GitHub account (`IDBirth`) can't push to `MrRox1337/PanTiltSerial`. To keep your work on GitHub you'll need your own private repo, with the course repo kept as a second remote so you can still pull their updates. I can set that up if you say yes. I haven't made anything on GitHub without asking.

**Prompt log**
- Each prompt and my full reply go into [AI_PROMPT_LOG.md](AI_PROMPT_LOG.md). They're copied word for word from the session record, with a short list of what I did (commands run, files read or edited). My private reasoning is not included.
- A hook writes the log at the end of every reply and when a session closes.
- The hook won't run in this session until you open `/hooks` once, or restart. This prompt is already in the log, but my reply is only partly there. Nothing will be lost: the next time the hook runs, it fills in this turn completely.
- The hook only runs when Claude Code is opened in the `PDE4446-2` folder. The script and its settings are in `PDE4446-2/.claude/`, outside the coursework repo.

**What the course repo says about the Arduino**
- [USAGE.md](USAGE.md) says not to upload new code to the robot. The Uno firmware stays as it is, so all our code runs on the PC.
- How to talk to it:
  - Settings: 115200 baud.
  - After opening the port, wait 2 seconds and throw away anything already received.
  - Send `"<pan> <tilt>\n"`, with each value between -1 and 1 giving an absolute position.
  - Read back exactly 2 bytes, `OK`. There is no newline after it.
  - Keep sending 20–50 commands a second, or the motors relax and the position drifts.
- Which way each sign moves the robot is left out on purpose. Finding that out is part of the task.

**What carries over from your old project**
- The PID framing logic: deadband, soft zone and step limits. Here it outputs a -1..1 position instead of gimbal degrees.
- Your lesson that predicted boxes must never drive the motors. Only fresh detections should.
- Holding the target lock through short occlusions, and choosing what to do when the target is lost.
- The ByteTrack and identity code is probably more than this task needs. It's worth it only if the brief involves several targets.

**On this Mac right now**
- No Arduino is plugged in.
- `pyserial` and `opencv-python` aren't installed. Python 3.11 is.

Can you send the CW2 brief or marking criteria next? Then I can plan the tracker against what's actually assessed.

<details><summary>Actions taken (27)</summary>

- **Bash**: List workspace and zip contents
- **Bash**: Check the remote repo is reachable
- **Bash**: Clone course repo into PDE4446 CW2 folder
- **Bash**: Extract old tracking logic zip to scratchpad
- **Bash**: Read all files in the course repo
- **Bash**: Read old project README and design docs
- **Bash**: Read framing controller, PID lessons, tracking config
- **Bash**: Check serial ports, Python libs, GitHub access
- **Skill**: update-config
- **Bash**: Check settings dirs and transcript structure
- **Bash**: Inspect real user prompt entries in transcript
- **Write**: /Users/bilalbaslar/Documents/MDX/PDE4446-2/.claude/hooks/ai_prompt_log.py
- **Bash**: Pipe-test the log hook against this session
- **Bash**: Locate missing interim texts in transcript
- **Bash**: Search transcript for missing texts
- **Bash**: Inspect the paired thinking blocks
- **Bash**: Classify thinking blocks by signature marker
- **Edit**: /Users/bilalbaslar/Documents/MDX/PDE4446-2/.claude/hooks/ai_prompt_log.py
- **Edit**: /Users/bilalbaslar/Documents/MDX/PDE4446-2/.claude/hooks/ai_prompt_log.py
- **Edit**: /Users/bilalbaslar/Documents/MDX/PDE4446-2/.claude/hooks/ai_prompt_log.py
- **Bash**: Re-test log hook with narration text included
- **Write**: /Users/bilalbaslar/Documents/MDX/PDE4446-2/.claude/settings.json
- **Bash**: Validate hook JSON and run the exact hook command
- **Bash**: Show repo status, remotes and branch
- **Write**: /Users/bilalbaslar/.claude/projects/-Users-bilalbaslar-Documents-MDX-PDE4446-2/memory/pde4446-cw2-pan-tilt-serial.md
- **Write**: /Users/bilalbaslar/.claude/projects/-Users-bilalbaslar-Documents-MDX-PDE4446-2/memory/ai-prompt-log-hook.md
- **Bash**: Add memory index entries

</details>

---
<!-- /entry -->

<!-- entry:451704d5-6027-4c14-8101-f86b0c4b0041 -->
## Prompt 2

_2026-11-11 20:18_

**Prompt**

> /Users/bilalbaslar/Documents/MDX/PDE4446-2/PDE4446_Sensing_Coursework_2026-27.pdf

**Answer**

I'll check that the log hook has been running since last time, then read the brief against the course repo.

The log hook works and Prompt 1 is fully recorded in AI_PROMPT_LOG.md, but the file is owner-only, so I'm making the script write it as a normal readable file. I'll also check what this Mac offers for real-time detection.

That M1 Pro is fast enough to run a small YOLO model in real time, so a learned detector is a realistic option. One detail to check in the firmware before I write the plan:

I've read the brief and built the plan around how it's marked: approach, implementation, performance and documentation are worth 25% each. Before I start building, I need four decisions from you (at the end).

## What the brief adds
- **All code must be Python.** The README is a quarter of the marks: it needs the design and architecture, how information flows through the system, the measured performance, and how you measured it.
- **Testing tools are marked.** For an excellent grade you need replay of recorded video, a mock rig, and evidence that you used them.
- **Git history is marked at every grade.** It needs regular commits split into logical parts, and branches for an excellent grade.
- **Due 12 December, about 4½ weeks from now.** There's only one rig in the lab, so most of the work happens on your MacBook. Its camera works for development, and the M1 Pro can run a small YOLO model in real time.

## Pipeline
```
camera thread ─► detector ─► Kalman filter ─► controller ─► limiter ─► serial thread ─► Uno
(newest frame)  (per object)  (smooth, bridge    (incremental   (clamp,    (waits for OK,
                               gaps, predict      PID)           slew)      keeps servos held)
                               ahead)
      └───── per-frame CSV log: error, FPS, latency, commands, OKs ─────► analysis → README
```

## Main design choices
Each of these becomes a justification in the README.

1. **Control.**
   - The rig takes absolute positions, and the camera moves with it. So the pixel error is always relative to where the camera points right now.
   - Each frame the controller adjusts the last command by the error (`u ← u + K·error`). Your DJI framing controller works the same way (deadband, soft zone, step limit), so that logic carries over almost directly.
2. **Calibration instead of guessing.** A script sends small pan and tilt steps and measures how far the image shifts. It gives you three things:
   - which way each axis moves (USAGE.md leaves this out on purpose)
   - pixels per command unit, so the gains have a physical meaning
   - how long the rig takes to respond, which the Kalman filter needs to compensate for delay
3. **Kalman filter.**
   - It tracks the object's direction relative to the rig's base (current command plus the pixel offset), not raw pixel positions. Otherwise the camera's own movement looks like the object moving. That's the same lesson as your "CMC must warp track state" note.
   - It smooths noisy detections and rejects outliers.
   - It coasts through missed frames for a limited time, then holds.
   - It predicts ahead by the measured delay.
   - I'd build a simple pixel-based version first, then upgrade it.
4. **Detection, set per object in a profile file.**
   - **A, tennis ball:** colour threshold plus a roundness check. About 1–2 ms per frame and easy to tune live.
   - **B, stress-ball football:** depends on its colours, which I haven't seen. If it's black and white, colour detection will struggle with white walls and glare. Then a pretrained YOLO model (its "sports ball" class) is the better fit.
   - **C, your non-spherical object:** pretrained YOLO handles everyday objects without any training. How its outline changes as it rotates is exactly what the brief asks you to discuss.
5. **Serial.**
   - One background thread owns the port. It sends the newest command, waits for `OK` (100 ms timeout), then sends the next, so the board can't be flooded and old commands are dropped.
   - Commands are clamped to ±1 and limited per step.
   - If the target is lost, the rig holds its last position.
   - It reconnects after serial errors and returns to centre on exit.

**Firmware finding to check on the rig:** [PanTiltSerial.ino:49](PanTiltSerial.ino#L49) ignores a repeated identical command without resetting the 1-second hold timer. So if you keep sending the same value, as USAGE.md advises, the servo still switches off for one command period every second. If that causes visible sag, alternating the held value by 0.002 (1–2 µs of pulse width) should keep it powered without changing the firmware.

## Testing tools (needed for an excellent grade)
- **Recorder:** saves webcam video with timestamps, plus the commands sent when on the rig.
- **Replay:** runs a recording through the pipeline at real speed.
- **Mock board:** a fake serial port that speaks the exact protocol, so the real serial code gets tested without the rig.
- **Simulator:** cuts a moving window out of a wide recording, steered by simulated servos with the measured delay. You can tune the controller and filter at home with it.
- **Analysis script:** produces centring error, FPS, latency, lost-frame rate, overshoot and jitter as plots and as the README tables.
- **Unit tests** (pytest).

## User interface
- **First version:** an OpenCV window showing the detection, frame centre, error, commands and FPS, with keys to switch objects and to stop the motors.
- **Excellent grade:** a Qt control panel with sliders for gains, colour and filter settings, an object selector, live plots, serial status and a record button.

## Git
- Your own repo, with the course repo added as a second remote so you can pull their updates.
- The provided firmware moves into `firmware/`, so the main README is yours.
- One branch per piece of work, merged into main so the branches stay visible, with a tag at each grade milestone.

## Timeline
| Week | Work | Grade reached |
|---|---|---|
| 11–17 Nov | Repo, Python setup, serial client and mock board, tennis ball detection, overlay. **First rig session: calibration and a pass-level clip** | Pass |
| 18–24 Nov | Controller, OK-paced sending, holding when the target is lost, logging and analysis, Object B, object switching | Good |
| 25 Nov–1 Dec | Kalman filter and delay compensation, replay and simulator, Object C | Excellent features |
| 2–8 Dec | Control panel, measured rig runs for A, B and C, README | |
| 9–12 Dec | Video, polish, final tag | |

Book rig time this week. The calibration tells us the axis directions, the scale and the delay, and almost everything else depends on those numbers.

## Decisions I need from you
1. **GitHub:** should I create a private repo `IDBirth/PDE4446-CW2` and push to it? You'd then add your lecturer as a collaborator, or make it public if the module expects that.
2. **Object B:** what colours is the stress-ball football? A photo or a short webcam clip will settle whether colour detection or YOLO fits it.
3. **Object C:** what non-spherical object do you have? I'd suggest a mug: pretrained YOLO recognises it, and its handle changes the outline as it turns. But it's your choice to justify.
4. **Splitting the work:** I can build each phase as separate commits on its own branch for you to review, or you write parts and I review them. Either way you'll need to explain every part in the video.

When you've answered 1 and 4, I'll start on week 1.

<details><summary>Actions taken (6)</summary>

- **Bash**: Check the coursework PDF size and page count
- **Read**: /Users/bilalbaslar/Documents/MDX/PDE4446-2/PDE4446_Sensing_Coursework_2026-27.pdf
- **Bash**: Check prompt log and repo state
- **Edit**: /Users/bilalbaslar/Documents/MDX/PDE4446-2/.claude/hooks/ai_prompt_log.py
- **Bash**: Check CPU, memory, cameras and numpy
- **Bash**: Locate the servo hold-timer lines in firmware

</details>

---
<!-- /entry -->
