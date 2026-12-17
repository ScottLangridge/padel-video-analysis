# Ball tracking

`pipeline/ball.py` (stage `ball`) finds the ball in every source frame (50 fps, full resolution),
fits 3D projectile segments to it through the calibrated camera, and detects contacts: hits,
floor bounces, wall contacts and the net. It runs on the CPU only (OpenCV and numpy, no learned
model).

```
.venv/bin/python pipeline/ball.py --t0 1251 --t1 1281                  # one window
.venv/bin/python pipeline/ball.py --rallies work/rallies_candidates.csv  # every rally window (+export)
.venv/bin/python pipeline/ball.py --export                             # merge windows -> work/<match>/ball.json
.venv/bin/python pipeline/ball.py --t0 1251 --t1 1281 --render work/ball_check/rally_1251.mp4
```

Inputs: the source video, `data/<match>/calibration.json` (`camera` pose and `distortion` lens; the
search region uses `ext.court_volume_mask_px`), `work/proxy/audio_16k.wav` (optional), and person
boxes from the players stage's detection cache `work/<match>/players/det/*.npz` (optional,
`--person-boxes` to override).

## Outputs

`work/<match>/ball/` (one pair per window, cached):

| file | content |
|---|---|
| `cands_<t0>_<t1>.npz` | raw candidates (`cands`, columns `fields`): frame, u, v, size, peak/mean difference, colour, crowd |
| `track_<t0>_<t1>.json` | `segments` (3D projectile parameters), `events`, dense per-frame `track`, `audio` offset, timing |

`work/<match>/ball.json` (`--export`, `padel-ball/1`): `group` is a docs/SCHEMA.md §10 track group
for the ball (columns u, v, x, y, z, conf; 25 Hz; one span per window) and `events` are all
contacts. The fusion stage copies the group into `tracks.json` and turns the events into match
events.

Per-frame track: `u, v` source px, `x, y, z` court metres (SCHEMA §2), `conf` 0..1, `observed` (1 if
a detection was used in that frame, 0 if the position comes from the fitted trajectory between
detections). `null` where the ball is not tracked.

Event record: `type` (`hit|bounce|wall|net|unknown`), `t` (s, source timeline; snapped to the audio
onset where one matches), `court` [x, y], `z`, `px`, `conf`, `wall` (`back_glass|side_glass|side_mesh`),
`v_in`/`v_out` (m/s, 3D velocity before and after), `rms_px` (fit residual), `ext.inferred` (true for
contacts at a trajectory's open end, see step 5), `ext.t_video`/`ext.audio_shift` (when snapped).
Note for fusion (SCHEMA padel-match/2): a `wall` event after a hit and before that shot's first
bounce on the opponent's side makes the shot `out`.

## Method

### 1. Candidates (every frame)

The ball is small (5–12 px when still, a pale yellow streak of up to 40 px at speed: the exposure
blurs it) and is the only small object moving fast. For frame t, on the green channel:

```
d_t = min(|g_t - g_{t-1}|, |g_t - g_{t+1}|)
```

keeps what is in frame t but neither in t-1 nor in t+1 (no ghost of the previous position). Pixels
with `d > 12` are taken with `cv2.findNonZero` and grouped on a 4 px grid (a connected-components
pass on the 480x270 grid instead of the full frame: 40 ms -> 3 ms per frame under load). A blob is a
candidate if it has 4–900 pixels and a bounding box of at most 64 px. Its position is the
difference-weighted centroid. Features: size, peak and mean difference, colour at the centre, and
`crowd`: the moving pixels of *other* blobs in the same 16 px-grid region. Player bodies, racket
swings and people on the neighbouring courts are crowded; the ball in the air is isolated. The search
region is the court volume mask plus the air above the court to 6 m, minus the burnt-in logos.

About 50 candidates per frame survive, nearly all clutter. A quality prior
`q = clip((peak - 15) / 50, 0, 1) / (1 + crowd / 30)` separates the ball well: 4 candidates per frame
have q >= 0.25, and the ball is almost always one of them.

Person boxes (when available) flag candidates inside a padded box: they never start a track, and a
segment made mostly of them (a head, a foot, a hand) is rejected.

### 2. 2D tracklets

Seeds are triplets of strong candidates (q >= 0.25, not in a person box) in three consecutive frames
with near-constant velocity (step 1.5–140 px/frame, residual < 4 px + 25 % of the step). Seeds grow
frame by frame, forward and back, with a quadratic predictor through three of the latest points and a
gate of 5 px + 25 % of the speed, over gaps of up to 3 frames. Greedy, best seeds first; a candidate
belongs to one tracklet. These are the obvious pieces of flight (and much clutter).

### 3. 3D projectile segments (the key step)

Between two contacts the ball is a projectile with gravity and air drag. With a linear drag model
(a = g − c v) the position has a closed form that is *linear* in the six unknowns (p0, v0):

```
X(t) = p0 + v0 φ(τ) + g ψ(τ),   φ = (1 − e^(−cτ)) / c,   ψ = (τ − φ) / c,   τ = t − t_ref
```

A detection at undistorted normalised image point (x_n, y_n) gives two equations that are linear in X:
`(x_n R₃ − R₁)·X + (x_n t₃ − t₁) = 0` (and the same for y). So a segment is a weighted linear least
squares problem (6 unknowns, normal equations), solved in microseconds, with no initial guess. The
drag coefficient is `c = k |v|` with `k = ½ ρ C_d A / m ≈ 0.019 /m` (57 g, 6.5 cm ball), refined over
three passes, and each row is weighted by 1/depth so that the error is in pixels.

Gravity fixes the metric scale, so one camera is enough for 3D. A segment must:
- explain its detections within 3.5 px (+8 % of the image speed) per point and 2.2 px RMS;
- have at least 7 inliers;
- stay physically possible: |x| ≤ 5.5 m, |y| ≤ 10.7 m, −0.35 ≤ z ≤ 12 m, speed < 45 m/s, and no closer
  than 3 m to the camera (a degenerate fit can explain any noise as a ball just in front of the
  lens);
- not be a slow "floating" object (mean speed < 4 m/s while staying above 1 m);
- not stay above 2.8 m in the near third (y < −4.5 m) with fewer than 20 inliers: such a segment
  projects onto the upper image (fences, far walls, neighbouring courts), where distant clutter with
  a small image motion fits a "ball just below the camera";
- not be made mostly of candidates inside person boxes.

Each tracklet that passes is extended in 3D: the fitted trajectory predicts the next frame, the
nearest candidate (any candidate, not only strong ones) within 6 px + 30 % of the speed is taken if
the refit still explains every point, up to 5 missed frames. Outliers are trimmed (gross ones in
bulk, then the worst one at a time). Segments that overlap in time compete: the one with more
inliers wins, the other is dropped or trimmed. This is what rejects clutter: people, rackets and
noise do not fall under gravity inside the court, and balls on the neighbouring courts fit
projectiles outside it (for example x = 8.7 m, 46 points, 0.9 px RMS: rejected).

### 4. Contacts between segments

For consecutive segments less than 0.5 s apart, the junction is the time where the two 3D curves
come closest (they must meet within 1.2 m or 30 px). The contact type comes from the position and
the velocity change:

- **bounce**: z < 0.35 m, falling before and rising after;
- **net**: |y| < 0.6 m, below the tape, the ball comes back slowly;
- **wall**: |x| or |y| within 0.45 m of a wall, the normal velocity reverses
  (`side_glass` for |y| > 6, else `side_mesh`; `back_glass`);
- **hit**: anything else (a direction change in the air).

Then the two segments are refitted **jointly**, sharing the contact point at time t_b, with the point
pinned to the surface (z = 0 for a bounce, x = ±5 or y = ±10 for a wall; free for a hit). This is still
linear (8 or 9 unknowns); t_b is scanned in 2 ms steps around the junction. The bounce position and
time come out of this fit, and it fixes the depth of both segments. If the pinned fit is much worse
than the free fits, the contact falls back to a free junction (`unknown` for a failed bounce/wall).

### 5. Open ends (inferred contacts)

A segment end that no junction explains is extrapolated for up to 0.5 s (or until the next segment
starts): reaching the floor (going forward) is a bounce, reaching a wall below 4 m is a wall contact,
and coming within 1.4 m (court distance) of a player's feet below 3 m is a hit. These have
`conf = 0.35` and `ext.inferred = true`. Most far-court hits (the ball disappears into the player)
and many bounces that happen out of view are found this way.

### 6. Audio

Impacts are sharp, bright onsets: positive spectral flux above 1.5 kHz with a 2 ms hop, peaks above
a running median + 6 MAD. Sound needs up to 60 ms to reach the camera from the far end, so the
model is `t_audio = t_video + δ + distance(event, camera) / 343 m/s`. δ is found by maximising a
Gaussian (σ = 12 ms) match score between the event times and the onsets over ±0.3 s. On the test
rally δ = +0.050 s (13 of 34 events matched; with δ fixed, the matched events move by only
−10..+13 ms, so the video contact times are already within a frame). Matching events within 30 ms
of an onset take the onset time (`ext.audio_shift`) and gain 0.15 confidence. For the full match δ
should be estimated once over all rallies and then fixed (`P["av_offset"]`).

### Learned detectors (considered, not used)

TrackNet-style heatmap networks (TrackNetV2/V3, tennis/badminton weights on GitHub) and small YOLO
ball detectors exist, but (a) their training footage is broadcast tennis/badminton with a different
viewpoint, ball size and background, (b) a TrackNet forward pass at 512x288 costs several GFLOPs,
about 0.2–0.5 s per frame on two loaded CPU cores, i.e. 10+ hours for the rally time of one match
at 50 fps, and (c) the classical candidates already contain the ball in nearly every frame where it
is visible: the errors are in association, which the 3D fit addresses. A learned *verifier* on the
few candidates that seed tracks (a tiny CNN on 32x32 crops, trained on crops labelled by this
tracker) is the better next step if precision needs to rise.

## Parameters

All in `P` at the top of `pipeline/ball.py`. The main ones:

| parameter | value | role |
|---|---|---|
| `diff_thresh` | 12 | green-channel difference threshold |
| `seed_min_q` | 0.25 | candidate quality needed to start a track |
| `gate`, `gate_rel` | 5 px, 0.25 | 2D growth gate |
| `fit_tol`, `fit_tol_rel` | 3.5 px, 0.08 | 3D inlier tolerance |
| `seg_min_inliers`, `seg_max_rms` | 7, 2.2 px | segment acceptance |
| `bounds`, `max_speed`, `min_cam_dist` | ±5.5, ±10.7, −0.35..12 m; 45 m/s; 3 m | physical plausibility |
| `near_high_min_n` | 20 | inliers needed for a segment that stays above 2.8 m in the near third |
| `min_mean_speed` | 4 m/s | floating-object filter (above 1 m) |
| `max_in_person` | 0.5 | max share of inliers inside person boxes |
| `bounce_z`, `wall_margin`, `net_y` | 0.35, 0.45, 0.6 m | contact classification |
| `hit_reach`, `hit_max_z` | 1.4 m, 3.0 m | inferred hits |
| `K_DRAG` | 0.019 /m | drag constant |

## Accuracy

Measured on three 30 s windows of court7_2026-12-16 (t = 913–943, 1138–1168, 1251–1281 s; the
activity-based rally candidates 915–940, 1140–1156, 1253–1279), by looking at crops and frames by
eye. Check images: `work/ball_check/` (`precision_36.jpg`, `bounces_1251.jpg`, `timeline_1251.png`,
`rally_1251.mp4`).

**Precision of the track** (36 random frames with `conf >= 0.5`, 12 per window, crop at the
reported position):

| verdict | frames |
|---|---|
| clearly on the ball | 16 |
| a ball-like blob exactly on the fitted trajectory, against a busy background (high balls in front of the back wall and fences: plausible, not certain) | 13 |
| wrong (a person behind the side glass, a shoe, a far player's cap, the fence) | 4 |
| unclear | 3 |

So 81–89 % of confident samples are on the ball, and at least 11 % are wrong. Before person boxes
and the "high near the camera" rule the same check found 21/24, 10/12 and 5–6/12 per window; most
of those errors (heads, feet, hands, people on the neighbouring court) are gone. Position error of
correct samples: a few px (the centre of the motion-blur streak; interpolated frames are within
about 10 px of the streak).

**Recall** (frames sampled every 2.6 s across the rally windows, ball searched by eye on a 2x zoom
of the far court plus the near court): of 18 frames, the ball was out of view in 9 (lobs above the
top of the frame are frequent: players look up), not in play in 2 and visible in 9. The tracker had
it in 7 of those 9 (missed: just after a far-court bounce next to the player, and the serve toss in
the server's hand). Coverage: the track has a position in 51–68 % of the frames of the two long rally
windows (30 % in the window that is mostly dead time).

**Bounces** (5-frame strips around every detected bounce, two windows): the 7 bounces seen as a
junction of two segments are all correct (position and time to about one frame). Inferred bounces
(open end extrapolated to the floor) were right 6 times in 8 (one wrong position, one past the
window end, since fixed). Recall is lower: bounces in the far half are often missed when the
incoming or outgoing flight is not tracked there; near-half bounces are found.

**Hits**: hits between two tracked flights are found and audio-confirmed (the matched onsets agree
with the video contact time to −10..+13 ms). Far-court hits are mostly inferred (the open end of a
flight meets a player). The hitter is left to fusion (players stage).

**Walls**: no observed wall junction in these windows. The near back glass is below the frame
(the frame bottom is at y ≈ −9 m) and far-court flights are tracked less well, so wall contacts are
the weakest event. Extrapolated wall contacts were wrong in most checks and are not reported.

**3D**: segments fit at 0.4–2.2 px RMS. Bounce points come out at z = 0 by construction, and
consecutive segments meet at the same court point (for example −1.48, −6.07 m), which is a
consistency check of the depth. Independent ground truth for 3D (a measured bounce mark) is not
available.

## Runtime

Measured on this machine while another job used most of the CPU (load ~20 on 8 threads), with
2 threads:

| step | speed | 30 s window |
|---|---|---|
| decode + candidates | 12 fps (source decode via ffmpeg pipe; 25 fps on a pre-decoded clip) | ~125 s |
| tracking (tracklets, 3D fit, events) | | 10–15 s |
| audio | | < 1 s |
| person boxes (players stage, OpenVINO YOLO, 5 Hz) | shared with the players stage | (~400 s under this load) |

The rally candidate windows (`work/rallies_candidates.csv`, ±2 s) total 218 windows and 3238 s
(162 k frames). Estimated full-match runtime with 2 threads: about 3.7 h under the current load,
about 1.5–2 h on an idle machine; windows are independent, so 3 parallel processes on the idle
8-thread CPU bring it to about 40–60 min. Candidates are cached per window, so re-tracking with new
parameters takes about 0.4x real time (~20 min for the match, single process).

## Failure modes

- **Lobs above the frame**: the ball often leaves the top of the image (z > 4–5 m in mid-court).
  The flight is cut into two segments without a junction. A joint fit across the gap (same
  projectile on both sides) would recover the bounce/hit times; not done yet.
- **Far half in clutter**: in the far half the ball is 5–8 px, moves 3–6 px per frame and crosses
  the far players and the people visible through the far/side glass. Many far flights are found only
  in part, so far bounces and far wall contacts are missed more often than near ones.
- **Contacts inside the player**: around a hit the ball is next to (or inside) the player's
  silhouette; those candidates are crowded and never seed tracks. The hit is then a junction or an
  inferred open end, with a few frames of extrapolation.
- **Neighbouring courts**: balls there fit projectiles too, but outside our court (rejected by the
  bounds). People there are blocked by the crowd feature, the person boxes and the
  "high near the camera" rule, but some still get through (3 of 36 sampled frames).
- **Slow balls**: a ball that moves less than its own size per frame (top of a vertical toss, a ball
  rolling) vanishes from the 3-frame difference. Pre-serve bounces are found, the toss mostly not.
- **Near back glass**: the last metre in front of the near glass is below the frame, so near back
  wall contacts are never observed.
- **Static balls** on the floor are invisible to the difference by design (good), but the match
  ball at rest is too.
- **Audio** offsets per window vary (0.037–0.051 s, one outlier at 0.17 s in a mostly dead window).
  For the full match, estimate δ once over all rallies and pass `--av-offset`.

## Next steps

1. Fit a projectile across gaps (same segment before and after a lob leaves the frame, or across
   short occlusions), and a joint bounce fit across a missing near-bounce window.
2. Use the players stage's identities to attach the hitter to each hit (nearest player at the hit
   time) and to snap inferred hits to the racket side.
3. A small learned verifier on the seed candidates (32x32 crops, labelled by this tracker's
   confident segments) to cut the remaining false segments.
4. A second difference with a 2-frame baseline for slow balls (tosses, rolling balls).
