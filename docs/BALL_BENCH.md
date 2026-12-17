# Ball overlay benchmark

Run from the repository root. Omit the sidecar to test the committed tracks.

```sh
node scripts/ball-bench.mjs data/court7_2026-12-16
node scripts/ball-bench.mjs data/court7_2026-12-16 work/court7_2026-12-16/ball.json --errors
node scripts/ball-bench.mjs data/court7_2026-12-16 --validation
```

The benchmark calls `ballMarker(match, t)` from `web/js/balltrail.js`, the rule the
overlay's trail layer draws by, and records the centre of its circular marker at a
labelled proxy frame time. Both the solid
marker and the uncertain ring count. Coverage is the fraction with a marker,
and accuracy counts missing markers as failures. The two tolerances are 12 and
24 source pixels (8 and 16 px in the 720p proxy). The stricter tolerance is
close to one marker radius on a 960 px wide display. The benchmark exercises
the rally gate, interpolation and gap handling. It does not test browser clock
drift, the trail shape, 3D coordinates or physical events.

Rules for ball overlay changes:

- Benchmark the actual marker at proxy frame times, as this script does. A one-frame timing error
  matters.
- Use `image_conf` / `image_run` for the v4 video marker, and `conf` / flight for 3D work.
- Fused rally ids can differ from raw rally ids, so match evaluation samples to rally windows by
  timestamp, not by id.

## Labels

Each sample in `data/<match>/labels/ball_*.json` records a rally and time.
The proxy frame number is round(25 t). Coordinates u,v use source pixels
(1.5 times proxy coordinates). Samples without coordinates remain in the
manifest to show the selection rate, and are excluded from all scores.

- **Development** uses 30 equally spaced interval midpoints per rally in the
  ten fused rallies with the same numbers as the verifier holdouts (match_config `ball.verifier_holdout_rallies`). Reviewed up to four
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

`data/<match>/labels/ball_random.json`, built by `tools/ball/labels.py` without any tracker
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
`tools.ball.labels refine` renders `refine/<id>.png` for each unlisted answer (80×80 px around
approx, ×5, k-1 | k | k+1, ticks every 2 px at pixel centres); answers go to
`answers/refine_<batch>.json` as `{id, answer: point|none|ambiguous, xy, note}`.

**Zoom pass over "none".** First-pass labellers missed tiny far-court balls (2–4 proxy px near
the far baseline and back glass) in the 1280×720 overview, so the samples merged as `none` get a
second blind look. `tools.ball.labels zoom [--ids ...] [--status none] [--split tune|test|all]` reads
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

**Human audit (overrides every agent and adjudicator).** The user is the ground truth. Every
`answers/human_*.json` (`human_audit.json`, a later `human_test.json`, ...; any other file with
`labeller: "human"` too) is a JSON object (`labeller: "human"`, `method`, `frames`, `extra`,
optional `tracks_rev`); files are read oldest first and a later file wins per id. Answer files that
are not a list of entries with an `answer` (these files, `audit_none_marker.json` and other notes)
are not read as agent answers. A human file's `yes` answers are placed at the ring of `tracks.json`
at its `tracks_rev` (default `7c984ff`, what `human_audit.json` was judged on): a file judged on
the frozen strips or clips must set `"tracks_rev": "4d242ac"`; merge warns when a file other than
`human_audit.json` has none. The user watched ±1 s proxy clips with the tracker marker of `tracks.json` at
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
`tools.ball.labels strips [--ids ...] [--tracks <sidecar>] [--out <dir>]` writes one PNG per sample
(1204×952 px, 1.15 MP). Each PNG shows a 3×3 grid of proxy frames k−20, −15, …, +20 (0.2 s apart).
Each crop is a 200×140 proxy px window centred on the frame-k marker (the frame centre without
one) at ×2. The tracker marker is a thin ring (orange; red at k, whose crop has a red border).
"marker off crop" marks a ring outside the window. A header shows a full-frame thumbnail of k with
the crop window and ring. Without `--ids`, it renders the human audit's frames. The default tracks
are those of 7c984ff, which the human saw. A marker in the wrong place puts the real ball outside
the crops, so only the thumbnail shows it. These strips show the tracker, so they are not blind:
use them to adjudicate or audit only, never to make blind labels.

**Tracker-assisted adjudication (any split; used on test).** Frames where the blind label and the
frozen tracker disagree (`balllab/contested_test.json`) get ±0.8 s strips drawn with the marker of
the frozen `tracks.json` at `4d242ac` (`tools.ball.labels strips --tracks
work/<m>/balllab/ref/tracks_4d242ac.json`). Two independent adjudicators, A and B, answer each
strip in `answers/adj_<group><A|B>.json` (for example `adj_1A.json`, `adj_1B.json`), a JSON list
of `{id, answer: yes|elsewhere|none|unclear, xy: [x, y] proxy px or null, note}`. Merge reads the
files oldest first (a later file wins per adjudicator and id), recomputes the frozen marker at
t = k/25 with `scripts/ball-marker.mjs` (`tracks.json` from `git show 4d242ac:...`, cached as
`balllab/ref/tracks_4d242ac.json`) and, for each sample both adjudicators answered:

- both `yes` → `ball` at the frozen marker (`how: "adjudicated_marker"`; `ambiguous`, reason
  `no marker`, if no marker is drawn at k);
- both `none` → `none`;
- both `elsewhere` → `ball` at the mean of the two `xy` when both gave one and they are within
  12 proxy px of each other (`how: "adjudicated_click"`), otherwise `ambiguous` (reason
  `elsewhere position`);
- any `unclear`, or two different answers → `ambiguous` (reason `adjudicators disagree`), and the
  sample goes to `work/<m>/balllab/human_queue.json` (`id`, and `answer`, `xy`, `note` of A and B)
  for the user.

A sample with only one adjudicator's answer is not adjudicated (`one_only`). The adjudication
overrides the first-pass and zoom result (labels `adjA:...`, `adjB:...`; the reason goes to
`adj_reason`), and a human file overrides the adjudication. `agreement.adjudicators` in
`ball_random.json` (and the merge output) gives the number with both answers, agreed (by answer),
disagreed (by type: the answer pair such as `none/yes` or `unclear/unclear`, or `elsewhere
position`), `one_only` and the human queue ids; `adjudication.changed_from_agents` lists what it
changed. Unknown ids and answers outside the four are listed under `invalid_answers`. `adjcal_*`
files (adjudicator calibration runs against the human audit) are never merged. These labels are
not blind: the adjudicators saw the tracker. `ball-bench.mjs --random` prints the ball samples and
the ≤24 px rate per `how` (proposal, refined, zoom, human_*, adjudicated_*) and the rate without
the `adjudicated_*` samples, so results can be reported with and without them.

**Metric** (`--random`, per split). On `ball` samples, the marker is within 24 source px
(primary) or 12 px; a missing marker is a miss. A marker more than 24 px away (wrong place) is
counted separately from a missing marker. On `none` samples, the false marker rate is the share
with a marker drawn. Every rate has a Wilson 95% interval. The match and practice phases are
reported separately, along with the ambiguous and unlabelled counts, which are not scored.

```sh
.venv/bin/python -m tools.ball.labels sample
.venv/bin/python -m tools.ball.labels sheets --split tune
.venv/bin/python -m tools.ball.labels refine            # after the answers
.venv/bin/python -m tools.ball.labels merge
.venv/bin/python -m tools.ball.labels zoom                # second pass over "none", then merge again
.venv/bin/python -m tools.ball.labels strips --out work/court7_2026-12-16/balllab/strips_audit  # human-audit ids
.venv/bin/python -m tools.ball.labels merge               # + adj_*.json -> balllab/human_queue.json
node scripts/ball-bench.mjs data/court7_2026-12-16 --random [--errors]
node scripts/ball-bench.mjs data/court7_2026-12-16 --random --split test   # final check only
```

| Split | Ball | ≤24 px | ≤12 px | None | False marker |
|---|---:|---:|---:|---:|---:|
| Tune | 255 | 248 (97.3%) | 246 (96.5%) | 41 | 1 (2.4%) |
| Test | 406 | 397 (97.8%) | 397 (97.8%) | 60 | 6 (10.0%) |

Tune is human-audited and was used to tune `4d242ac` (it was 245/255, 96.1%, and 2/41 false markers
at `7c984ff`). Test was scored once, on the frozen `4d242ac`, after all tuning.

### Final result on test (frozen 4d242ac)

- Visible ball, marker within 24 px: 397/406 = **97.8%** [95.8, 98.8] (within 12 px: the same 397).
  Match 279/284 = 98.2%, practice 118/122 = 96.7%.
- False marker on no-ball frames: 6/60 = 10% [4.7, 20.1].
- Ambiguous: 84/550 (15%), mostly racket contact and lob tops. These are not scored, so the result
  does not cover them.

**How the test labels were made.** Blind first pass and zoom pass as above. The 135 frames where
the blind label and the frozen tracker disagreed were judged by two independent AI adjudicators on
±0.8 s strips that show the frozen marker. The 21 frames where the adjudicators disagreed are
excluded as ambiguous and queued in `work/<m>/balllab/human_queue.json`; the user has not judged
them.

**Caveats.**

- Optimistic: 99 adjudicated `yes` labels sit on the marker by construction (tracker-assisted).
- Pessimistic on coverage: blind-only labels give 298/299, because blind labellers skip the hard
  far balls.
- If all 21 disputed frames were tracker hits, the result would be 418/427 = 97.9%.
- The older sets were biased: `ball_validation.json` labelled only the detector's top proposal
  (244/758 frames). Its small "marker 13 px above the label" errors were label off-centring:
  `tools.ball.diag --bias` found no systematic offset.

**Test errors (9 misses, 6 false markers).**

| Class | Frames | Count |
|---|---|---:|
| Jump to an off-court object (hall, neighbouring court, light) | misses te0363, te0662, te0746 (786–1552 px off); false markers te0633, te0806, te0429 (ceiling light) | 6 |
| Fast near-camera streak off-centre or missing | te0399 (74 px), te0853 (48 px), te0758 (missing) | 3 |
| Missing at the hand or contact | te0846 (contact), te0373 (pre-serve ball in the server's hand: arguably correct, a held ball is not marked), te0642 (possible dead ball near the camera) | 3 |
| Spare or rolling ball marked | te0465, te0725 | 2 |
| Ball below the bottom edge, marker pinned there | te0772 | 1 |

99% on test needs at most 4 misses of 406. That means removing at least 5 of the 9, across at
least two classes that each need separate work. The whole tune round bought 3 errors of 255, and
per-frame off-court rules were net-negative. See
`meta/sessions/2026-12-17-ball-overlay-blind-benchmark.md`.

#### Detector ceiling on the TEST misses

`python -m tools.ball.diag --labels .../ball_random.json --ids <errors> --limit-px 24` checks, per miss, whether a
tracker candidate sat on the labelled ball. Of the 9 TEST misses, 4 had no usable candidate
(te0642, te0662, te0746, te0853), 3 had one below the 0.44 verifier cut (te0373, which is a held
ball and correct by policy, te0758, te0846), and 2 were decoder choices (te0363, te0399). A perfect
decoder and cut would reach at most 401/406 = 98.8%; going further needs a better detector.
