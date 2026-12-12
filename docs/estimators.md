# Predictive estimators: what was compared and why the Kalman filter stays

The rig reacts about a quarter of a second after a command is sent (0.20 s of delay plus about 0.1 s of servo lag, measured with `python -m pantilt.tools.bag delay`). A controller that steers to where the object *is* therefore always arrives late. The tracker predicts where the object *will be* when the command takes effect (`pantilt/prediction.py`).

The prediction has two parts:

1. **A rig model** works out where the camera points now from the commands sent: each command acts after the delay, then through a first-order lag. The model also subtracts movement that has been commanded but is not yet visible. This is the idea of the Smith predictor (Smith, 1957).
2. **An estimator** follows the object's angle in the world (the image error plus the camera's angle) and predicts it ahead.

This page compares estimators for the second part. The rig model is the same throughout, except for one row that removes it.

## How they were compared

`python -m pantilt.tools.estimator_study <runs>` runs every estimator inside the real predictor (gating, coasting, rig model) and the real controller, so only the estimator differs.

- **Data:** four armed tracking runs of the ping-pong ball, recorded on 25 Nov 2026 (`data/logs/`, not in git).
- **Tuning and scoring:** each estimator's settings were tuned on three runs. The fourth (19:11, 84 s with the ball in view) is held out and gives the scores.
- **Truth:** the object's real path is the recorded image error plus the camera's real turning, measured from the background with ORB feature matching. It is not taken from the rig model.

Scores:

- **closed loop:** RMS, median and 95th percentile of the centring error (degrees) and the share of frames with the object out of view. The rig is simulated twice: as modelled, and 60 ms slower and moving 20% further than modelled.
- **still:** the largest lead on a still object with 0.06 deg of noise. Above 0.75 deg the rig would move.
- **stop:** overshoot after a 40 deg/s sweep stops dead.
- **us:** time per update for both axes.

## Results (held-out run)

| Estimator | RMS / median / p95, as modelled | RMS / median / p95, rig slower and +20% | still | stop | us |
|---|---|---|---|---|---|
| **Constant-velocity Kalman, settings in use** | 4.16 / 1.96 / 9.2 | 4.72 / 2.22 / 10.4 | 0.00 | 1.4 | 37 |
| Constant-velocity Kalman, tuned for error only | 3.76 / 1.75 / 8.4 | 4.43 / 1.93 / 9.9 | **1.19** | 2.2 | 15 |
| Alpha-beta filter | 4.03 / 1.81 / 9.0 | 4.99 / 2.49 / 10.7 | 0.00 | 3.4 | 2 |
| Constant-acceleration Kalman | 3.95 / 2.13 / 8.6 | 4.87 / 2.98 / 10.0 | 0.00 | 0.0 | 17 |
| Singer model | 3.51 / 1.65 / 7.9 | 5.01 / 2.53 / 10.6 | 0.00 | 2.6 | 18 |
| IMM (still and moving models) | 4.03 / 1.81 / 9.1 | 4.83 / 2.37 / 10.5 | 0.00 | 2.3 | 88 |
| Holt's double exponential smoothing | 4.00 / 1.82 / 9.0 | 4.88 / 2.33 / 10.5 | 0.00 | 3.0 | 2 |
| Straight line through the last 4 points | 4.04 / 1.84 / 9.1 | 4.92 / 2.34 / 10.5 | 0.00 | 3.3 | 38 |
| Rig model only, no prediction of the object | 5.69 / 3.05 / 12.3 | 5.86 / 2.77 / 12.8 | 0.00 | 0.0 | 15 |
| Kalman without the rig model | **14.7 / 10.2 / 28.1**, out of view 17% | 16.1 / 10.7 / 33.1, out of view 18% | 0.89 | 2.3 | 16 |

For comparison, plain P control at kp 5 (no prediction) scored 5.5 RMS as modelled and 13.2 with the rig slower and moving further, out of view 12.7% of the time, on all four runs (`python -m pantilt.tools.predict_eval`).

What the table shows:

- **The rig model matters most.** Without it the filter sees the rig's own turning as the object moving, and loses the object about a sixth of the time.
- **Predicting the object adds about 1.5 deg RMS** over the rig model alone (5.69 to 4.16).
- **The estimators that predict are close to each other.** The good ones are within about 0.5 deg RMS, on 84 s of one person moving one ball, so the order between them is not reliable. The Singer model scored best as modelled but worse when the rig was mismodelled.
- **The constant-velocity filter tuned purely for error leads a still ball by 1.19 deg.** That is above the 0.75 deg deadband, so the rig would twitch while the ball is still. The settings in use (acceleration noise 100, measurement noise 0.6 deg) give up 0.4 deg RMS to keep a still ball still.
- **The constant-acceleration filter does not overshoot a sudden stop,** but it is worse elsewhere: acceleration is noisy to estimate at 30 fps.
- **IMM costs six times as much** for no gain here.

**Decision:** keep the constant-velocity Kalman filter. Its settings are chosen so a still object stays still. It is the standard model for this job (Bar-Shalom et al., 2001), the brief asks for a Kalman filter, and none of the alternatives is clearly better on this data. The alpha-beta filter would do almost as well with less code, because it is the Kalman filter's steady state (Kalata, 1984).

Not tried:

- **Extended and unscented Kalman filters** (Julier and Uhlmann, 2004) are for non-linear models; the model here is linear in angle, so they reduce to the same filter.
- **Particle filters** (Arulampalam et al., 2002) handle non-Gaussian, multi-modal problems. One object with Gaussian-like noise does not need one, and it would cost far more per frame.
- **Learned predictors** (for example an LSTM) would need far more recorded motion than four runs.
- **The 1 Euro filter** (Casiez et al., 2012) smooths jitter but does not predict ahead.

## When the object leaves the view

Three behaviours were compared by hiding the ball on purpose in the recorded paths, and with simulated exits at the frame edge (`config/default.yaml`, `prediction.lost`):

- **hold:** after 0.15 s of coasting, freeze the command.
- **follow:** go on along the predicted path for up to 0.6 s, slowing down (time constant 0.3 s), then hold.
- **edge (in use):** follow only if the object was last seen near the edge of the view (beyond 70% of the half field of view) and moving outwards; otherwise hold.

| Situation | hold | follow | edge |
|---|---|---|---|
| Hidden mid-view for 0.6 s, still moving: error when it reappears (median) | 9.1 | 7.8 | 9.1 |
| Hidden mid-view for 0.6 s, but it had stopped | 0.8 | 2.2 | 0.8 |
| Hidden mid-view for 1.0 s, but it had stopped | 0.9 | 3.4 | 0.9 |
| Leaves the view at 100 or 140 deg/s, then stops outside | lost | back in view | back in view |
| Leaves at 200 deg/s | lost | lost | lost |

Following everywhere helps a little when the object keeps moving, but overshoots when it has stopped. Holding is the safe choice in the middle of the view, which the brief also asks for ("hold steady when the object is not detected"). At the edge, holding loses an object that leaves fast. So the tracker follows only when the object was leaving, and holds otherwise. Nothing catches an exit at 200 deg/s, because the rig is limited to 60 deg/s.

The rig showed one more rule was needed (9 Dec run). A ball tossed in the air was seen for a few frames near the edge, moving fast, and following it flung the camera up to the ceiling, where it held. All 13 follows that lost the object came after 11 or fewer detections in a row; the two that found it again came after 56 and 275. So the tracker now follows only an object seen in 15 frames in a row before it went (`follow_min_frames`, half a second).

The recorded runs had seven losses in the middle of the view (median 0.3 s, missed detections) and two fast exits at the edge (about 95 deg/s).

## Showing the effect on the rig

- `python -m pantilt.tools.track --ab 20` switches the prediction on and off every 20 s of armed time in one run, so both sides get the same light, ball and hand. The k key switches it by hand.
- `python -m pantilt.tools.compare data/logs/<run>` splits the run's frames by the condition that was steering. It prints the centring error, the share of frames with the object found, the ball's speed (to check every side was given the same task), and how often the command reversed. It also writes `comparison.png`.

## Testing the other estimators on the rig

On the recordings, six estimators scored within about 0.5 deg RMS of the filter in use: Singer, constant acceleration, alpha-beta, Holt, line fit and IMM. That is too close to choose from 84 s of recordings, so all of them can run on the rig (`pantilt/estimators.py`, the same code as the study):

- `python -m pantilt.tools.track --estimator singer` starts with one of them. The names are `cv` (in use), `singer`, `ca`, `alpha_beta`, `holt`, `line` and `imm`.
- The e key moves to the next estimator while running. The overlay shows which one steers.
- `python -m pantilt.tools.track --ab 15 --estimators all` rotates through plain P control and all seven, 15 s of armed time each. `--estimators off,cv,singer,ca` picks some.
- `python -m pantilt.tools.compare data/logs/<run>` then gives one column per estimator. Every frame logs the estimator that steered it (`estimator` in `frames.csv`, and `/prediction` in the bag).

Each estimator uses the settings it was tuned to in the study (`prediction.estimators` in `config/default.yaml`). Switching starts the new estimator afresh, at zero velocity, so `compare` leaves out the first 0.5 s after every switch, on every side.

For a fair comparison:

- **Repeat the same moves in every block:** a still ball, slow sweeps, normal hand speed and sudden stops. `compare` warns when the ball's speed differs much between sides.
- **Run at least two full rotations,** so that no estimator gets only the start or only the end of the session.
- **Watch for twitching while the ball is still.** In simulation none of the six leads a still ball by more than 0.75 deg, but the rig's noise may differ.

## References

- Arulampalam, M. S., Maskell, S., Gordon, N. and Clapp, T. (2002) 'A tutorial on particle filters for online nonlinear/non-Gaussian Bayesian tracking', *IEEE Transactions on Signal Processing*, 50(2), pp. 174-188.
- Bar-Shalom, Y., Li, X. R. and Kirubarajan, T. (2001) *Estimation with Applications to Tracking and Navigation*. New York: Wiley.
- Blom, H. A. P. and Bar-Shalom, Y. (1988) 'The interacting multiple model algorithm for systems with Markovian switching coefficients', *IEEE Transactions on Automatic Control*, 33(8), pp. 780-783.
- Casiez, G., Roussel, N. and Vogel, D. (2012) '1 Euro filter: a simple speed-based low-pass filter for noisy input in interactive systems', *Proceedings of CHI 2012*, pp. 2527-2530.
- Holt, C. C. (2004) 'Forecasting seasonals and trends by exponentially weighted moving averages', *International Journal of Forecasting*, 20(1), pp. 5-10 (first issued 1957).
- Julier, S. J. and Uhlmann, J. K. (2004) 'Unscented filtering and nonlinear estimation', *Proceedings of the IEEE*, 92(3), pp. 401-422.
- Kalata, P. R. (1984) 'The tracking index: a generalized parameter for alpha-beta and alpha-beta-gamma target trackers', *IEEE Transactions on Aerospace and Electronic Systems*, 20(2), pp. 174-182.
- Kalman, R. E. (1960) 'A new approach to linear filtering and prediction problems', *Journal of Basic Engineering*, 82(1), pp. 35-45.
- Singer, R. A. (1970) 'Estimating optimal tracking filter performance for manned maneuvering targets', *IEEE Transactions on Aerospace and Electronic Systems*, 6(4), pp. 473-483.
- Smith, O. J. M. (1957) 'Closer control of loops with dead time', *Chemical Engineering Progress*, 53(5), pp. 217-219.
