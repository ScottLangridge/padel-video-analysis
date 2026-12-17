# Player tracking

`pipeline/players.py` tracks the 4 players over the full match and writes
`work/<match>/players.json`. The fusion stage turns it into the `players` group of the tracks sidecar
(docs/SCHEMA.md §10) and fills `players[].team` and `players[].appearance` (§4).

```
.venv/bin/python pipeline/players.py all              # every stage, skipping fresh ones
.venv/bin/python pipeline/players.py detect --start 1500 --dur 60   # benchmark slice
.venv/bin/python pipeline/players.py check --times 1500,3000        # check images at given seconds
```

`--match` defaults to the only `data/<m>/match_config.json` (or `$PADEL_MATCH`); per-match paths
and overrides are read through `pipeline/config.py`. Naming a stage always reruns it. `all` reruns a
stage only when its input is newer than its output (`tracklets` also when `calibration.json` is:
it recomputes the foot points; the detect-time on-court filter at 1.6 m still used the calibration
of the detection run, so a large calibration change needs a re-detection).
Detection and appearance write one file per 60 s chunk, so an interrupted run resumes where it
stopped.

## Stages

| stage | input | output (in `work/<match>/players/`) | cost (this match) |
|---|---|---|---|
| `detect` | source video | `det/c<start>_<dur>.npz`: boxes, confidence, foot point in court metres | 97 min wall, 2 workers x 2 threads on a machine shared with other jobs (load 15 to 20), 4.6 frames/s |
| `appearance` | source video + `det/` | `app/*.npz`: colour descriptor per box; `background.png` | ran alongside `detect`, finished 2 min after it |
| `tracklets` | `det/`, `app/` | `tracklets.npz` | a few seconds |
| `identify` | `tracklets.npz` | `identities.json`: owner per detection, line-ups, changeovers | ~1 min |
| `export` | all of the above | `../players.json` | seconds |
| `check` | `players.json` | `check/check_*.jpg` | seconds |

### 1. Detection (5 Hz)

* `ffmpeg -ss <chunk> -i <source> -vf fps=5,crop=W:H-crop_y0:0:crop_y0` piped as raw BGR, so there
  is no OpenCV seeking. The crop drops the rows above both tiles.
* **Two tiles**, because the far players are 50 to 90 px tall and the near ones are 100 to 500 px.
  `derive_tiles` computes them from the calibrated camera: `far` = the image box of the far half
  (court + 0.6 m, ground to 2.3 m) at native resolution; `near` = the full width from the head of a
  player at the net down to the frame bottom, scaled by 0.4. `data/<match>/match_config.json`
  `detect` can pin them; this match pins the values its cached detections were made with:
  * `far`: x 560..1360, y 100..420 at native resolution (imgsz 800);
  * `near`: x 0..1920, y 250..1080 scaled by 0.4 (imgsz 768); crop_y0 100.
  (Derived for this camera: far 537..1363 x 145..421, near from y 208, crop_y0 145.) New detection
  chunks record their tiles, and loading refuses chunks made with other tiles.
  A box touching an inner tile edge is dropped (the other tile sees the whole person). Duplicates
  across tiles are removed by NMS (IoU 0.5, or 80 % of the smaller box inside the other), and the
  far tile wins.
  On a 20 s test, near scales 0.5, 0.4 and 0.33 found exactly the same near-half players; 0.4 keeps a
  margin for players right at the net.
* **Model**: yolo11n, person class only, confidence ≥ 0.20, run through its **OpenVINO** export
  (`work/models/yolo11n_openvino_model`, created on first use). OpenVINO gives the same boxes as
  torch and is about 10x faster on this CPU (torch: 1.2 s + 2.1 s per frame for the two tiles under
  load; OpenVINO: 0.09 s + 0.14 s). yolo11s would cost 3x more and was not needed: the misses are
  occlusions, not small far players.
* One YOLO object per tile: an ultralytics predictor keeps the image size of its first call, so
  sharing one between tiles of different sizes silently letterboxes the second tile to the first
  tile's size.
* Two worker processes, each pinned to half of the logical CPUs (OpenVINO sizes its thread pool to the
  affinity mask; unpinned workers oversubscribe the machine).
* Foot point = bottom-centre of the box, projected to the ground with the lens-aware
  `model.court_from_px`. A box cut by the bottom of the frame (the near metre in front of the near
  glass is not visible) has no feet: its position is where the viewing ray through the box top meets
  z = 1.75 m (`model.court_from_px_at_height`). This is approximate (arms up, crouching), so those
  samples are noisier.
* Boxes whose feet are more than 1.6 m outside the court are not stored.

### 2. Appearance

A separate pass so the descriptor can change without rerunning YOLO (decoding costs ~0.1 CPU-s per
frame, YOLO ~1 CPU-s). The camera is fixed, so the per-pixel median of 31 frames spread over the
match is a clean background (`background.png`). For each box, two regions (torso 18..48 % of the box
height, legs 50..70 %, central 60 % of the width) keep only **foreground** pixels (max channel
difference to the background > 28). Each region gives an L1-normalised histogram:

* 12 hue bins for clearly coloured pixels (BGR max - min ≥ 60), and
* 6 brightness bins (V edges 45, 75, 110, 145, 185) for the rest,

plus the mean Lab colour. Without the background mask, the blue court between the legs and around
small far players took 60 to 90 % of every histogram. The chroma test and the fine brightness bins
exist because the blue court tints everything here: a black shirt measures BGR ≈ (54, 32, 22) and a
dark olive one ≈ (98, 77, 64). Both are "blue" by hue with HSV saturation above 100, but their
absolute chroma is low (32 and 42) and their brightness differs (V 54 vs 98).

The detection rows and the appearance rows are aligned (same order) per chunk.

### 3. Tracklets

Association happens in **court metres**, not pixels: there are rarely more than 4 to 6 people on the
court and the camera is calibrated, so one speed gate fits both ends (1 m is ~10 px at the far end
and ~60 px at the near end). This replaces ByteTrack/BoT-SORT: those solve crowded pixel-space
tracking, which this is not, and their pixel IoU gates do not fit the 6x scale change between ends.

* Court positions are recomputed from the cached boxes in this stage, so a calibration change needs no
  new detection.
* Filter: feet within 0.6 m of the court; box height 0.45..2.5x the height of a 1.75 m person at that
  spot (from the 3D camera). The lower bound removes people behind the glass whose feet are hidden
  and so project into the court. The upper bound is loose because right below the camera a player
  seen from above is up to ~1.7x the vertical extent of a 1.75 m pole at the feet (an upper bound of
  1.6 rejected a clearly visible near player).
* Duplicates in a frame (< 0.35 m apart) keep the most confident box.
* Constant-velocity prediction, Hungarian matching on distance, gate 0.8 m for one frame plus 1 m for
  each missed frame (max 3.5 m). A track survives 5 missed frames (1 s).
* **Conservative**, three rules end a tracklet:
  1. its match is not clearly the best: swapping detections with another track, or taking a free
     detection, costs less than 0.5 m extra;
  2. it lost its detection while its box overlapped someone else's (probably hidden behind them;
     coasting through would pick up the wrong person afterwards);
  3. after tracking, a tracklet is split where its colours change: the mean descriptors of the 8 clean
     detections before and after a point differ by more than 0.6 (a swap that rules 1 and 2 missed).
  The identity stage relinks the pieces. A short tracklet is cheap; one that silently swaps players
  is not.
* Detections within 0.8 m of another person or whose boxes overlap are marked not `clean`: their
  colours mix, so they do not count for appearance.

### 4. Identities, teams, changeovers

1. Each tracklet's colour descriptor is the weighted mean over its clean detections (weight =
   confidence x box-size factor).
2. **End periods** (no identities needed). Between changeovers every player stays on one half.
   Nothing assumes how often that happens: the standard rule changes ends after every odd game
   (periods of 1-2 games, ~2-8 min); this group changed only at set breaks. Each 10 s bin gets the
   summed descriptor of its near-half and of its far-half detections. A candidate boundary compares
   the 90 s before it with the 90 s after it, skipping 20 s on each side (the changeover walk):
   * `same` = min(near change, far change): the colours of **both** halves change (all four
     players move, or one per half when partners rotate). Same-half comparisons only, so the
     lighting difference between the ends does not matter.
   * `swap` = mean over halves of (same-half change − change against the *other* half after the
     boundary). At a changeover the players who left a half reappear on the other one, so `swap`
     is positive (0.38 and 0.25 here). A warm-up layer coming off (`same` 0.49 at 550 s) or people
     leaving the court in a set break (0.45 at 3830 s) changes the halves without a swap: `swap`
     −0.27 and −0.05.
   Boundaries are taken greedily, strongest first, while `same` ≥ 0.55 and `swap` > 0, at least
   90 s apart; each accepted boundary clips the windows of its neighbours, so a short period is
   compared only with itself. Here: 1840 s (0.76) and 3930 s (0.82). `tests/pipeline/test_periods.py`
   interleaves set-1 and set-2 footage in ~2 and ~4.5 min blocks: all 9 joins are found within 20 s
   and nothing else (the earlier fixed 3-min-window version found 2 of the 9).
3. **Seeds**. Within a period each half holds exactly 2 players. The tracklets ≥ 3 s of that half are
   clustered agglomeratively (average linkage, sum of the Hellinger distances of the two regions).
   Hard constraints: tracklets that coexist cannot be the same person, and consecutive tracklets of a
   cluster must be reachable at 7 m/s (+1.5 m slack). Merging stops at 0.55, and the 2 biggest
   clusters are kept. The periods' clusters are then linked to 4 identities by **appearance only**,
   longest period first: a Hungarian assignment of the period's 4 clusters to the identities, each
   compared with that identity's prototype on the same half where one exists (the same player seen
   on that half in another period). **Nothing is assumed about teams**: partners rotate for set 3 in
   this match (P1+P2 vs P3+P4 becomes P1+P4 vs P2+P3).
4. **Refinement** (5 rounds). Every tracklet, longest first, goes to the cheapest player among those
   it can join: free over its span (an overlap of up to 3 s at either end is trimmed: a person seen
   twice, or a tracker hand-over) and reachable from that player's neighbouring tracklets.
   `cost = appearance + 0.5 x team inconsistency`.
   * *Appearance* is the distance to the player's **local prototype for that half**: that player's
     tracklets within ±8 min, on the same half. Far players are smaller, blurrier and lit
     differently, and clothes change.
   * *Team inconsistency* is the fraction of the tracklet's samples where the candidate's partner is on
     the other half, or an opponent is on the same half. Partners are re-estimated **per end period**
     from the previous round (the pairing under which partners share a half), so they can change
     between sets.
   * Accepted when appearance ≤ 0.95 and either cost ≤ 0.6 or cost < 0.85 x the cost of every other
     player. The ratio uses the team-adjusted cost because that is what separates the black and the
     dark-olive tops (different teams). Their brightness varies with the position on the court, so a
     black top at mid-court looks like the olive one at the back.
   * **Elimination** (exactly 4 players): an unmatched tracklet ≥ 2 s goes to the only player who was
     absent during its span in the previous round, if the other 3 were present for at least half of
     it and the team layout agrees. This is how new clothes get picked up.
   * **Motion continuity**: a still unmatched tracklet goes to a player when it continues that
     player's track (gap ≤ 2 s, distance ≤ 0.7 m + 4 m/s x gap), its colours do not contradict
     (≤ 0.95), and no other player fits that way.
5. **Line-ups and changeovers**: per end period, the pairing whose partners share a half (and whose
   opponents do not) and which pair is near. Consecutive periods with the same line-up merge. A
   changeover is the switch between two line-ups. Its interval runs from the last sample with the old
   near pair both on the near half to the first sample with the new near pair both there, searched
   between the midpoints to the neighbouring boundaries. **Line-up boundaries are the changeover
   ends** (`t_to`), not the 10 s bins: the old line-up holds until the new near pair is in place.
   `pipeline/config.py sync-changeovers` records these changeovers in `match_config.json`; that
   record is the one changeover time every stage uses (`lineup_rules.changeovers`, `lineup_rules.lineups`).
6. **Naming** uses the Astra overview's own facts (`data/<match>/astra/overview.json`), so fusion
   with its hitter labels needs no mapping: each overview player has `start_end` (near/far) and
   `start_position` (left/right, camera view). The identity in that place during the 2 min after
   the overview's warm-up end (`warmup_end_s`, 537.5 s here) gets that id. Without an overview: P1,
   P2 = near pair, P3, P4 = far pair, each left to right. The names are then checked against the
   overview's clothing words: the lightest, darkest and reddest tops by description vs by the tracked
   torso Lab colour. The result is in `naming.appearance_checks` (all 3 agree here); a disagreement
   prints a warning. Team membership is **per line-up**, never fixed per player:
   in each line-up, team A is the pair that contains P1. `appearance` names the dominant histogram bin
   of the player's near-half prototype ("red-orange top", "very dark top", ...). Under the blue cast
   dark clothes are named by brightness only. `colours` are hex values from the median Lab of clean
   near-half detections.

### 5. Export

Over the global 5 Hz grid (`t = i / 5`, `i = 0..n-1`, matching the schema's `rate_hz` 5):

* Gaps of at most 5 samples (1 s) inside a player's track are linearly interpolated (position and box)
  and flagged `interpolated = 1`; their confidence is half the smaller neighbouring confidence.
* Court x, y get a centred 3-sample moving average within each continuous run.

**Hidden feet.** Before the series are built, the export re-places the boxes of the 4 players whose
feet are hidden (`refine_hidden_feet`; the tracklets stage keeps its rough positions, they only
drive association). The camera hangs ~3.9 m above the near back glass (y = -9.7), which hides feet
in two places:

| where | which boxes | before | after (this match) |
|---|---|---|---|
| frame bottom (near players deeper than y ~ -8.95) | box bottom within 10 px of the frame bottom (YOLO stops 1 to 8 px short; the old 4 px test missed ~380 boxes) | box top on the plane z = 1.75 m: median \|y\| 8.78, i.e. in front of the frame edge, where the feet would be visible | median \|y\| 9.03 (3075 boxes) |
| net tape (far players closer than ~2.8 m to the net) | far box bottom within -2..+3 px of the tape's image row (the tape sags from 0.92 m at the posts to 0.88 m at the centre, `court.net_tape_height`): through the mesh YOLO stops the box at the tape | the tape's ground line: a pile-up at 2.8-3.0 m and almost nothing at 2.0-2.5 m | median \|y\| 2.45 (1955 boxes) |

The position comes from the box top: its viewing ray meets a plane at height z. z is calibrated on
the match itself: the height at which, for boxes whose feet are visible in the 0.75 m band next to
the hidden region, the box-top estimate lands on the feet in the median (2.32 m next to the frame
edge, 1.73 m next to the net; right below the camera the box top behaves like a point well above the
head). The estimate is then clamped to where the feet must be: behind the frame edge (down to the
back glass), or between 0.3 m and the tape's ground line. `params.hidden_feet` records z, counts and
the median \|y\| before and after. These estimates are noisier than visible feet (box-top
estimates of visible feet scatter ±0.5 m near the camera and ±1 m at the far net), but no longer
biased.

**Checked by eye** (court lines and foot points drawn on 12 source frames: serves at both ends, net
exchanges, far-end play): visible feet sit on the projected court lines within ~0.2 m at both ends,
and the calibration's lines match the painted ones. Residual: the box bottom is the foot nearest the
camera, so near players read up to ~0.15 m deeper and far players ~0.15 m closer to the net than
their centre; back players read ~0.5 m closer to the net at the far end than at the near end
(servers median 7.7 vs 8.25 m), part of which is this.

## Output: `work/<match>/players.json` (`padel-players/1`)

```jsonc
{
  "schema": "padel-players/1", "match_id": "...", "rate_hz": 5, "t0": 0.0, "n": 26771,
  "players": {
    "P1": { "team": "A",                    // team in the first line-up only; see "lineups"
            "appearance": "red-orange top, red-orange shorts",
            "colours": {"torso": "#d06030", "legs": "#202020"},
            "descriptor": [...],               // whole-match colour histogram (see Appearance)
            "coverage": 0.83,                  // fraction of samples observed (not interpolated)
            "x": [..], "y": [..],              // court metres, null = missing
            "bx": [..], "by": [..], "bw": [..], "bh": [..],   // box in source px (top-left, size)
            "conf": [..], "interpolated": [0, 1, ...] },
    "P2": {...}, "P3": {...}, "P4": {...}
  },
  "lineups": [                               // team membership per end period; boundaries = changeover t_to
    {"t0": 0.0, "t1": 1857.4, "teams": {"A": ["P1", "P2"], "B": ["P3", "P4"]}, "near": "A",
     "pairing_score": 0.998},
    {"t0": 1857.4, "t1": 3917.2, "teams": {...}, "near": "B", ...},
    {"t0": 3917.2, "t1": 5354.2, "teams": {"A": ["P1", "P4"], "B": ["P2", "P3"]}, "near": "A", ...}
  ],
  "changeovers": [ {"t_from": 1822.4, "t_to": 1857.4, "near_before": ["P1", "P2"], "near_after": ["P3", "P4"]}, ... ],
  "on_court_count": [4, 4, 3, ...],          // plausible people on court per sample (after filters)
  "tracked_count":  [4, 4, 4, ...],          // players with a value per sample (incl. interpolated)
  "naming": {"method": ..., "window_s": [537.4, 657.4], "appearance_checks": {...}, "appearance_agrees": true},
  "metrics": {...}, "params": {..., "tiles", "crop_y0"},
  "provenance": {..., "calibration_sha256": "...", "code": "<git short hash>[+dirty]"}
}
```

Every per-sample array has length `n`. For the sidecar, the fusion stage quantises `x, y` (0.01 m),
`bx..bh` (1 px) and `conf` (0.01) and may split spans at long gaps. `interpolated` has no sidecar
column yet; it can go under `ext` or become a column if the UI wants to show it.

## Metrics (court7_2026-12-16)

Full match, 26 771 samples (5354 s at 5 Hz). "On court" = samples where at least 4 people were
detected within ±2 s, outside changeover intervals (25 934 samples: this excludes the breaks when players
leave the court).

| metric | value |
|---|---|
| all 4 players observed (no interpolation), on court | 83.8 % |
| all 4 players with a value (≤ 1 s interpolation), on court | **89.2 %** (86.5 % of all samples) |
| at least 3 of 4, on court | 99.0 % |
| per player, on court (P1..P4) | 93.8 / 98.4 / 99.3 / 96.7 % |
| line-up pairing consistency (partners on the same half, per line-up) | 99.8 / 98.2 / 99.6 % |
| appearance-consistent 10 s windows (P1..P4) | 95.3 / 93.2 / 100 / 86.0 % |
| suspected identity-switch runs (≥ 2 inconsistent windows in a row) | 67 over 4 players |
| raw position jitter (median abs 2nd difference, players near-still) | 0.069 m (near half 0.068, far half 0.070) |
| after 3-sample smoothing | 0.026 m |
| changeovers | 2: 1822.4 to 1857.4 s, 3872.2 to 3917.2 s (Astra overview: ~1837 s, ~3911 s) |

**Appearance consistency** compares each 10 s window of a player's clean detections with that
player's local prototype on the same half. A window counts as inconsistent when another player's
prototype is closer by a margin. It is self-referential (the prototypes come from the same
assignment), so it detects swaps that last seconds, not a wrong identity for a whole period. The low
value for P4 (black top) is mostly confusion with P2 (dark-olive top) at the far end, where the two
look alike; many of these windows are colour noise rather than real swaps (see failure modes).

**Visual checks** (`check/`, plus a crop grid of all 4 players at 24 random times from 600 s to 5330 s):
every visible crop showed the right person (orange, dark olive with headband, white with cap, black
long sleeves), including 15 s after each changeover and in set 3 with the rotated partners. Missing
crops were players hidden or not detected (2 of 96).

## Known failure modes

* **Black vs dark-olive tops at the far end.** Under the blue cast they differ mainly in brightness,
  which changes with the position on the court. The ratio test on the team-adjusted cost separates
  them in most cases. Expect short swaps when the two players are on the same half (set 3 makes them
  partners, so the team term stops helping there).
* **Occlusion swaps.** When two players overlap (net exchanges, crossing at the back), the tracker
  ends both tracklets and identity resumes by appearance. A swap that the tracker and the colour split
  both miss stays until the next tracklet boundary (seconds).
* **Clothing changes.** Warm-up hoodies make the first ~9 min less reliable. They come back through
  elimination and motion continuity, not through appearance.
* **Detection misses.** Players crouched at the far back wall, half hidden by the net posts, or cut by
  the bottom frame edge (the camera covers the near baseline only partly) are missed or get truncated
  boxes (the export places them from the box top, see "Hidden feet"). 1103 tracklets stay unassigned (mostly < 1 s pieces,
  spectators on the edge, ball boys, duplicate boxes).
* **Breaks.** During changeovers and between sets players leave the court through the side doors.
  `on_court_count` drops and the series have gaps; that is correct, not a tracking failure.
* **Period segmentation needs colour changes on both halves.** A changeover in which only one player
  per half changes (a rotation without an end change) is caught only if both halves change by ≥ 0.55.
  A real end change always moves all four players. Periods shorter than ~70 s (window minimum 30 s
  per side plus the guard) cannot be found; a padel game is longer.
* **Refinement can oscillate.** Rounds 3 and 4 still move ~60 tracklets; the final round is used as is.
