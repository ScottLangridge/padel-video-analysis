# Ball tracking

`pipeline/ball.py` (stage `ball`) tracks the ball through every Astra rally. It finds ball
candidates in every source frame (50 fps, full resolution), then fits each **flight** (from one
racket hit to the next) as a piecewise 3D ballistic path through the calibrated camera. The path
has floor bounces, glass/fence rebounds and net contacts. The output is a 25 Hz track, the contact
events (bounce with in/out, wall with which wall, net, hit) and an outcome guess per flight. The
stage runs on the CPU only (OpenCV, numpy, scipy; no learned model). `pipeline/ball_flight.py`
contains the flight model and the fitter.

```
.venv/bin/python pipeline/ball.py track                 # every rally: candidates + flights (parallel, resumable)
.venv/bin/python pipeline/ball.py track --rallies r031  # some rallies
.venv/bin/python pipeline/ball.py export                # rally checkpoints -> work/<match>/ball.json
.venv/bin/python pipeline/ball.py check --rallies r031  # eye-check sheet -> work/ball_check/v2/check_r031.jpg
```

Options: `--match` (default court7_2026-12-16) and `--workers` (default 6 processes).

Inputs:
- the source video (`video.source.path` of `data/<match>/match.json`);
- `data/<match>/calibration.json` (`camera` pose and `distortion` lens, through `pipeline/model.py`);
- `data/<match>/astra/annotations.json`: rallies (`start_s`, `end_s`) and hits (`t`, `player`,
  `shot_type`), timed to about ±0.1–0.25 s;
- `work/<match>/players.json`: player court positions and boxes at 5 Hz;
- the players stage's person boxes `work/<match>/players/det/*.npz`.

## Outputs

`work/<match>/ball/` (caches and checkpoints):

| file | content |
|---|---|
| `cands/cands_<t0>_<t1>.npz` | raw candidates of a rally window (`start_s − 1` .. `end_s + 1`): frame, u, v, size, peak/mean difference, colour, crowd |
| `rallies/<rally id>.json` | the rally record: flights with fitted path (`chain`), contacts, outcome, inlier frames, quality, timing (or `{"id", "error"}`) |
| `track.log` | log of the full run |

### `work/<match>/ball.json` (`padel-ball/2`)

The fusion stage reads this file. Times are on the source timeline (s). Court metres follow
SCHEMA §2: x across, y along, z up, origin at the centre of the net on the floor, near half y < 0.

- `group`: a SCHEMA §10 track group with entity `ball`. It has `rate_hz` 25 and `columns`: `u`, `v`
  (source px, scale 1), `x`, `y`, `z` (m, scale 0.01), `conf` (0..1, scale 0.01), `flight` (index
  into the rally's flights). `spans` has one span per rally (`t0`, `n`, `rally_id`, `data.ball`).
  Values are `null` where no flight covers the sample. `model.track_sample(group, "ball", t)` reads
  it.
  - `conf` is the flight quality × 0.85^(frames to the nearest supported detection − 1). A sample
    with conf ≥ 0.5 is a detection or lies within a few frames of one. A lower conf is a physics
    extrapolation: a lob above the frame, an occlusion, or the far end of a flight.
- `events` (sorted by `t`):
  - All events have `type`, `t`, `court` [x, y], `z`, `px` [u, v] (where it projects; it can be
    outside the frame), `conf`, `rms_px` (the flight's fit residual) and `ext`. `ext` has
    `rally_id` and `flight` (`<rally>.<index>`).
  - `type` is one of `hit | bounce | wall | net`.
  - `hit`: the start of each flight, at the refined hit time. It adds `player` (Astra's hitter),
    `shot_type` and `ext.t_astra`.
  - `bounce`: adds `v_in`, `v_out` (m/s, 3D) and `ext.kind` `F`. For the first bounce after the net
    it also adds `in` (true/false): inside the opponents' half, or inside the correct service box
    for a serve. `ext.before_hit: true` marks a bounce on the hitter's own side that the path
    makes before crossing the net. That is the incoming ball bouncing before the hit: Astra's hit
    time was early, so it belongs to the previous shot, and it has no `in`.
  - `wall`: adds `wall` (`back_glass | side_glass | side_mesh`, model.WALLS), `v_in`, `v_out` and
    `ext.kind` (`BN`/`BF` back near/far, `L`/`R` side x < 0 / x > 0).
  - `net`: the ball meets the net plane below the tape.
  - The event `conf` is the flight quality × 1 if supported detections exist within 0.1 s on both
    sides of the contact, × 0.75 if on one side only, × 0.4 if on neither (the contact is
    extrapolated).
  - **Use `conf ≥ 0.5`** for decisions. On the evaluation rallies 80 % of those events were right,
    against 2 of 13 below 0.5 (see Accuracy).
- `flights`: one record per flight:
  - identity and anchor: `id`, `rally_id`, `index` (hit index in the Astra rally), `hitter`,
    `shot_type`, `side` (hitter's half);
  - times: `t0`, `t1` (refined hit times; for a terminal flight `t1` is the end of the fitted span),
    `t_astra`, `terminal` (no next hit in the same point);
  - result: `contacts` (contact kinds in order, e.g. `["F", "BF"]`) and `outcome`, one of:
    - `in`: first bounce in;
    - `volleyed`: played before any contact;
    - `out_back`, `out_left`, `out_right`: glass/fence before the bounce, or a bounce outside the
      court; left/right as seen by the hitter;
    - `net`;
    - `fault_long`, `fault_box`: serves;
    - `unknown`: a terminal flight with no contact in its span;
  - fit: `first_bounce_in`, `quality` (0..1), `n_inliers`, `n_frames`, `rms_px`, `margin` (cost gap
    to the second-best contact sequence; low = ambiguous);
  - `chain`: the fitted path. `T` holds the boundary times and `kinds` the boundary kinds (`hit`,
    `F`, `BN`, `BF`, `L`, `R`, `N`, `end`). `p0` is the start position. `v` is the velocity at the
    start of each piece. `ball_flight.Chain.from_dict(chain).pos(t)` evaluates the path at any time.
- `rallies`: per rally `id`, `t0`, `t1`, `quality` (0..1), `flights`, `timing_s`, or `error` (with
  quality 0).
  - `quality` is the mean over flights of min(1, observed share / 0.4) × clip(1.5 − rms_px / 4, 0, 1).
  - Above about 0.5 the track is usable: most flights are seen and fit to a few px.
- `windows`: [{`t0`, `t1`}] of the tracked rallies.

Fusion only uses the `bounce`, `wall` and `net` events (it computes `in` itself from the rally's
serve geometry) and the hit events (`ball_at`, `hit_near`). The `in` field and `flights[].outcome`
here are the tracker's own reading.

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


Person boxes (players stage) flag the candidates inside a padded box. Each candidate carries a
quality prior `q` and an in-person flag. The flight fit uses both as association penalties.

### 2. Trusted pieces of flight

These are 2D tracklets grown and verified in 3D as short projectile segments. The fit is linear,
see below.

#### 2D tracklets

Seeds are triplets of strong candidates (q >= 0.25, not in a person box) in three consecutive frames
with near-constant velocity (step 1.5–140 px/frame, residual < 4 px + 25 % of the step). Seeds grow
frame by frame, forward and back, with a quadratic predictor through three of the latest points and a
gate of 5 px + 25 % of the speed, over gaps of up to 3 frames. Greedy, best seeds first; a candidate
belongs to one tracklet. These are the obvious pieces of flight (and much clutter).


#### 3D projectile segments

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


These segments are reliable but short, and they are cut at every contact and gap. They are only
**seeds** for the flight fit. A segment that leaves the court volume (|x| > 5.25, |y| > 10.25 m) is
not used.

### 3. Flights between hits

Astra gives the hits of each rally: time ±0.1–0.25 s, hitter, shot type. Consecutive hits split the
ball path into flights. A flight is **terminal** in three cases: no next hit, the next hit is a
serve, or the next hit is more than 3.5 s later. Its end is then at most 3 s after the hit.

Constraints per flight:
- **Start**: the hitter's position (players.json, interpolated) at racket height. The height
  depends on the shot type: serve 0.9 ± 0.35 m, smash 2.4 ± 0.6, bandeja 2.2 ± 0.6, lob 0.9 ± 0.5,
  otherwise 1.1 ± 0.55. The horizontal σ is 0.9 m.
  - If the previous flight ended at this hit with a well-supported end (≥ 5 inliers in its last
    0.3 s and rms < 3 px), the start is that end point instead (σ 0.35 m), and the hit time is
    shared.
- **End**: the next hitter's position (same prior). A terminal flight has no end constraint.
- **Hit times**: free within ±0.5 s of Astra's time, with a Gaussian prior σ 0.2 s. They are also
  bounded by the seeds of the neighbouring flights. This refines the times visually, from where the
  paths before and after meet.

**Path model.** The path is piecewise ballistic. Each piece has gravity and drag
(a = g − k|v|v, k = ½ρC_dA/m ≈ 0.019 /m). A contact is a plane:

| kind | plane | normal restitution | tangential |
|---|---|---|---|
| `F` floor | z = 0 | 0.72 | 0.72 |
| `BN`, `BF` back glass | y = ∓10 | 0.75 | 0.8 |
| `L`, `R` side glass / fence | x = ∓5 | 0.7 | 0.8 |
| `N` net | y = 0, below 0.9 m | 0.1 | — |

The restitutions are soft priors, not hard rules: real glass and fence rebounds vary.

**Fitting.** For fixed contact times, the linear-drag closed form X = P + v φ(τ) + g ψ(τ) makes every
position *affine* in θ = (start position, one velocity per piece). The camera constraint is linear
in X: (x_n R₃ − R₁)·X + (x_n t₃ − t₁) = 0. So a whole flight is one weighted linear least-squares
problem. These are soft rows:
- the contact-plane rows;
- the restitution priors;
- the hit priors;
- a weak velocity regulariser;
- velocity continuity at virtual splits: pieces longer than 0.3 s are cut, so that the
  constant-drag approximation stays accurate.

One-sided penalty rows keep the path physical. They are re-derived each round, not accumulated:
- above the floor;
- inside the walls below the enclosure height (4 m at the back glass, 3 m along the fences);
- inside a global box;
- at least 3 m from the camera;
- over the net tape unless there is a net contact.

Each row is weighted by f / (depth · σ), so that the cost is in pixels.

**Model selection.** Each flight tries a set of contact sequences:
- all flights: no contact, `F`, `F B`, `F L`, `F R`, `F B L`, `F B R`, `F L B`, `F R B`, `B`, `L`, `R`
  (B is the back glass the flight goes towards);
- terminal flights also: `F F`, `F B F`, `F L F`, `F R F`, `B F`, `L F`, `R F`, `N`, `N F`, `F F F`.

Each sequence is fitted in two stages:
1. **Seeds only.** The flight is fitted to its own trusted segments (a fixed set, so hypotheses are
   comparable), with a robust Cauchy weight. Contact times are initialised two ways: from where the
   seeds, rolled forward/backward with nominal physics, meet each surface, and from a coarse grid.
   They are then refined by coordinate descent.
2. **Free association.** The best 3 hypotheses take the nearest candidate in every frame of the
   flight. Gates shrink from 3 to 1 × (6 px + 15 % of the image speed), with a truncated quadratic
   cost. Candidates inside person boxes or with a low quality prior pay extra (seed candidates
   don't). Contact times are refined again.

The cost of a hypothesis adds:
- misses (frames without a candidate within the gate);
- 6 misses per contact (Occam);
- the hit-time prior;
- 10 misses if a non-terminal flight ends in an error outcome (net, out): the point went on, so
  the ball was in;
- a floor bounce less than 0.2 s after the hit is not allowed (it is the server's pre-serve bounce
  or a mis-timed anchor).

**Final refinement.** The selected hypothesis is refitted in true reprojection error with
`scipy.optimize.least_squares`:
- model: the quadratic-drag `Chain`, integrated in ≤ 0.1 s closed-form steps with the drag
  re-estimated from the speed at each step;
- parameters: start position, one velocity per piece, and the contact times;
- loss: soft-L1, f_scale 1.5 σ;
- residuals: the stage-2 inliers, the hit and contact priors, and the physical penalties.

It runs twice, with one re-association in between. This removes the bias of the linear-drag
approximation near bounces (15–25 px before).

**Bridging.** A lob that leaves the top of the frame, a flight hidden by a player, or the unseen
last metre before the near glass are all covered by the fitted physics: the path is continuous
from hit to hit. Such samples have a low `conf` in the track.

**Events and outcome.** Contacts come from the selected path. The first contact after the path
crosses the net decides the outcome:
- a floor bounce inside the opponents' half (inside the correct service box for a serve) is `in`;
- a bounce outside is `out_back` (`fault_long` / `fault_box` for a serve);
- a glass or fence contact first is `out_back`, `out_left` or `out_right`;
- a bounce on the hitter's own side, or a net contact, is `net`.

### Learned detectors (considered, not used)

TrackNet-style heatmap networks (TrackNetV2/V3, tennis/badminton weights on GitHub) and small YOLO
ball detectors exist, but (a) their training footage is broadcast tennis/badminton with a different
viewpoint, ball size and background, (b) a TrackNet forward pass at 512x288 costs several GFLOPs,
about 0.2–0.5 s per frame on two loaded CPU cores, i.e. 10+ hours for the rally time of one match
at 50 fps, and (c) the classical candidates already contain the ball in nearly every frame where it
is visible: the errors are in association, which the 3D fit addresses. A learned *verifier* on the
few candidates that seed tracks (a tiny CNN on 32x32 crops, trained on crops labelled by this
tracker) is the better next step if precision needs to rise.


## Accuracy

v1 (the previous tracker: free segments linked at junctions, no rally context) and v2 were run on
the same rallies: r018, r019, r027, r028 and r031, which cover the three v1 test windows 913–943,
1138–1168 and 1251–1281 s. Every check below is by eye, on crops decoded the same way as the
candidates. Check images are in `work/ball_check/v2/`.

**Position precision** (36 random 25 Hz samples with conf ≥ 0.5, 12 per window; `precision_36.jpg`):

| | v1 | v2 |
|---|---|---|
| clearly on the ball | 16 | 23 |
| plausible (ball-like blob on the path, busy background) | 13 | 4 |
| wrong | 4 | 7 |
| unclear | 3 | 2 |

Most v2 errors are at the ends of flights, where the path runs into the player: a head, a racket or
a shoe gets associated.

**Coverage and recall** (36 random instants of rally play, `recall_5*.jpg`):
- Samples with conf ≥ 0.5: v2 56 %, v1 48 % of the 1593 instants of play.
- Among the shown v2 positions, 13 of 16 were on the ball; v1 also had 13 of 16.
- Of the 15 instants where neither tracker had a confident position, the ball was out of frame
  (lobs above the frame: the players look up) or not findable in most. Once it was visible next to
  the near player's feet (missed by both). v2 missed 5 balls that v1 had near the far players.
- v2 also has a physics position (low conf) in the gaps, which v1 does not.

**Events** (3-frame strips at t − 0.06, t, t + 0.06 s around every contact of the 5 rallies;
`events_v2_*.jpg`, `events_v1_*.jpg`):

| | v1 | v2 (all) | v2, conf ≥ 0.5 |
|---|---|---|---|
| events | 16 (all bounces) | 48 (37 bounces, 9 walls, 2 net) | 35 |
| correct | 11–12 | 29 | 28 (80 %) |
| correct bounces | 11–12 | 26 | 25 |
| correct walls | 0 | 3 | 3 |

v2 finds every bounce v1 found, plus about 2.4 × as many correct events in total, and it reports
walls. Its event `conf` separates well: 2 of the 13 events below 0.5 were right. Two kinds of v2
error remain:
- terminal flights: dead-ball bounces after the point, or a net/wall guess where the ball was
  caught or left the frame;
- low-observation flights that put a bounce where the ball was not seen.

Wall contacts are the weakest: 3 of 9 correct, 2 of the 3 wrong ones with conf ≥ 0.5. One serve
bounce was called OUT although it was in: the in/out of a bounce at the line is only as good as the
bounce position, about 0.2–0.5 m in the far half.

**Spot checks of the full run** (5 random rallies, 12 samples + every contact each; `check_r*.jpg`):
- samples on the ball: r075 11/12, r123 7/12, r162 9/12, r165 10/12, r191 10/12. That is 47/60
  (78 %); the misses are mostly on a player at a flight end.
- contacts right (all confidences): r075 7/11, r123 6/16, r162 12/16, r165 6/9, r191 4/11. That is
  35/63; the wrong ones are mostly dead-ball contacts after the point and low-conf extrapolations.

Verdict: v2 is kept. Its position precision is about the same as v1's. It has more coverage, and
it bridges gaps with physics. It finds 2.4 × as many correct contacts, with walls, in/out, outcomes
and refined hit times, which v1 did not have.

## Runtime

Measured on this machine (8 threads, shared with another agent's jobs; load 6–10):

| step | processes | wall time | CPU time |
|---|---|---|---|
| candidates, 200 rally windows (3238 s of video, 162 k frames) | 5 | ~30 min | 9066 s (~2.8 s per video second) |
| flights, 195 rallies with hits | 6 | 24.6 min | 8797 s (45 s per rally, ~6.5 s per hit) |
| export | 1 | ~1 min | |

Benchmark first: r031 (27.6 s, 14 hits) took 55 s single-process. Extrapolated to 1359 hits, that
is ~15 min at 6 processes; the actual 24.6 min reflects the shared machine.

- Most of the time goes into the hypothesis fits: 1000–2900 small linear solves per rally, plus
  the final `least_squares`.
- Both steps are resumable: one cache or checkpoint file per window or rally. Rallies are
  scheduled longest first.

**Full-match result** (court7_2026-12-16): 195 of 195 rallies tracked, 0 errors.
- Rally quality: ≥ 0.5 in 176, ≥ 0.3 in 192 (median 0.72).
- Track: 1358 flights; 59.9 k of 73.8 k samples (81 %) have a position, 35.7 k (48 %) with
  conf ≥ 0.5.
- Events with conf ≥ 0.5: 681 bounces (528 in, 95 out at the first bounce after the net), 127 wall
  contacts (68 back glass, 28 side glass, 31 side mesh), 24 net.
- Outcomes: 729 in, 353 volleyed, 154 net, 84 out (out_back/left/right), 24 serve faults,
  14 unknown.
- 120 bounces are flagged `ext.before_hit`: an own-side bounce of the incoming ball that fell into
  the next flight because Astra's hit time is early. Fusion should attribute it to the previous
  shot.

## Failure modes

- **Flight ends inside the player**: the last frames before a hit are next to the player's head,
  racket or feet. Association there takes clutter sometimes (most of the wrong precision samples).
- **Terminal flights**: after the last hit the ball is caught, rolls, or leaves the frame.
  Contacts there (often net or wall guesses) are wrong more often. Fusion only uses the first
  contact after the last hit.
- **Wall contacts** are rarely observed: the near back glass is below the frame, the far glass is
  small and busy. They are mostly inferred from the change of direction. Trust them only at
  conf ≥ 0.5 and with a good `margin`.
- **Astra hit errors**: a missed hit merges two flights into one, so the fit needs an extra contact
  or misses one half. An extra hit splits a flight. Hit times further off than ±0.5 s cannot be
  refined.
- **Frame labels**: the candidate frames are labelled `round(t0·fps) + k` from the window's ffmpeg
  seek. ffmpeg's accurate seek can start one frame early or late, so times can be off by up to
  ±20 ms. Check crops use the same decode, so they are consistent.
- **Far half**: the ball is 5–8 px there, and in/out at the far lines is uncertain by a few
  decimetres.

## Next steps

1. A learned verifier on the candidates near flight ends (32×32 crops, labelled by confident v2
   flights), to stop associating heads and rackets.
2. Use the rally's ending (endings.json, fusion) to constrain the terminal flight's outcome.
3. Per-match calibration of the restitution and drag from the confident flights.
4. Audio onsets to sharpen hit and bounce times (v1 had an A/V offset estimate: δ ≈ +0.05 s).
