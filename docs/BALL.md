# Ball tracking

`pipeline/ball.py` (stage `ball`) tracks the ball through every Astra rally. It finds ball
candidates in every source frame (full frame rate and resolution; court7: 50 fps), then fits each **flight** (from one
racket hit to the next) as a piecewise 3D ballistic path through the calibrated camera. The path
has floor bounces, glass/fence rebounds and net contacts. The output is a 25 Hz track, the contact
events (bounce with in/out, wall with which wall, net, hit) and an outcome guess per flight. The
stage runs on the CPU only (OpenCV, numpy, scipy, and a 44 k-parameter torch CNN).

| module | role |
|---|---|
| `pipeline/ball.py` | the stage's CLI (`track`, `hits`, `export`) |
| `pipeline/ball_camera.py` | the calibrated camera (vectorised `model.py` lens) and the candidate search region |
| `pipeline/ball_detect.py` | candidates (Method §1), their window caches, the `Cands` container |
| `pipeline/ball_verify.py` | the candidate verifier (v3), a tiny CNN that scores "is this candidate the ball" (§1b) |
| `pipeline/ball_seeds.py` | 2D tracklets and 3D seed segments (§2) |
| `pipeline/ball_flight.py` | the flight model and the fitter (§3) |
| `pipeline/ball_rally.py` | per rally: flights between the hits, hit support; `track` and `hits` over the match |
| `pipeline/ball_export.py` | rally records → `ball.json` (track, events, flights) |
| `pipeline/ball_image.py`, `ball_sync.py` | the image track of the video overlay and its proxy sync |
| `pipeline/ball_cache.py`, `ball_params.py`, `court.py` | the `work/<m>/ball/` file layout, the tracker parameters, court and physics constants |
| `tools/ball/` | research tools: eye-check sheets, verifier training, the blind label set, marker diagnosis (docs/BALL_BENCH.md) |

```
.venv/bin/python pipeline/ball_verify.py score          # verifier score of every cached candidate (parallel, resumable)
.venv/bin/python pipeline/ball.py track                 # every rally: candidates + flights (parallel, resumable)
.venv/bin/python pipeline/ball.py track --rallies r031  # some rallies
.venv/bin/python pipeline/ball.py hits                  # hit-support test on existing records (track runs it itself)
.venv/bin/python pipeline/ball.py export                # rally checkpoints -> work/<match>/ball.json
.venv/bin/python -m tools.ball.check --rallies r031     # eye-check sheets -> work/ball_check/v3/check_r031_{s,e}.jpg
```

For a new match, run `ball.py track` then `ball.py export`. Tracking scores missing candidate
caches before fitting flights. Existing flight checkpoints stay untouched. Scoring is CPU-only
and can take hours on a full match. For a faster first pass, `ball.py track --skip-verifier`
uses any existing scores and skips missing ones. To add image tracking later, run
`ball_verify.py score` followed by `ball.py export` and fuse again. The verifier weights are
`pipeline/models/ball_verifier.pt` (180 KB). To retrain them (weak labels from a v2-style run,
see Method §1b): `python -m tools.ball.verifier_train dataset` then `... train` (~25 min of
decoding and ~5 min of training on this machine). Training reads the frozen v2 records in
`work/<match>/ball/rallies_v2/`.

Options: `--match` (default: the only match, `match_cli.default_match`) and `--workers` (default 6
processes). Match facts from `data/<match>/match_config.json` `ball` (`pipeline/ball_config.py`; no code
defaults since 2026-12-22, when court7's moved into its config): `burned_in_masks` (the camera feed's
logo overlays, which the candidate search skips, as fractions of the frame; unset: none, so set them for
a new camera before the ball stage) and `verifier_holdout_rallies` (never used to train the verifier).

Inputs:
- the source video: `video.source.path` of `data/<match>/match_config.json` (pipeline/config.py).
  The stage stops when it is missing; it never guesses between videos;
- `data/<match>/calibration.json` (`camera` pose and `distortion` lens, through `pipeline/model.py`);
- `data/<match>/astra/annotations.json`: rallies (`start_s`, `end_s`) and hits (`t`, `player`,
  `shot_type`), timed to about ±0.1–0.25 s;
- `work/<match>/players.json`: player court positions and boxes at 5 Hz;
- the players stage's person boxes `work/<match>/players/det/*.npz`.

## Video overlay (v4)

`ball.py export` calls `ball_image.py` over the entire rally window. A dynamic program
scores competing observations using the existing verifier plus changes in image velocity.
It retains up to eight incoming paths per candidate and backtracks once, so a strong
outgoing shot can resolve an ambiguous observation just before a hit. The cost of changing
velocity is capped to allow bounces and racket contacts. There is a separate restart cost
for reacquiring the ball, without connecting unrelated observations across the screen.
No hitter assignment or additional Astra request is needed to follow the visible trajectory.

Gaps of up to 16 frame intervals at 50 fps (320 ms) can be bridged. The decoder was tuned in
50 fps frame units (`ball_image.TUNED_FPS`); the source video's own fps (match_config
`video.source.fps`, else ffprobe: `ball_cache.source_fps`) converts its frames into them, so a
25 or 60 fps source keeps the same time limits. No ball code assumes 50 fps for the video. When the observed displacement
agrees with the entering and exiting velocities, the algorithm estimates a contact time
between them or uses a constant-acceleration arc for straight motion. Otherwise it uses
linear interpolation. An edge with four consistent observations may continue at most
60 ms and about 40 source pixels at 1080p. Confidence decays with distance from support
and is a display heuristic, not a calibrated probability.

A run end that `_extend` cannot continue is held for up to 3 frames along its last velocity
and at most 12 px (`_hold`, confidence 0.45, drawn as a ring). This covers a ball merging with
a racket and a one-frame proxy phase shift. Two consecutive runs at most 6 frames apart are
joined into one run (one trail) only when their end tangents meet within 4 px at an estimated
contact point (`contact`). The marker then passes through that point. Otherwise the gap stays
open, so the marker never jumps between unrelated ends. A run of at most 12 observations
(about 0.25 s) is dropped when most of its floor projections lie more than 20 m from the centre
line (`ball_image.SIDE_RUN`, `ball_image.SIDE_X`). That is a ball on a neighbouring court, usually picked up
while our ball is lost against the background. Our lobs project as far out, but their runs are
longer. Samples outside the image are dropped: a ball above the top edge has no marker.
Still or slow blobs are not removed. On the labelled frames most of them were our ball
(pre-serve and dead-ball bounces, slow arcs), and a static filter lost real markers.

`ball_sync.py` compares the source track with motion peaks in the playback proxy before
sampling the result at 25 Hz. Without a proxy, export uses the source clock. Without the
candidate or verifier cache for a window, export retains its 3D projection and flight
confidence. Export prints how many rallies were not synced and why
(`[ball] WARNING: proxy sync skipped for N of M rallies: <reason>`): a missing proxy, a proxy
fps that is not half the source fps, or a missing image track is a warning (the overlay is then
up to a frame off the proxy pictures; ball.json is still written), while a window that is too
short or has no motion peaks is only noted. The camera may also see balls on neighbouring courts. Simultaneous balls,
occlusions against players and long intervals outside the frame remain ambiguous.

### Measured accuracy and known failure classes

On the blind random test set (docs/BALL_BENCH.md, frozen `4d242ac`, scored once), the marker is
within 24 source px of a visible ball on 397/406 live-play frames (97.8%, 95% interval 95.8–98.8)
and a marker is drawn on 6/60 frames without a ball (10%). 15% of the sampled frames were too
ambiguous to score, mostly racket contact and lob tops. The 15 errors fall into these classes:

- jump to an off-court object (hall, neighbouring court, ceiling light): 6;
- fast near-camera streak off-centre or missing: 3;
- missing at the hand or at contact: 3 (one is a held ball before a serve, which is not marked
  on purpose);
- spare or rolling ball marked: 2;
- ball below the bottom edge with the marker pinned there: 1.

Each class needs its own fix. Per-frame off-court rules are not one of them: the camera is inside
the court at 3.9 m, so a ray mask cannot separate the neighbouring courts from our lobs, and such
rules removed as many real lob markers as false ones. This is per-frame marker accuracy only. It
does not measure the 3D flights behind the stats.

## Outputs

`work/<match>/ball/` (caches and checkpoints):

| file | content |
|---|---|
| `cands/cands_<t0>_<t1>.npz` | raw candidates of a rally window (`start_s − 1` .. `end_s + 1`): frame, u, v, size, peak/mean difference, colour, crowd |
| `verif/verif_<t0>_<t1>.npy` | verifier score per candidate of the window (file row order); `WEAK` (0.15) for candidates below the peak-difference floor, NaN at the window edges |
| `rallies/<rally id>.json` | the rally record: flights with fitted path (`chain`), contacts, outcome, inlier frames and their verifier scores, contact evidence, quality flags, timing (or `{"id", "error"}`) |
| `rallies_v2/` | the v2 records, kept for comparison (not read by the stage; verifier training reads them) |
| `verif_train/<rally id>.npz` | verifier training crops and weak labels (`tools.ball.verifier_train dataset`; 2 GB, can be deleted) |
| `track.log` | log of the full run |

### `work/<match>/ball.json` (`padel-ball/2`)

The fusion stage reads this file. Times are on the source timeline (s). Court metres follow
SCHEMA §2: x across, y along, z up, origin at the centre of the net on the floor, near half y < 0.

- `group`: a SCHEMA §10 track group with entity `ball`. It has `rate_hz` 25 and `columns`: `u`, `v`
  (source px, scale 1), `x`, `y`, `z` (m, scale 0.01), `conf` (0..1, scale 0.01), `flight` (index
  into the rally's flights). `spans` has one span per rally (`t0`, `n`, `rally_id`, `data.ball`).
  `model.track_sample(group, "ball", t)` reads it. The 3D values and flight index are
  `null` where no flight covers the sample.
  - The video marker uses independent `u`, `v`, `image_conf` (0..1, scale 0.01) and
    `image_run` (integer within the rally). These may be present when 3D positions are missing,
    including at a serve or after a point, and vice versa. A missing image position or a change
    of run breaks the trail. The 3D replay, analytics and events still use the fitted flights.
  - `conf` is the flight quality × 0.85^(frames to the nearest supported detection − 1). A sample
    with conf ≥ 0.5 is a detection or lies within a few frames of one. A lower conf is a physics
    extrapolation: a lob above the frame, an occlusion, or the far end of a flight. Detections the
    verifier rejects (score < 0.25) do not count as support (v3).
  - A terminal flight's track stops 0.1 s after the ball goes dead (`flights[].t_dead`, v3): no
    track of the ball rolling, being caught or picked up after the point.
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
    extrapolated). For `wall` and `net` (v3) it is also × clip(evidence / 8, 0.25, 1).
  - `ext.evidence` (v3): how much worse the best path *without* this contact explains the same
    detections and hit priors (refine cost units, ≈ (px/σ)²/2 per detection). Near 0: the path
    could do without the contact (an unseen rebound guessed from a change of direction).
  - Dead-ball contacts are not reported (v3, see Method §4).
  - **Use `conf ≥ 0.5`** for decisions. On the 10 evaluation rallies 95 % of those events were
    right in v3 (81 % in v2; see Accuracy).
- `flights`: one record per flight:
  - identity and anchor: `id`, `rally_id`, `index` (hit index in the Astra rally), `hitter`,
    `shot_type`, `side` (hitter's half);
  - times: `t0`, `t1` (refined hit times; for a terminal flight `t1` is the end of the fitted span),
    `t_astra`, `terminal` (no next hit in the same point);
  - result: `contacts` (kinds of the reported contacts in order, e.g. `["F", "BF"]`; the `chain`
    can have more, after `t_dead`), `t_dead` (terminal flights: when the ball went dead, else
    null) and `outcome`, one of:
    - `in`: first bounce in;
    - `volleyed`: played before any contact;
    - `out_back`, `out_left`, `out_right`: glass/fence before the bounce, or a bounce outside the
      court; left/right as seen by the hitter;
    - `net`;
    - `fault_long`, `fault_box`: serves;
    - `unknown`: a terminal flight with no contact in its span;
  - fit: `first_bounce_in`, `quality` (0..1), `n_inliers`, `n_frames`, `rms_px`, `margin` (cost gap
    to the second-best contact sequence; low = ambiguous);
  - sanity flags (v3): `ray_s` (seconds the path moves > 4 m/s in 3D but < 1 px per frame in the
    image: motion along the camera ray) and `energy_gain` (largest speed gain in m/s at a floor,
    glass or net contact). Above 0.3 s or 1.5 m/s the flight's quality is × 0.3;
  - hit test (v3, see Method "Hit support"): `hit_support` {`n_before`, `n_after`, `evidence`}
    or null, and `no_contact_score` (0..1 or null). The hit event carries the same two in `ext`;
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

**Static blobs** (v3): a candidate with at least 12 others within 3 px over ±25 frames (its own
±2 frames not counted) is a still blob: a ball lying on the floor, a lamp, a still part of a
person. A path running along the camera ray can explain it as a ball flying towards the lens.
Static candidates never seed, and their verifier score is × 0.2.

### 1b. Candidate verifier (v3, `pipeline/ball_verify.py`)

A tiny CNN scores each candidate: P(this blob is the ball in play).

- Input: a 32×32 crop at full resolution around the candidate (B, G, R, |G − G_prev|,
  |G − G_next|), the same 5 channels over a 64×64 context averaged to 32×32 (a head on a body, a
  racket in a hand, an empty floor), and 8 blob features (size, box, peak/mean difference, crowd,
  image position).
- Net: conv 10→12 (stride 2), conv 12→24 + pool, conv 24→32 + pool, FC 520→64→1; 44 k
  parameters, 1.4 MFLOP per candidate.
- Weak labels from the v2 run (`label_rally`): positives are inliers of well-fitted flights
  (rms ≤ 2.6 px, ≥ 15 inliers, observed share ≥ 0.4), more than 0.12 s from either hit, within
  3 px of the path, with ≥ 6 inliers in ±4 frames (≥ 8 inside a person box). Negatives are the
  other candidates of the same frames, more than 25 px from the ball: a third of those inside a
  person box (heads, rackets, feet), and the others sampled by strength.
- Data: 185 rallies (the 10 evaluation rallies are never used), 148 for training and 37 held out
  for validation; 120 k training samples (24 k positive). 5 epochs, AdamW, flips; ~4 min.
- Held-out rallies (weak labels): at 0.5, precision 0.96 and recall 0.98; 0.3 % of in-person
  negatives score ≥ 0.5.
- Hand check (`tools.ball.verifier_train sheet`, `work/ball_check/v3/verifier_check.jpg`): 40 decisions on
  the evaluation rallies, 2 high and 2 low per rally among candidates with q ≥ 0.15. Of 20 scored
  ≥ 0.5: 14 on a ball, 3 not (2 shoes, people behind the fence), 3 unclear. Of 20 scored < 0.5:
  19 not a ball, 1 unclear. So real precision at 0.5 is ~70–82 % (lower than the weak labels
  say: shoes and pale blobs near the feet fool it), and a rejection is nearly always right.
- Scoring: every candidate with a peak difference ≥ 18 (78 % of all; 99.9 % of the positives) is
  scored from the window's frames (decoded as the detector decoded them); weaker ones get 0.15.

How the tracker uses the score `s`:
- seeds only from candidates with s ≥ 0.2; the 3D segment extension ignores s < 0.03; a segment
  made mostly of unverified in-person candidates is rejected;
- association cost of a candidate: (d/σ)² + 16·inside_person·(1 − s) + 3·(1 − q) + 10·(1 − s)
  (v2: 16·inside_person + 6·(1 − q)). A head or racket the verifier rejects costs more than a
  miss, so it is only taken when the path passes within a few px;
- the final refit and the reported inliers are **strict**: a candidate whose cost exceeds the miss
  cost is not an inlier. The hypothesis search keeps them, because they give the early rounds of
  a fit a foothold (making the search strict too lost whole flights);
- inliers with s < 0.25 do not support the track `conf` or event `conf`.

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
| `N` net | y = 0, below the tape | 0.1 | — |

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
- over the net tape unless there is a net contact. The tape is `court.net_tape_height(x)`:
  `schema.COURT` 0.88 m at the centre rising to 0.92 m at the posts as a parabola in x (the shape
  the camera calibration fits).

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

**Restart** (v3). A flight that shares its start with the previous flight's end (hit time, and
the end position when that end was well supported) and then finds fewer than max(5, 15 %) inliers
is fitted again from the hitter prior, with its hit time free: the previous end was wrong.

**Final refinement.** The selected hypothesis is refitted in true reprojection error with
`scipy.optimize.least_squares`:
- model: the quadratic-drag `Chain`, integrated in ≤ 0.1 s closed-form steps with the drag
  re-estimated from the speed at each step;
- parameters: start position, one velocity per piece, and the contact times;
- loss: soft-L1, f_scale 1.5 σ;
- residuals: the stage-2 inliers, the hit and contact priors, and the physical penalties.

It runs twice, with one re-association in between. This removes the bias of the linear-drag
approximation near bounces (15–25 px before). v3 adds two one-sided penalties: a non-terminal
flight (the point went on) stays inside the court volume at any height (|x| ≤ 5.3, |y| ≤ 10.3 m),
and a net contact is below the tape (z ≤ `net_tape_height(x)`, |x| ≤ 5 m; the linear stage has the same penalty).
v2 had fitted a "net" contact at 2.4 m.

**Sanity flags** (v3): `ray_s` and `energy_gain` (see Outputs) flag degenerate fits (a still
blob explained by motion along the camera ray) and unphysical ones (a bounce that speeds the ball
up: usually a missed Astra hit). Own-side contacts within 0.6 s of the hit are not counted for the
energy gain: there a speed-up is the incoming ball's bounce followed by the hit (`before_hit`).

**Bridging.** A lob that leaves the top of the frame, a flight hidden by a player, or the unseen
last metre before the near glass are all covered by the fitted physics: the path is continuous
from hit to hit. Such samples have a low `conf` in the track.

**Contact evidence** (v3). For each contact of the final path, the path without it (that
boundary removed, refitted with the same detections and priors) is compared with the path with it.
The cost difference is `evidence`. A floor bounce that the detections show scores hundreds to
thousands; a rebound that nothing shows scores near 0. Wall and net contacts carry it in their
`conf` (× clip(evidence / 8, 0.25, 1)).

**Events and outcome.** Contacts come from the selected path. The first contact after the path
crosses the net decides the outcome:
- a floor bounce inside the opponents' half (inside the correct service box for a serve) is `in`;
- a bounce outside is `out_back` (`fault_long` / `fault_box` for a serve);
- a glass or fence contact first is `out_back`, `out_left` or `out_right`;
- a bounce on the hitter's own side, or a net contact, is `net`.

**Hit support** (v3, `hit_support`, `no_contact_score`). About 10 % of Astra's hits are phantoms
(no racket contact; data/<m>/labels/hits_audit.json). For every hit between two flights of the
same point, the test asks whether ONE continuous flight explains the detections within 0.8 s of
the claimed hit:
- detections: the verified inliers (score ≥ 0.25) of both flights on their side of the hit, plus
  those that either flight would pass through if it ran on across the hit;
- with the hit: the two flights joined (velocity free at the hit), refined on those detections;
- without: the best of three refined no-hit paths (the incoming piece running on, the outgoing
  piece run backwards, a floor bounce instead of the hit). The bounce counts only if it passes the
  hard physics check `passive_contact_ok` (restitution, and the tangential velocity keeping its
  direction): refine's robust loss alone lets a racket contact pass as a 'bounce';
- `evidence` = cost(without) − cost(with), capped at 5000; null with fewer than 3 detections on a
  side (`n_before`, `n_after`).

`no_contact_score` = 0.8 / (1 + exp((ln(1 + evidence) − ln 11) / 0.4)) when tested, 0.5 with too
few detections, null for a rally's first hit or a hit after a terminal flight.

Against the 103 decided audit labels (32 phantoms):

| case | hits | phantoms |
|---|---|---|
| tested | 43 | 9 |
| of those, evidence < 10 | 4 | 3 |
| of those, evidence 10–100 | 4 | 0 |
| too few detections on a side | 35 | 19 |
| not applicable (first hit, after a terminal flight) | 25 | 4 |

- On the tested hits, AUC(−evidence) is 0.75.
- The in-play phantoms are the ones the test finds. 2 of the 3 tested in-play phantoms score
  ≥ 0.4, against 1 of the 34 tested in-play real hits.
- Dead-ball phantoms mostly score high evidence. The ball does change direction there: it is
  caught, bounced or knocked back between points. Fuse's other rules handle those.
- Added as a fifth feature to fuse's phantom logistic model, the score moves the leave-one-out
  AUC from 0.827 to 0.829 (82 labels). That is too little to justify a fuse hook, so fuse does not
  use it yet. The score is exported for analyses and for a later model with more labels.
- Runtime: about 4 min for the match (5 processes), as `ball.py hits` on existing records. `track`
  runs it itself.

**Dead ball** (v3, `live_contacts`). After the last hit of a point (a terminal flight), the ball
goes dead at the deciding contact: an out bounce, a glass/fence contact before the bounce, the net,
or, after a bounce in, the next floor bounce (back/side glass rebounds in between stay). Contacts
after it, and any contact later than Astra's rally end + 0.3 s, are not reported. The terminal
flight's track stops 0.1 s after `t_dead`. Without a deciding contact, `t_dead` is the rally end
+ 0.3 s.

### Learned detectors (considered, not used)

TrackNet-style heatmap networks (TrackNetV2/V3, tennis/badminton weights on GitHub) and small YOLO
ball detectors exist, but (a) their training footage is broadcast tennis/badminton with a different
viewpoint, ball size and background, (b) a TrackNet forward pass at 512x288 costs several GFLOPs,
about 0.2–0.5 s per frame on two loaded CPU cores, i.e. 10+ hours for the rally time of one match
at 50 fps, and (c) the classical candidates already contain the ball in nearly every frame where it
is visible: the errors are in association, which the 3D fit addresses. v3 adds a learned
*verifier* on the candidates instead (§1b): 1.4 MFLOP per candidate, trained on this match's own
footage with labels from the tracker.


## Accuracy

### v3 vs v2 (the same 10 rallies, the same protocol)

Rallies: the five v2 evaluation rallies (r018, r019, r027, r028, r031) and the five v2 spot-check
rallies (r075, r123, r162, r165, r191). None of them was used to train the verifier. For each
version, `tools.ball.check` draws 12 random 25 Hz samples with conf ≥ 0.5 per rally (seed 0; the
draws differ because the confident sets differ) and a 3-frame strip at every reported contact.
Every crop was judged by eye. Sheets: `work/ball_check/v3/v2/` and `work/ball_check/v3/v3/`.

| 120 samples, conf ≥ 0.5 | v2 | v3 |
|---|---|---|
| clearly on the ball | 68 (57 %) | 82 (68 %) |
| plausible (ball-like blob on the path) | 21 | 22 |
| wrong (head, racket, shoe, empty) | 28 (23 %) | 15 (12.5 %) |
| unclear | 3 | 1 |

| contacts | v2 | v3 |
|---|---|---|
| reported, all conf | 116, 63 right (54 %) | 108, 66 right (61 %) |
| conf ≥ 0.5 | 77, 62 right (81 %) | 61, 58 right (95 %) |
| walls, all conf | 18, 2 right | 14, 2 right |
| walls, conf ≥ 0.5 | 7, 2 right | 1, 1 right |

- Coverage (25 Hz instants of play in the 10 rallies, 5779): with a position 89 % → 87 %, with
  conf ≥ 0.5 54 % → 47 %. v3 trades some coverage for precision: rejected detections no longer
  count as support.
- Precision: the wrong confident samples halve. The verifier keeps the paths off heads and
  rackets at flight ends, and the pre-serve stretch where v2 tracked a player's shirt is gone.
- Contacts: at conf ≥ 0.5 nearly every reported contact is right. 4 fewer right ones pass 0.5
  (62 → 58). Two dead-ball "bounces" remain: a second bounce fitted on the ball in a player's
  hand (conf 0.75), and a pick-up at conf 0.
- Walls: detection did not improve (2 right in both). The velocity reversal near |y| = 10 or
  |x| = 5 after a bounce is already a hypothesis of the fit (`F B`, `F L`, ...). What the eye
  check shows is that most reported walls are not visible: the near glass is below the frame, and
  at the far glass the ball is hidden by the player. The evidence test makes the confidence honest:
  only one wall passed 0.5, and it was right. One correct v2 back-glass rebound (r162) became a
  floor bounce next to the glass in v3. Treat walls as hints.
- Visual QA items (meta/reviews/2026-12-17-astra-visual-qa.md, R029 1199–1214 s): the lob that
  started on the side-wall line in v2 (x = −5.1 m; 8 inliers, rms 4 px) now stays inside (|x| ≤ 2.9 m). The flight that
  rose to 5 m after a bounce at the far glass is flagged (`energy_gain` 4.8 m/s, quality × 0.3).
  The near-vertical image fill at 1209.6–1212.1 s has no detection at all (0 inliers, conf 0): it is
  a physics fill between two hitters, now drawn at conf 0.

### v2 vs v1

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

v3 run (load 25–29: other agents' pose jobs used most of the 8 threads):

| step | processes | wall time | CPU-side time |
|---|---|---|---|
| verifier scoring, 199 windows (decode + crops + CNN) | 5 | 2.6 h | 44.8 k s summed per window (225 s per window under that load; 14–70 s each when the machine was quieter) |
| flights, 195 rallies | 3–5 | ~85 min | 20.9 k s summed per rally (v2: 8.8 k s at load 6–10) |
| hit-support test | 5 | 4 min | |
| export | 1 | 5 s | |

Six windows hung in forked torch workers. Scoring now spawns its workers, and those 6 took 87 s.

**Full-match result, v3** (court7_2026-12-16): 195 of 195 rallies, 0 errors.
- Rally quality: ≥ 0.5 in 168, ≥ 0.3 in 185 (median 0.71).
- Track: 1358 flights. With a position: 74 % of the 73.8 k samples (v2 file 81 %). With
  conf ≥ 0.5: 57 % (v2 file 69 %).
- Events with conf ≥ 0.5:
  - 567 bounces (492 in, 33 out);
  - 49 wall contacts (23 back glass, 15 side glass, 11 side mesh; v2 had 127);
  - 8 net (v2 had 24).
- Outcomes: 771 in, 353 volleyed, 120 net, 68 out, 21 serve faults, 25 unknown.
- 162 `before_hit` bounces.

v2 numbers, for reference:

**Full-match result, v2**: 195 of 195 rallies tracked, 0 errors.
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
  racket or feet. v3's verifier rejects most of these, but shoes and pale blobs near the feet
  still score high sometimes.
- **Fragile flights**: a flight with no trusted segment depends on the hitter priors; when Astra's
  hitter position is off, the fit can settle on a path with few inliers (v3 restarts it once from
  the hitter; some still end with 0–5 inliers and conf 0).
- **Terminal flights**: after the last hit the ball is caught, rolls, or leaves the frame. v3
  drops the contacts after the deciding one, but a "second bounce" can still be a ball in a hand.
- **Wall contacts** are rarely observed: the near back glass is below the frame, the far glass is
  small and busy. They are mostly inferred from the change of direction; `ext.evidence` says how
  much the data needs each one. Trust them only at conf ≥ 0.5.
- **Astra hit errors**: a missed hit merges two flights into one, so the fit needs an extra contact
  or misses one half. An extra hit splits a flight. Hit times further off than ±0.5 s cannot be
  refined.
- **Frame labels**: the candidate frames are labelled `round(t0·fps) + k` from the window's ffmpeg
  seek. ffmpeg's accurate seek can start one frame early or late, so times can be off by up to
  ±20 ms. Check crops use the same decode, so they are consistent.
- **Far half**: the ball is 5–8 px there, and in/out at the far lines is uncertain by a few
  decimetres.

## Next steps

1. Retrain the verifier on v3's own output (a second round of weak labels, with positives near
   the players) and add hard negatives from shoes; check by eye again.
2. Use the rally's ending (endings.json, fusion) to constrain the terminal flight's outcome.
3. Per-match calibration of the restitution and drag from the confident flights.

Rejected: audio onsets to sharpen hit and bounce times. The source audio is 8 kHz and hall-wide
(r≈0.04 with on-court motion), so it does not carry this court's hit times (AGENTS.md, meta/ASTRA.md).
