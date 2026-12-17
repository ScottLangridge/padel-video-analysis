# Ball overlay benchmark

Run from the repository root. Omit the sidecar to test the committed tracks.

```sh
node scripts/ball-bench.mjs data/court7_2026-12-16
node scripts/ball-bench.mjs data/court7_2026-12-16 work/court7_2026-12-16/ball.json --errors
node scripts/ball-bench.mjs data/court7_2026-12-16 --validation
```

The benchmark calls the viewer's trail layer with a canvas stub and records the
centre of its circular marker at a labelled proxy frame time. Both the solid
marker and the uncertain ring count. Coverage is the fraction with a marker,
and accuracy counts missing markers as failures. The two tolerances are 12 and
24 source pixels (8 and 16 px in the 720p proxy). The stricter tolerance is
close to one marker radius on a 960 px wide display. The benchmark exercises
the rally gate, interpolation and gap handling. It does not test browser clock
drift, the trail shape, 3D coordinates or physical events.

## Labels

Each sample in `data/<match>/labels/ball_*.json` records a rally and time.
The proxy frame number is round(25 t). Coordinates u,v use source pixels
(1.5 times proxy coordinates). Samples without coordinates remain in the
manifest to show the selection rate, and are excluded from all scores.

- **Development** uses 30 equally spaced interval midpoints per rally in the
  ten fused rallies with the same numbers as the verifier holdouts in `pipeline/ball_verify.py`. Reviewed up to four
  proposals per still and checked selections in wider crops. The set includes
  pre-serve bounces and loose balls. Some ambiguous objects were removed
  during development after checking disagreements.
- **Validation** takes the numbers of the verifier validation split from
  the original 185 cached files (seed 0, fraction 0.2) as fused rally numbers. Sample every 13 proxy frames
  from round(25 serve_t) + 6 until round(25 end_t), exclusive. There were
  746 samples in 36 rallies. Reviewed the top proposal per still before
  inspecting overlay results. Another 14 random stills from different
  rallies were reviewed in court context without proposals, from 0.25 s
  after serve_t to 0.25 s before end_t (NumPy default_rng seed 71, rallies
  with more than two seconds of play). Two overlapped the regular grid.
  Only four of these 14 had a clearly attributable ball. They carry
  `random: true` and are also reported separately.
- **Easy** is a predefined visual subset within the labelled samples. The
  ball centre must be at proxy row 190 or lower in the picture, clear of
  most back glass and skyline clutter. The time must be at or after
  the original fused serve_t. This rule can include fast smashes and wall
  rebounds and exclude high lobs and ordinary shots at the far end.

**Training overlap.** Fused IDs change when rallies are removed or merged.
For example, fused R075 is raw r078. The sets were sampled by fused number,
so they only partly coincide with their intended raw verifier splits.
Each label file maps frozen fused IDs to raw IDs by matching the original
start times. The benchmark also reports easy samples from rallies outside
the original verifier training split (including verifier validation).
These are 6 of 10 development rallies and 17 of 36 validation rallies.
The validation label positions were chosen without overlay predictions,
including on rallies previously seen by the verifier.

The proposal generator was independent of the tracker. On proxy frame n,
take the minimum of three green-channel differences from the frames two
steps before and after and a 13×13 local mean. Smooth with a 5×5 Gaussian
(σ = 1), divide by 0.08 plus the local 39×39 fraction changing by more than
9 levels since frame n−2, and rank maxima. Inspect the centre of a crop
at each proposal and keep only visually identifiable ball candidates.
Motion streaks, other courts and spare balls can still cause label errors.

**Interpretation.** This estimates marker accuracy conditional on visible
evidence. Isolated bright motion is overrepresented. Missing labels include
out-of-frame lobs, visually ambiguous frames and missed proposals. Neither
set measures the fraction of entire shots tracked, false markers when the
ball is absent, or accuracy on other matches. The verifier used its
validation split for model selection. Adjacent samples are correlated and
the independent random sample is small. Even a very high score here cannot
establish 99% reliability across play.

## Original baseline

Measured with the overlay, match and tracks at `b4faaf5`.

| Set | Labelled | Marker shown | Within 12 px | Within 24 px |
|---|---:|---:|---:|---:|
| Development | 101 / 300 | 85.1% | 49 | 62 |
| Development easy | 67 | 98.5% | 37 | 47 |
| Validation | 244 / 758 | 98.8% | 127 | 171 |
| Validation easy | 211 | 98.6% | 105 | 145 |
| Validation random stills | 4 / 14 | 100% | 1 | 3 |
| Development easy outside verifier training | 47 | 97.9% | 29 | 35 |
| Validation easy outside verifier training | 87 | 98.9% | 47 | 63 |

## Random blind set (ball_random.json)

`data/<match>/labels/ball_random.json`, built by `pipeline/ball_labels.py` without any tracker
output (no ball.json, tracks.json or ball caches as inputs; the sheets never show the marker).

**Sampling.** Rallies already used by `ball_stills.json` or `ball_validation.json` are excluded.
The live window of a rally is serve_t (start_t without a serve) to end_t. NumPy default_rng
(seed 20261217) shuffles the rallies, and the first rallies covering 40% of live seconds form the
**tune** split; the rest form **test**. Each split draws proxy frames k uniformly without
replacement from ceil(25 t0)..floor(25 end_t) (350 tune, 550 test); t = k/25. The test split
stays blind: tune it on `tune` only.

**Proposals.** From proxy frames k-1, k, k+1 only: blobs of max(G, R) brighter than both
neighbours, the same for yellowness min(G, R) - B, and small top-hat blobs that moved. Scores use
the blob contrast, reduced for crowded motion and for blobs thicker than 6 px (so a long streak
is not penalised), and ×0.4 inside a player box padded by 10% (players stage,
`work/<m>/players.json`, interpolated to t). Proposals on one body are at least 10 px apart. The
top 10 are shown. On the 244 positioned validation stills, a shown proposal lies within 10 proxy
px of the label in 70.9% (top 1), 93.9% (top 5) and 95.9% (top 10) of frames, and 97.1% within
14 px (some old labels sit off a streak's centre).

**Protocol.** Each sheet is `sheets/<id>_over.png` (frame k at proxy scale, 80 px grid, numbered
proposals) and `sheets/<id>_crops.png` (64×64 px crops of k-1 | k | k+1 at ×2). Labellers write
`answers/<batch>.json` entries `{id, answer, proposal, approx, confidence, note}`; `answer` is
`proposal` (number N = index N-1 in `proposals.json`), `none` (our ball not visible; another
court's ball does not count), `ambiguous`, or `unlisted` with a rough `approx` in proxy px.
`ball_labels.py refine` renders `refine/<id>.png` for each unlisted answer (80×80 px around
approx, ×5, k-1 | k | k+1, ticks every 2 px at pixel centres); answers go to
`answers/refine_<batch>.json` as `{id, answer: point|none|ambiguous, xy, note}`.

**Zoom pass over "none".** First-pass labellers missed tiny far-court balls (2–4 proxy px near
the far baseline and back glass) in the 1280×720 overview, so the samples merged as `none` get a
second blind look. `ball_labels.py zoom [--ids ...] [--status none] [--split tune|test|all]` reads
the merged statuses in `ball_random.json` and, from the saved frames only, writes
`zoom/<id>_far.png` (proxy x 300..980, y 0..330: far glass, far baseline at y ≈ 175, net at
y ≈ 230–265 and the air above; y starts at 0 because lob labels reach y 7; ×1.5, 1060×1062 px, 1.13 MP)
and `zoom/<id>_near.png` (y 320..720, full width, ×1, 1320×872 px, 1.15 MP). Each sheet shows frame k
above a motion map: max(G, R) of k minus the larger of k-1 and k+1, clipped at 0, stretched to
its 99.95th percentile (at least 12 levels) and drawn orange-to-yellow over a dimmed grey copy of
k. Edge ticks are proxy px every 20, labelled every 40, at pixel centres. Answers use the refine
format in `answers/refine_<batch>.json` (`point` with `xy` in proxy px).

**Merge rules.** A labeller is the entry's `labeller` field, otherwise the answer file name up to
its first "." (`b03.json` and a rerun `b03.rerun1.json` are one labeller). Files are read
oldest first by modification time, so the newest file wins per (labeller, id); the newest refine
file wins per id. A proposal answer gives the proposal centroid, and a refined `point` gives
`xy`. An `unlisted` answer without a refinement stays `unlabelled`. A refine entry for a sample
whose first-pass answers are all `none` is a zoom-pass answer: `point` makes it `ball` with
`how: "zoom"`, `ambiguous` makes it `ambiguous`, and `none` keeps it `none`; its label reads
`zoom:...`. It never overrides a first-pass `proposal`, `unlisted` or `ambiguous` answer, and a
none-versus-ball disagreement stays `ambiguous`. With two or more labellers,
the sample becomes `ambiguous` (and is listed under `agreement.disagreed_ids`) when one says
ball and another none, when positions are more than 6 proxy px apart, or when only some say
ambiguous. Agreeing positions are averaged. u, v are source px (proxy × 1.5). Statuses are
`ball`, `none`, `ambiguous` and `unlabelled`.

**Human audit (overrides every agent).** The user is the ground truth. `answers/human_audit.json`
is a JSON object (`labeller: "human"`, `method`, `frames`, `extra`); answer files that are not a
list of entries with an `answer` (this file, `audit_none_marker.json` and other notes) are not read
as agent answers. The user watched ±1 s proxy clips with the tracker marker of `tracks.json` at
commit `7c984ff` drawn as a ring and judged the ring at frame k. Merge recomputes that marker at
t = k/25 with `scripts/ball-marker.mjs` (current `match.json`, which differs from 7c984ff only in
its provenance timestamp; `tracks.json` from `git show 7c984ff:...`, cached in
`balllab/ref/`). A human answer replaces the agent result for its sample, and the agent labels
stay in `labels` next to a `human:...` entry:

- `yes` → `ball` at the audited marker position (`how: "human_marker"`). These samples measure
  presence: the human verified the ball is there, but the position is the marker's, accepted as
  within about one ball width. They cannot fail the ≤24 px test for a marker identical to
  7c984ff's.
- `elsewhere_at` → `ball` at the clicked `xy`, proxy px (`how: "human_click"`, about ±5 px).
- `none` → `none`; `unclear` → `ambiguous`.
- `extra` entries with `answer: "ball"` → `ball` at the audited marker (`how: "human_marker"`).
  `frames` entries win over `extra` for the same id. A `yes` without a marker stays `unlabelled`.

`human.changed_from_agents` in `ball_random.json` lists each sample whose status the human changed
(`ball moved`: a ball more than 6 proxy px from the agent position).

**Adjudication strips (tracker-assisted).** To calibrate agent adjudicators against the human,
`ball_labels.py strips [--ids ...] [--tracks <sidecar>] [--out <dir>]` writes one PNG per sample
(1204×952 px, 1.15 MP). Each PNG shows a 3×3 grid of proxy frames k−20, −15, …, +20 (0.2 s apart).
Each crop is a 200×140 proxy px window centred on the frame-k marker (the frame centre without
one) at ×2. The tracker marker is a thin ring (orange; red at k, whose crop has a red border).
"marker off crop" marks a ring outside the window. A header shows a full-frame thumbnail of k with
the crop window and ring. Without `--ids`, it renders the human audit's frames. The default tracks
are those of 7c984ff, which the human saw. A marker in the wrong place puts the real ball outside
the crops, so only the thumbnail shows it. These strips show the tracker, so they are not blind:
use them to adjudicate or audit only, never to make blind labels.

**Metric** (`--random`, per split). On `ball` samples, the marker is within 24 source px
(primary) or 12 px; a missing marker is a miss. A marker more than 24 px away (wrong place) is
counted separately from a missing marker. On `none` samples, the false marker rate is the share
with a marker drawn. Every rate has a Wilson 95% interval. The match and practice phases are
reported separately, along with the ambiguous and unlabelled counts, which are not scored.

```sh
.venv/bin/python pipeline/ball_labels.py sample
.venv/bin/python pipeline/ball_labels.py sheets --split tune
.venv/bin/python pipeline/ball_labels.py refine            # after the answers
.venv/bin/python pipeline/ball_labels.py merge
.venv/bin/python pipeline/ball_labels.py zoom                # second pass over "none", then merge again
.venv/bin/python pipeline/ball_labels.py strips --out work/court7_2026-12-16/balllab/strips_audit  # human-audit ids
node scripts/ball-bench.mjs data/court7_2026-12-16 --random [--errors]
node scripts/ball-bench.mjs data/court7_2026-12-16 --random --split test   # final check only
```

| Split | Ball | ≤24 px | ≤12 px | None | False marker |
|---|---:|---:|---:|---:|---:|
| Tune | 255 | 248 (97.3%) | 246 (96.5%) | 41 | 1 (2.4%) |
| Test | (pending) | | | | |
