# Pipeline

The pipeline turns one fixed-camera match video into `data/<match>/match.json` + `tracks.json`
(docs/SCHEMA.md, `padel-match/3`). Each stage reads files and writes files; nothing is passed in
memory between stages, so any stage can be rerun alone.

## Process a new match

```
python3 pipeline/run.py new --video /path/to/match.mp4 [--match-id ID] [--title T]
python3 pipeline/run.py all --match ID --no-astra     # everything free; rallies without winners
python3 pipeline/run.py all --match ID                # + Astra: prints the cost, asks first
python3 pipeline/run.py status --match ID             # or the app's Pipeline tab
```

Unattended (the `worker` service drives the same commands, one match phase at a time, and asks Scott on
his phone for the calibration, the players, the match facts and the Astra approval): docs/WORKER.md.

1. **`new`** probes the video (ffprobe), writes `data/<id>/match_config.json` (video facts, proxy
   and audio paths, `astra.source`; the id, title and recording times come from the court
   system's file name `CourtN___DD-MM-YYYY___HH-MM-SS___HH-MM-SS...` when it has that form: id
   `courtN_YYYY-MM-DD_HHMM`, the start time keeping two sessions on one court and day apart; a video
   already registered keeps its match's id, so court7_2026-12-16 and court3_2026-12-19 keep theirs),
   copies the Astra prompt templates (`pipeline/prompts/`) to `data/<id>/astra/prompts/`, makes
   the proxies under `work/<id>/proxy/` (360p10, 720p25, 16 kHz wav, all three in one decode of the
   source since 2026-12-22, progress in `work/<id>/progress/proxy.json`; `--no-proxy` leaves them to `all`) and the calibration stills
   (`work/<id>/calib/background.jpg`: median of 15 frames, no players).
2. **Calibration** (once per camera position, docs/CALIBRATION.md "New match"). `new` first tries
   every earlier calibrated match: its guide lines are refined on the new background and the
   landmarks compared with the old homography (`pipeline/calib_setup.py reuse`; <= 3 px RMS = same
   position, <= 6 px = nudged, both reuse the guides). Otherwise the AI first pass proposes the
   landmarks (`pipeline/calib_ai.py propose --match <id>`, one Claude call, ~1 min; saved with
   `"status": "proposed"`) and a person confirms or refines them: `node src/server.js`, open
   `http://localhost:3000/calibrate.html?match=<id>`, drag / click 4+ landmarks (the page draws the
   court through them), Confirm. Or click them from scratch there, or write
   `data/<id>/calibration_points.json` by hand. A proposal is not used until it is confirmed. `run.py calibrate --match <id>` (also run by `all`) turns the points into guides and
   runs `calibrate.py`; check `work/<id>/calib_check/overlay_background.jpg`.
3. **`all`** runs every stage that is missing or stale, in order. Before the first Astra stage it
   prints the calls and tokens it expects (from the match length or the existing plans, minus
   cached answers; recipe in meta/ASTRA.md, about 52 calls / 2.9M input tokens for 90 minutes)
   and without `--yes-astra` or a terminal it stops there (exit 2). `--use-approval` (the worker)
   spends only within the stored approval `work/<id>/astra_approval.json`, else exit 5 before any
   call (docs/WORKER.md "Astra approval"). Each Astra stage then runs
   its free planning (`plan`, `build`), asks its own runner for the paid calls it would make
   (`astra_annotate.py todo`, `astra_endings.py todo`) and confirms that number (`--yes-astra` or
   a "y"); only a runner that reports 0 calls skips the question.
   `--no-astra` skips the Astra stages and the ones that need their output (`astra_merge`,
   `ball`, `shots`): fuse then takes the rallies from `rallies_local` (players + activity, no credits) and
   says nothing about shots, servers, winners or scores. Adjudication (`astra_adjudicate.py`) is
   never automatic: its questions are written per match from the fuse report.

Other forms:

```
python3 pipeline/run.py calibrate --match ID          # points / same-camera guides -> calibrate.py
python3 pipeline/run.py all --match ID --dry-run      # what would run (and the Astra estimate)
python3 pipeline/run.py --match ID --stage fuse       # one stage, always reruns it (repeat --stage)
python3 pipeline/run.py --match ID                    # stale local stages only (never Astra)
```

`run.py` compares content: a stage is **missing** when an output does not exist, **incomplete**
when its own check says so (planned Astra chunks without an answer), **stale** when the content of
its inputs differs from the fingerprint recorded when it last completed (see "Fingerprints" below;
without a usable fingerprint, the old rule: one of its inputs is newer than its oldest output, and
the reason ends in "(mtime rule: ...)"). Local stages rerun when stale. Astra
stages run only when missing or incomplete, never because they are stale (a stale one is
reported; name it with `--stage`), and always behind the cost confirmation. A stage's inputs are
the data its code reads (stage outputs, `match_config.json`, model files) plus its code: its
scripts and every `pipeline/` module they import, derived from the imports (`orchestrator/code_deps.py` `code_inputs`), so
a code change reruns the stage. `calibrate`, `players` and the Astra stages leave their code out
(a re-calibration would invalidate players and ball; players keeps per-60 s-chunk caches; Astra
answers are cached by prompt), and the Astra stages also leave out `match_config.json`; rerun
them on purpose with `--stage`. `players` runs `players.py all` and then `export` on its own, so
a new overview (naming) or config (warm-up end) reaches players.json. The ball stage reruns
`track` (which keeps existing per-rally checkpoints) and `export`. An edit to `match_config.json`
therefore makes every stage after `calibrate` stale except the Astra ones.
`tests/pipeline/test_stage_inputs.py` scans each stage's code for the files it reads and fails
when one is not an input. CV stages use `.venv/bin/python` (CPU
torch, OpenCV, OpenVINO); `model.py`, `fuse.py` (with its `fusion/` package) and `run.py` need only the standard library.
While running, `all` / `--stage` record the current stage in `work/<m>/progress/_run.json`, and the
proxy, players and ball stages their done/total in `work/<m>/progress/<stage>.json` (docs/WORKER.md
"Progress"). `GET /api/status?match=<id>` (src/server.js) serves `run.py status --json --match <id>`: stage
states, output files, coverage, Astra usage (summed over the cached answers), calibration.
Each stage there has `state`, `why`, and, for fresh and stale stages, `rule` (`fingerprint` or
`mtime`) and, when stale by fingerprint, `changed` (the input files whose content changed).

### Fingerprints

When a stage completes (`all`, or a named `--stage`; not `--dry-run`), `run.py` records in
`work/<m>/stage_state.json` (written by `run.py` only; `orchestrator/fingerprints.py`) the size
and SHA-256 of each of its input and output files (globs expanded, code inputs included). The
inputs are fingerprinted just before the stage runs, so an input someone changes during the run
leaves the stage stale; only the files a stage writes into its own inputs (`self_inputs` in the
stage table: shots' pose cache) are taken after it. A same-bytes rewrite (a rerun that writes
identical output, a git checkout or merge, a refactor's touched modules) therefore leaves the later
stages fresh, and a content change of any data or code input makes the stage stale, with the files
named ("inputs changed: pipeline/schema.py"); also when the outputs were rewritten since. A file
whose size and mtime equal the recorded ones keeps its recorded hash without being read: the same
trust the mtime rule placed in modification times, and it keeps `status` (and /api/status) at a
few `stat` calls even with a multi-GB source video. A file whose mtime moved is hashed; when `all`
finds such a file unchanged in a fresh stage it stores the new size and mtime, so the next status
does not hash it again (`status` itself never writes). The mtime rule still decides a stage that
has no record yet (matches processed before 2026-12-19), whose record is unreadable or malformed,
or whose outputs changed since its record while its inputs did not (rewritten outside `run.py`,
e.g. a stage script run by hand); the reason says which. `all`, `--stage` and `accept` hold a
per-match lock (`work/<m>/stage_state.lock`): a second one on the same match exits at once. Astra
stages keep their rule: never re-run because stale, only by name with `--stage`.

**Accepting the current outputs.** `python3 pipeline/run.py accept --match <id> --stage S [--stage S ...]`
records the current fingerprints of the named stages (no default: name each one) whose outputs
exist and are complete, so the outputs count as made from today's inputs and code. It reruns
nothing and costs nothing, and it is how a wrong "fresh" gets in, so accept a stage only with
evidence that its outputs are what the current code makes from the current inputs:

* A golden pass (`scripts/golden.sh check` or `scripts/gate.sh`, identical) after a
  behaviour-preserving change vouches only for what it recomputes (`scripts/golden.py`):
  `astra_merge`, `rallies_local` and `fuse` fully; `ball`, `shots` and `astra_endings` only for
  their last step (`ball.py export`, `shots.py run`, `astra_endings.py merge`), so accept those three
  only when the change touched none of the code of their other steps (ball track, shots pose,
  the endings plan/build/run). In each case the stage must have been current before the change:
  the files `status` names as changed (or newer) must be code the golden pass ran.
* Every other stage (`proxy`, `calibrate`, `activity`, `astra_overview`, `players`,
  `astra_annotate`, and the three above when their other steps' code changed) needs its own
  evidence: a rerun (which records by itself), or proof that the change cannot reach its output.
* Never to silence a stage whose data inputs really changed: run it instead.

## Stages

| # | stage | script | inputs | outputs | cost (court7) |
|---|---|---|---|---|---|
| 0 | proxy | ffmpeg, one pass (in `run.py`) | `video.source.path` | `work/<m>/proxy/match_360p10.mp4`, `match_720p25.mp4`, `audio_16k.wav` (court7: `work/proxy/`, via match_config) | ~3 h (decode-bound) |
| 1 | calibrate | `pipeline/calib_setup.py` + `pipeline/calibrate.py` | `calibration_points.json` or a same-camera match's guides -> `data/<m>/calibration_guides.json`, source frames | `data/<m>/calibration.json` (+ copy in `work/<m>/`), overlays in `work/<m>/calib_check/` | ~1 min |
| 2 | activity | `pipeline/activity.py` | 360p proxy, audio, court region (match_config `activity` or from the calibration) | `work/<m>/activity.csv`, `rallies_candidates.csv` (court7: `work/`) | minutes |
| 3 | astra_overview | `pipeline/astra_annotate.py overview`, `astra_merge.py overview` | 360p proxy, `prompts/overview_*_v1.txt` | `work/<m>/astra/overview_<k>.json`, `data/<m>/astra/overview.json` | 1 call per 45 min |
| 4 | players | `pipeline/players.py all`, then `export` | source video, calibration, match_config, overview (naming, optional) | `work/<m>/players.json` (5 Hz tracks, line-ups, changeovers) | ~1.6 h detect + appearance |
| 5 | rallies_local | `pipeline/rallies_local.py` | activity, players.json, match_config, overview (warm-up end), `rallies_local_model.json` | `work/<m>/rallies_local.json` (in-play windows, no Astra) | seconds |
| 6 | astra_annotate | `pipeline/astra_annotate.py plan` / `run` | activity, overview, players.json, prompts | `data/<m>/astra/chunks.json`, raw answers `work/<m>/astra/chunk_*.json` (cached forever) | Astra credits |
| 7 | astra_merge | `pipeline/astra_merge.py annotations` | cached chunk answers, overview.json, chunks.json, players.json (line-ups), match_config | `data/<m>/astra/annotations.json` (overview.json is merged by the astra_overview stage) | seconds |
| 8 | ball | `pipeline/ball.py track`, then `export` | source video, 720p proxy, calibration, annotations (rally windows + hits), players.json (person boxes), match_config, `pipeline/models/ball_verifier.pt` | `work/<m>/ball/rallies/*.json`, `work/<m>/ball.json` | ~2-4 h full match |
| 8b | shots | `pipeline/shots.py pose`, then `run` | ball.json, players.json, overview (line-ups without players.json), calibration, match_config, source frames (pose) | `work/<m>/shots.json` (per-hit features, type, confidence), pose cache `work/<m>/shots/pose/*.json` | pose ~1-2 h on a loaded 8-thread CPU (cached per rally); rules seconds |
| 9 | astra_endings | `pipeline/astra_endings.py plan` / `build` / `run` / `merge` | annotations, source video, calibration, players.json + overview (line-ups) | `data/<m>/astra/endings.json` (per-rally ending: last hitter, end type, winner, confidence) | Astra credits |
| 10 | fuse | `pipeline/fuse.py` (the `pipeline/fusion/` package, + `score_model.py`) | annotations, overview, chunks, endings, adjudication (or `rallies_local.json` + overview without Astra), calibration, match_config, players.json, ball.json, shots.json | `data/<m>/match.json`, `tracks.json`, `work/<m>/fuse_report.md` | ~5-10 s |

Details per stage: docs/CALIBRATION.md, docs/PLAYERS.md, docs/BALL.md, meta/ASTRA.md. Proxy encode
settings and timings: meta/ENVIRONMENT.md.

The browser plays `video.proxy.path` = `work/<m>/proxy/match_720p25.mp4`. A new match's proxies
are made there (`config.media`: match_config `video.proxy_360.path`, `video.proxy.path`,
`audio.path`). court7's live in the shared `work/proxy/`; for it `fuse` creates the symlink
`work/<m>/proxy/match_720p25.mp4 -> ../../proxy/...` (the server allows symlinks that stay inside
the repo). `match.json` and `tracks.json` are small
(about 2.0 + 5.5 MB), so they are committed.

## shots

`pipeline/shots.py` types each hit from the ball and player data, locally and for free. It writes
`work/<m>/shots.json` (schema `padel-shots/1`). Each row has `id` (the ball flight id), `rally_id`,
`t_astra`, `t` (refined hit time), `astra_type`, `features`, `type`, `confidence`, `reason` and the
`log_odds` of each decision. The doc also holds the `config` it used, the inferred `handedness` and
the type `counts`. Commands:

- `run` (default): builds shots.json and prints the evaluation.
- `eval`: accuracy on the hand labels (tuning, validation, all).
- `pose [--rallies ...] [--workers 4]`: the pose cache. yolo11n-pose (OpenVINO export in
  `work/models/`, imgsz 320) runs on crops of both players of the hitting team, on 7 source frames
  from -0.2 to +0.12 s around each hit. The cache is per rally in `work/<m>/shots/pose/<rally>.json`.
  A rally is redone only when the ball stage moved one of its hits by more than 0.06 s, so a new
  ball.json costs little.
- `sheet --ids a,b`: labelling strips (one row per teammate, 7 frames) in `work/<m>/shots_check/`.

Features per hit (ball.json flights and players.json at 5 Hz):

- **Contact.** The quality-weighted mean of the incoming flight's end and the outgoing flight's
  start; `contact_gap_m` is their distance. They agree within 0.5 m on only about 1 hit in 5, so
  a large gap halves the height evidence. The features also hold the height `contact_z` and the
  floor bounce or wall contact on the hitter's half before the hit.
- **Early bounce** (`ext.before_hit` bounce: the ball bounced after Astra's hit time). The fitted
  path then never reaches the racket. The hit counts as bounced, and height, outgoing and ball-side
  evidence are ignored.
- **The return** (the hit after a serve) has always bounced.
- **Outgoing flight:** speed, vz, elevation, apex of the first piece, and first bounce depth.
- **Hitter.** The player of Astra's team nearest the contact. The contact point re-assigns the
  hitter only for a well-fitted flight with a gap of 1.5 m or less; otherwise Astra's hitter stays.
  The hitter's depth from the net is the strongest single cue: volleys and smashes happen inside
  about 4.5 m, groundstrokes behind 6 m.
- **Side.** `side_offset_m` is the lateral ball offset from the player, signed so that + is the
  player's right when facing the net. `pose_lat` is the extended wrist's offset from the shoulder
  centre in torso lengths, with the same sign.
- **Overhead.** `pose_up_max` is the wrist height above the shoulders in torso lengths
  (about 1 means above the head).
- **Pose is used only for hitters at least 150 px tall** (the near half). Far players are 50-90 px
  tall, and their keypoints made the labelled results worse.
- **Handedness.** For each player, the share of right-side contacts on bounced, non-overhead hits;
  a player is left-handed when n >= 12 and the share is below 0.38. All four court7 players come
  out right-handed.

The rules live in `classify` and the thresholds in `CFG`, each documented in the file. Every
decision is a sum of clipped log-odds terms. The confidence is the product of the decision
probabilities times a flight-quality factor. The order of the decisions:

1. Serve (Astra's serves are reliable).
2. Overhead: contact height, bounced or not, a fast downward outgoing ball, wrist above the head.
   An overhead is a smash if the outgoing ball is fast and down; otherwise a bandeja (víbora is
   folded into bandeja).
3. Lob: outgoing apex or vz.
4. Groundstroke or volley: bounced or not, hitter depth, return.
5. Forehand or backhand: ball side plus pose side, flipped for left-handers.

A flight below quality 0.3 keeps only the depth and pose evidence, or is `unknown` without pose.

**fuse hook.** fuse takes shots.py's type when it is not unknown or serve and its confidence is at
least `config.accept_conf` (0.3). Otherwise it keeps Astra's type. The record is
`shot.prov.type` = {source: "cv", confidence, note with Astra's type}; Astra's type also stays in
`ext.astra_type`. Below the threshold, prov stays `astra` and holds the cv candidate.
`fuse_report.md` counts both.

**Labels** are in `data/<m>/labels/shot_types.json`, schema `padel-shot-labels/1`, with
`{id, type, also_ok, sure, note, split}`. Each was labelled by eye on source frames around the hit.
The `tuning` split has 39 typed labels picked to cover the types; the rules were tuned on these.
The `validation` split comes from a uniform random sample (seed 2026), with 16 typed labels. There
are 23 `unclear` labels (no hit visible in the -0.36..+0.26 s window). They overstate the phantom
rate: the hit audit (fuse, "Phantom hits") re-checked them over ±0.8 s and found 12 of 21 phantoms;
in a uniform sample about 1 hit in 10 is a phantom. shots.py types every hit; fuse scores and
drops phantoms.

Accuracy on the labels (court7, ball.json of 05:13 (v3, part of the rallies re-tracked since),
pose cache complete: 195/195 rallies):

| split | shots.py | Astra | coarse shots.py / Astra |
|---|---|---|---|
| tuning (39) | 32 | 23 | 35 / 24 |
| validation (16) | 11 | 5 | 14 / 7 |
| all (55) | 43 | 28 | 49 / 31 |

With the pose cache at 34/109 rallies the same rules once scored 46 (33 + 13), on an older
ball.json. Side-call variants on the current inputs (all 55 typed labels / the 33 forehand-backhand
labels):

| side call | all | fh/bh |
|---|---|---|
| ball offset + wrist side (`pose_lat`, keypoints >= 0.3), current | 43 | 24 |
| wrist side only when its keypoints are >= 0.5 or >= 0.7 | 43 | 24 |
| `pose_lat_soft` 0.2 / 0.8 / 1.6 (current 0.4) | 43 / 42 / 43 | 24 / 23 / 24 |
| ball offset only (pose off for the side call) | 41 | 22 |
| ball offset only, no pose at all | 40 | 22 |
| wrist side replaces the ball offset where present | 39 | 20 |

Leave-one-out over the choice (pick the best variant on 54 labels, score the 55th): 43/55 among
the first five, 42/55 over all nine; the current rule is picked in 54-55 of 55 folds. So the drop
from 46 is not the pose cache: pose wins 3 side calls and loses 1 against the ball offset alone,
and a keypoint-confidence gate changes nothing (the near-half hitters' wrists are confidently
detected). The current rule stays. run.py lists the pose cache
(`work/<m>/shots/pose/*.json`) as an input of the stage, so a pose run in the background that
changes the cache makes shots stale.

"Coarse" groups forehand/backhand as groundstroke and smash/bandeja as overhead. The validation set
is small (95 % interval roughly 55-95 %). The remaining misses: rebound-only flights, smashes from
the far half (no pose, a weak contact height), and side calls when the ball offset and pose
disagree.

## fuse

Deterministic: the same inputs give byte-identical outputs (`provenance.generated_at` is the newest
input's mtime, not the clock). It tolerates partial inputs: missing player tracks mean no contact
positions and sides from the overview; ball data only where `ball.json` has windows; endings only
for the rallies `endings.json` has answered (`--no-endings` ignores the file, for A/B runs). It
never reads Astra rally ids except to join `endings.json` (by id only, in every step:
`FuseInputs.ending_for`) and `ball.json` (its `ext.rally_id`), so a re-merge that drops or
renumbers rallies only changes the output rallies.

**Without Astra** (no `annotations.json`): the rallies are the `rallies_local.json` windows, the
players, line-ups, ends and changeovers come from players.json and match_config
(`lineup_rules.lineups`), ball events go to the rally whose window holds their time (ball.json's
rally ids are Astra's, not the local windows'), and every rally is flagged `no_astra` with no
shots, server, winner or score (`format.golden_point` null; the score model does not run). The report says so. With
Astra this file is ignored (and not an input of `provenance.generated_at`).

`rallies_local.py`: a logistic in-play score per second from the player tracks (net displacement
of the 4 players over 0.8/2/4 s windows, speed, depth spread) and activity.csv (court motion,
audio onsets, level), standardised within the match, then hysteresis (enter 0.5, stay 0.3,
>= 4 s, gaps <= 1 s merged). Trained on court7's fused rallies (`rallies_local.py train`):
cross-validated over 5 time blocks, AUC 0.94 per second, windows precision 0.95 / recall 0.92
(IoU >= 0.3). During a point players oscillate around their positions; between points they walk
(more 4 s displacement): speed alone does not separate the two. The warm-up looks like play:
set `warmup_end_s` in match_config.json to drop windows before it.

1. **Players.** P1-P4 with the overview's appearance (first sentence; full text and the tracker's
   colours in `ext`). `players[].team` is the starting line-up.
2. **Line-up and ends per rally.** `rally.teams` is Astra's line-up at the rally start (a rally
   before the first line-up's `from_s` gets the first line-up; partners rotate for set 3: P1+P4
   vs P2+P3), cross-checked against the tracker's `lineups` (195/195
   agree). `rally.sides` comes from the player tracks when every player's median half over the
   rally agrees with the line-up, else from the overview (`prov.sides` says which).
3. **Shots and hits.** One shot per Astra hit; Astra's serve results become serve shots
   (`fault`, `let`, `in`) inside one point. Clean-ups: a serve marked `in` that is followed by
   another serve is a fault; hits between a fault and the next serve (the receiver playing back a
   fault) are dropped and listed in `rally.ext.dead_ball_hits`. Astra's `return` and
   `off_the_glass` are situations, not strokes: type `unknown`, Astra's word in `shot.ext`.
   **Hitter:** Astra is reliable for the *team* (it matches the tracks' ends 1339/1339) but not for
   the player within the team (two calls on the same frames agree on the player 71 % of the time).
   Candidates are Astra's player, the other call's player where two calls disagreed
   (`hits[].alternatives`), and for the last hit the endings pass's `last_hitter`. If the
   candidates span both teams, the team is the one nearest to the ball, else the one that keeps
   alternation with the neighbouring hits. Within the team the first rule that decides:
   `serve_depth` (one teammate >= 2.5 m deeper), `ball_contact` (the ball at the hit, from a
   ball-track hit within 0.3 s or else the ball track itself: one teammate within 2.5 m and >= 1.5 m
   nearer), `return_diagonal` (the receiver across the centre line from the server), else `astra`
   (confidence x 0.7) or `astra_higher_confidence` (the two calls disagree: the higher-confidence
   one, confidence x 0.5). `event.prov.player` holds the method, Astra's player and the
   alternatives. `contact_court`/`px` = the hitter's feet from the tracks at the hit time.
   **Sanity checks** (flags in `rally.ext.flags`, lower hit confidence): hitter on the wrong half
   for its team, same team hitting twice in a row, server in front of |y| = 5 m.
   **Phantom hits** (`filter_phantoms`, after the post-point trim; audit in
   `data/<m>/labels/hits_audit.json`, tool `pipeline/hits_audit.py`). Every non-serve hit gets
   `shot.prov.phantom_score` = P(no racket contact near Astra's time), a logistic over four terms
   (`shot.ext.phantom.terms`): Astra's confidence (log(1.02 - c)), the ball flight's quality, the
   seconds to Astra's rally end, and "more than 0.4 s after the endings pass's last hit". The
   weights come from `hits_audit.py fit` (PHANTOM_MODEL in fusion/rallies.py; leave-one-out AUC 0.82), with
   the intercept moved to the uniform phantom rate (10 %), so the scores sum to the expected
   number of phantoms (mean 0.07 over 1093 hits). The score alone drops nothing: no threshold
   drops more phantoms than real hits on the audit (in-sample, >= 0.3: 6 phantoms, 5 real). Use
   it as a weight. **Dropped**: hits >= 1.3 s after the endings pass's last hit when endings is
   >= 0.6 sure and the point ended inside its clip (trim_tail already cuts those > 1.5 s after it
   at >= 0.7 on the right team; this catches the rest). They go to `rally.ext.dropped_hits` with
   score, terms and reason; when they were the rally's last hits the end reason is replaced as for
   trimmed rallies (flag `phantom_tail_dropped`). On the audit labels the drops (with the trim)
   remove 13 phantoms and 3 real hits (precision 0.81, recall 0.41; the 3: a new point's serve
   merged into the rally, two hits where endings named an earlier hit at 0.65-0.68). court7: 17
   hits dropped, 1323 -> 1306.
   **Hit time**: `event.t` is the ball tracker's refined time (the start of the flight from the
   hit) when that flight has quality >= 0.3 and is within 0.55 s of Astra's (1212 of 1306 hits),
   else Astra's; `event.prov.time` = {source, confidence, astra_t, note}. Rallies, shots.json and
   the hitter choice still join on Astra's time.
   **The audit** (court7, 109 hits labelled by eye on contact sheets: source frames -0.8..+0.8 s
   around Astra's time every 0.1 s, crops of the claimed hitter and partner, full frames):
   * uniform sample of 60: 53 by the named player, 1 by the partner, 6 phantoms (10 %, 95 %
     5-20 %). Hitter right 53/54.
   * the shot-type labeller's 23 "no hit visible" hits: 12 phantoms, 7 real with the contact
     0.3-0.55 s from Astra's time (outside that labeller's window), 2 by the partner, 2 unclear.
   * 26 hits after the endings pass's last hit (picked to test the rule): 14 phantoms, 8 real, 4
     unclear; >= 1.3 s after it, 13 phantoms and 3 real.
   * what phantoms are: 21 of the 32 happen in dead ball (after the point: players walking,
     catching or scooping the ball, knocking it back; before a serve: ball bouncing), 6 in play (a
     net player who does not swing, a ball passing the player into the glass), 5 unclear. The
     targeted sets over-represent the dead-ball kind: in the uniform sample it is 2 dead, 2 in
     play, 2 unclear. None is a duplicate a few hundred ms from another hit (closest gap 0.7 s).
   * evidence: Astra's confidence separates best (AUC 0.86 alone; phantoms median 0.83, real
     0.97), then ball flight quality (phantoms 0.76, real 0.98) and nearness to the rally end.
     Weak or useless (AUC 0.55-0.7): the gap between the incoming and outgoing flight at the hit,
     the turn angle there, the hitter's distance to the fitted contact, outgoing speed, verified
     detections within 0.15 s, the in-play score of rallies_local, player speeds. The flight
     model always splits at an Astra hit and pulls both ends to the hitter, so ball.json cannot
     say "no direction change here". A detection-level test (does one ballistic path explain the
     detections across the claimed hit?) in the ball stage (`ball_rally.py` / `ball_flight.py`) is the next step.
   * timing (real hits): |truth - Astra| median 0.20 s, p90 0.45 s, within 0.1 s 24/71; ball
     refined median 0.07 s, p90 0.49 s, within 0.1 s 42/71. The ball time is better in about 2 of 3
     hits and worse mostly where Astra is >= 0.4 s off.
4. **Serve geometry** (`rally.ext.score.serve_geometry`). At the serve (median over the 0.8 s
   before it) the serving team's deeper player is the server when one teammate is >= 1 m deeper
   (the server stands behind the baseline, the partner at the net). The serve side follows from
   the server's x relative to the partner's, oriented per end: near end, the server's right is +x;
   far end, -x. Right = deuce. It is combined (Bayes) with Astra's camera-relative
   `serve_side_camera`, flipped for the far end; on court7 the two agree for 189 of 191 serves.
   Padel facts used below: the first point of a game is served from the deuce side and the sides
   alternate (in a tie-break too), so the side gives the parity of the points played in the game.
5. **Winner and score: the score model** (`pipeline/score_model.py`).
   *Winner evidence* per rally, each source as (winner, stated confidence): `astra` = the chunk
   answer's (last hitter, end reason) rule (`winner` -> the hitter's team; `net`, `out_*`, forced
   or unforced error -> the other team; `double_fault` -> the receivers), else its `winner_team`;
   dropped when those two disagree. `endings` = the endings pass (its winner, else its own rule;
   x 0.6 when its end type, hitter and winner disagree; ignored when the ending was not in its clip
   or the point was already over at the clip start).
   `ball` = the ball track's first contact after the last hit (a bounce in the opponents' half ->
   the hitter won; own half, net or a wall first -> the other team). Sources combine as log-odds.
   *Model:* an HMM per set over score states (games, points; deuce/advantage or golden point;
   tie-break at 6-6) x the set's service order (the 8 orders of the 4 players; prior 0.6 that the
   rotation simply continues from the previous set when the partnerships did not change). Each
   rally is a point won by A or B, or "not a point" (a let, a fault fragment, a warm-up ball;
   prior 3 %, 25 % for a serve-only rally, 90 % for a let). Before each rally up to 2 points nobody
   saw may be inserted: prior 0.05 per gap (plus the time no Astra chunk covered), and the dead time
   itself is evidence: within a game the pause is lognormal with median 8 s (sigma 0.4), a game
   boundary adds 12 s, a missed point adds its duration (11 s) and another pause (measured on
   court7). Emissions: the winner evidence, the observed server against the server the state
   implies (P(right) 0.85, P(partner) 0.12 before calibration), the observed side against the
   state's parity. A set before a set break must end (P(unfinished) 0.02; the last set 0.3).
   *`set_breaks_complete`* (match_config, optional, default false): `true` states that the players
   changed ends at a set break because the set was over (casual matches often change ends only
   there). Then a set that closes at a set break must be complete (P(unfinished) 1e-6), and the
   dead time from its last rally to the changeover is informative like any other gap: a short one
   cannot hold the set's last points, so points nobody saw go where the pauses allow them. Without
   the flag the closing gap carries only the missed-point prior, because a set may end unfinished.
   *Calibration:* two EM rounds (Dawid-Skene style) re-estimate each source's accuracy per
   stated-confidence bin, the server accuracy and the side accuracy per category from their
   expected agreement with the posterior, shrunk to the priors.
   *Format:* advantage and golden point are fitted per set; the per-set log evidence chooses, with
   prior 0.1 that the format changes between sets (`format.golden_point` = the majority,
   `format.golden_point_by_set` the detail).
   *Outputs:* forward-backward marginals (mixed over the service orders by their posterior weight)
   give `winner_team` = argmax and `confidence` = its posterior; `prov.winner_team` keeps every
   candidate (`rule`, `astra`, `endings`, `game_fit`, `score_model`, the Viterbi winner `map`,
   `evidence_p_a`, `posterior_p_a`, the other format's `alt_format_map`) and `p_point`.
   `confidence` is P(a point won by that team); a rally with P(not a point) >= 0.5 gets no winner.
   `sets[].p_won` (report, `ext.fuse.score`) is the posterior that each team won the set.
   A rally after the set's end and the 40-40 point under golden point (the receivers choose the
   side) carry no server/side information.
   `score_before` is replayed from the Viterbi path (so the scores form one consistent sequence);
   its `prov.score_before.confidence` is the posterior probability of that exact score. Where the
   marginal argmax and the Viterbi winner differ (posterior near 0.5) the rally is flagged
   `map_winner_differs_from_posterior`. Flags `suspected_missing_point_before` (expected missed
   points >= 0.5) and `suspected_not_a_point` (P >= 0.5); `rally.ext.score` has the numbers,
   the expected and observed server and side. Runtime about 3 s.
6. **Ball.** `ball.json`'s group is copied to `tracks.json` (`ball`). Bounce, wall and net events
   go to the shot whose hit precedes them; a bounce before the first serve is `pre_serve`. The
   first bounce after a hit gets `in`: in the opponents' half; for a serve, in the diagonal service
   box (diagonal from the server's tracked x).
5b. **Phases** (match_config `phases`, from the players; `config.phases`). `rally.phase` is the
   phase the rally starts in; `ext.set` counts the set-break changeovers inside the match phase
   (Astra's own set number is kept as `ext.astra_set`). Only match-phase rallies enter the score
   model (also the reliability calibration and the format choice); the match phase's end closes its
   last set. A `complete` match phase constrains the set winners: every set is fitted conditioned on
   either winner (`SetModel(end_weights=...)`: the set-winning point, seen or missed, is weighted by
   its winner) and only the set-winner sequences of a finished best-of-N match are combined
   (`score_model.match_outcomes`; 2 sets of best-of-3 -> AA or BB). `phases[].result` (the players'
   result, e.g. `{"winner_team": "A", "sets_won": [2, 0]}`) filters them further (hard constraint).
   The most probable sequence conditions every set's path and marginals; `ext.fuse.score.match`
   lists the sequences with their posterior, and `sets[].p_won_independent` what each set's evidence
   alone says (the report shouts when that is not a finished match). Rallies outside the match get
   no winner or score (`prov.winner_team.rule = "not_scored"`, evidence kept in `sources`).
7. **Segments.** Warm-up up to the first play segment; play = rally window +- 0.4 s; the rest is
   dead, except overview changeovers and breaks.
8. **Validate and save.** `model.validate` must report no errors, or nothing is written. The report
   (counts, coverage, contradictions, score model per set and per game) goes to
   `work/<m>/fuse_report.md`.

Constants (source video, proxy, title, recording times, changeovers) come from
`data/<m>/match_config.json` (through `pipeline/config.py`; `run.py new` writes them).

### Score model results (court7)

Fuse v1 (one Viterbi path, advantage only, winners as evidence, no serve sides) on the re-merged
annotations: 7/30 games fit padel scoring with Astra's winners and servers unchanged, 36 winner
flips; every winner kept the rule's answer with a confidence capped at 0.35 where the fit
disagreed. Fuse v2 without endings (after the review fixes):

* Format: sets 1 and 2 are **golden point** (log evidence +8.2 and +10.3 nats over advantage:
  eight 7-point games and no game longer than 7 points), set 3 is **advantage** (+15 nats: games
  of 8-10 points with perfectly alternating serve sides). Viterbi sets 6-3, 7-5, 3-6; posterior
  P(set won) A/B: 0.65/0.22, 0.74/0.22, 0.11/0.21 (the rest: the set ends through a missed point
  or unfinished). No set is settled by the evidence (< 0.8).
* Games: 23/30 are fully accounted for by the observed rallies (no missed point, no non-point);
  in 20/30 every observed server and serve side agrees with the path. The v1 measure (chunk
  answer's winners and servers unchanged, no missed point or non-point) is 2/30: the stricter
  path (sides, gaps) leaves less room, and the chunk answer's winners are close to coin flips.
* Winner confidence = P(point won by that team), 190 rallies with a winner: >= 0.9: 4, 0.8-0.9:
  15, 0.7-0.8: 28, 0.6-0.7: 48, 0.5-0.6: 89 (median 0.60): without a better winner source most
  points stay uncertain, which the confidences now say. 3 suspected missing points (set 3) and 5
  suspected non-points (no winner; R001, a P3 serve before the first game, is one).
* Ball tracker (padel-ball/2): only events with `conf >= 0.5` are used, matched to rallies by
  `ext.rally_id` (else by time, rally window +- 0.5 s); a bounce with `ext.before_hit` goes to the previous shot. New winner source
  `ball`: the outcome of the flight from the rally's last hit (`in` on a terminal flight = the
  hitter won; net, out or serve fault = the other team; quality >= 0.5), calibrated by EM.
  Ball-only (no endings) the median winner confidence rose to 0.84, but set 1 flipped to 3-6.
* Post-point hits: the full-match Astra pass often runs on after the point (players knocking the
  ball back). `trim_tail` cuts those hits: where endings says the point was over before its clip
  (cut before `window_s[0]`, at the last ball net/out flight before it if any), or where a ball
  net/out flight is on the hit nearest endings' last hit (same team). The ball's mid-rally
  net/out readings alone are not trusted (41 were contradicted by endings: glass play read as
  out). Endings' last hit also cuts hits more than 1.5 s after it (same team). The rally end
  becomes the point-ending contact + 1.5 s, capped at Astra's end; play segments follow. For
  those rallies Astra's end reason is replaced (endings, else the ball, else unknown) and the
  chunk answer's (last hitter, end reason) rule is not used as winner evidence.
* Adjudication (`data/<m>/astra/adjudication.json`, targeted Astra answers to the model's open
  questions) is the highest-weight evidence: an adjudicated winner enters with its own confidence
  as reliability (capped 0.97, not re-calibrated by EM); "not a point" sets q_skip = 1 - 0.01 (1 -
  conf) and drops the winner sources; "real point" sets q_skip = 0.01 (1 - conf); "no point missed
  in this gap" scales the gap's missed-point prior by 1 - conf. Answers are matched to rallies by
  window overlap.
* Adjudication round 2 (`adjudication.json` `round2`: whole-rally re-checks at 2.5 fps of the
  uncertain points) is an ordinary winner source `adj_r2`, calibrated by EM per stated-confidence
  bin like `astra`, `endings` and `ball` (round 1 keeps its stated confidence). An answer whose
  `how` is a lob or glass ending stated below 0.75 is shrunk halfway to 0.5 first (at 2.5 fps a
  bounce-then-glass and a glass-first ending look the same). `fuse_report.md` lists every round-2
  answer that flipped the winner it was asked about and whether the posterior took the flip.
  First run (court7): 63 winners, the final winner agrees with 49; of 19 flips 7 accepted (R008,
  R034, R051, R112, R165, R175, R181); R004 (known wrong: A won) and R006 (suspect) are rejected.
  Fitted reliability: hi 0.94, mid 0.61, lo 0.52. Set 1 is now 4-4 on the Viterbi path and not
  settled (P(won) 0.14 / 0.06).
* `winner_team` is the winner on the MAP score path (`ext.score.map_winner`), so winner, score
  path, `score_before` and `pipeline/score.py`'s tally agree (checked: 0 mismatches);
  `confidence` is the posterior P(point won by that team); the per-rally argmax is in
  `prov.winner_team.candidates.posterior_argmax` (4 rallies differ, flagged).
* Final run (all inputs: annotations, players, ball padel-ball/2, endings with the 33-rally redo,
  adjudication):
  * Trimming: 34 post-point hits cut in 18 rallies (endings' last hit 11, ball + endings 6,
    already over 1); 21 ends moved earlier, 43 s; play-segment time 2723 -> 2684 s. 48 ball
    mid-rally net/out readings contradicted by endings were not cut.
  * Viterbi sets **3-6, 7-5, 4-5 (set 3 unfinished)**; P(set won) A/B: 0.31/0.27, 0.99/0.00,
    0.02/0.02. Set 1 is still not settled (game 9 and R001 below).
  * Games: v1 raw fit 3/30, fully accounted for by the observed rallies 23/30, servers and sides
    agree 19/30. No suspected missing points remain (the 4 set-3 gaps were adjudicated empty);
    the set-3 misfits are now explained by non-points (R121, R134, R141, R153 adjudicated; R126
    0.62, R138 0.81, R176 0.73 inferred) and server/side noise.
  * Set 1 game 2 (R009-R012): adjudicated A, A, B, A cannot finish a game in 4 points with the
    observed alternating sides and no gap for a missed point; the path gives all four to A
    (R011 at 0.75 against the adjudication's B 0.82); game 2 goes to A either way.
  * R001: adjudicated a real point (server P3, winner B 0.68), but it is not placed: a P3 serve
    from the deuce side before P2's game, followed by P3's game, breaks the service rotation, and
    as part of game 1 it would make 8 points with two deuce serves in a row. Flagged
    `adjudicated_real_point_not_placed` (posterior not-a-point 0.92).
  * Winner confidence over 187 rallies: >= 0.9: 132, 0.8-0.9: 21, 0.7-0.8: 15, 0.6-0.7: 6,
    0.5-0.6: 9 (median 0.97); score_before confidence median 0.77.
* Set 1 with `set_breaks_complete` (court7 sets it; 2026-12-17). Without it set 1 came out 4-4
  unfinished (P(won) 0.18 / 0.05): the evidence alone prefers an unfinished set by about 5 nats.
  The game count is sound: 9 server changes, every set-1 game's observed server (deeper teammate
  at the serve, Astra agrees) matches the rotation P2 P3 P1 P4, and set 2 opens with P3, which is
  that rotation continued after 9 games. A complete 9-game set is 6-3 or 3-6. Uninformative closing
  gap: 3-6 (R008 to B and an unseen golden point after R051, in the 11 s before the changeover);
  informative: **6-3** (P(won) 0.79 / 0.20), with game 8 (R040, R045 to A at 0.31 / 0.40, the weak
  game) and one unseen point before R051. The stills support 6-3: P2 serves from the ad side at
  about 1791 s (between R050 and R051, no Astra rally), so R051 (deuce side) is the 40-40 golden
  point; endings sees the near pair celebrate and tap rackets after it, and the players leave for
  the changeover. Sets now **6-3, 7-5, 4-5 (set 3 unfinished)**.

* Phases (2026-12-17). The player says: warm-up, set 1, change ends, set 2, match over (the same
  team won both), then partners swapped and hit about without a score. The old "set 3" (70 rallies
  after the second changeover, P1+P4 vs P2+P3) is now the practice phase. With match-phase rallies
  only, each set's evidence alone gives set 1 to A at 0.64 and set 2 at 0.999; with the finished
  match constraint and the given result (A 2-0): **6-3, 7-5**, team A (P1+P2). Earlier runs that
  calibrated on the practice rallies too gave set 1 as 3-6 or 6-3 depending on the run.

## Golden regression check

Proves that a refactor changes no output. Deterministic, about 1 min, no Astra, no network, no
detector:

```sh
scripts/golden.sh record      # at a known-good commit: snapshot inputs, write the baseline
scripts/golden.sh check       # after a change: recompute and diff; exit 0 iff identical
scripts/golden.sh check --only web -n 10   # sections pipeline,model,web; differences shown per file
```

`record` copies the inputs once into `work/golden/inputs/` (data/court7 and data/synthetic,
overrides.json included; players.json, the cached Astra answers, ball rally records, verifier and
proxy-sync caches, the pose cache, activity.csv). Large read-only media (source video, proxies,
ball candidates) are symlinked file by file, and `check` warns if they changed. Each run builds
shadow repo roots under `work/golden/run/` with the current `pipeline/` copied in and runs the
stages there, so the real `data/` and `work/<m>/` are never written (a guard checks this):

* **pipeline** court7: `astra_merge all`, `astra_endings merge`, `ball.py export`, `shots.py run`,
  `rallies_local`, `fuse`; the no-Astra path (court7 without `data/<m>/astra/`, ball.json,
  shots.json): `rallies_local`, `fuse`; `synth.py`. Every output is compared twice: sorted-key JSON
  (`pipeline/`) and the bytes as written (`pipeline-raw/`, key order significant; fuse_report.md
  byte for byte). Plus `scripts/ball-bench.mjs` on the recomputed match in every label mode and
  on the fresh ball.json.
* **model** `pipeline/model.py` on every match (committed and recomputed, with and without
  overrides.json): validate issues, normalised load, Match round trip.
* **web** the analysis worker path (`worker-core.js`): the prepared model, every `jobs.js` key
  (Insights included) and the score.js tally, also after one flipped winner.

Shadow roots get the code copied recursively (without `__pycache__`) from `CODE_DIRS` in
scripts/golden.py: `pipeline/` (packages and new modules included) and `tools/` if it exists. Add a
directory there if stages start importing from it. scripts/ and web/ run in place from the repo
under test.

**Worktrees.** `GOLDEN_REF` (inputs/ and baseline/, only read by `check`) and `GOLDEN_OUT` (run/
and current/) both default to `<repo>/work/golden`. Record once in the main repo, then in a
worktree:

```sh
GOLDEN_REF=/home/scott/personal/padel-video-coach/work/golden GOLDEN_OUT=$PWD/work/golden scripts/golden.sh check
```

A worktree needs no `work/`, `assets/` or `.venv` of its own: large inputs are symlinked by
the absolute paths recorded in `inputs/links.json`, and the stage interpreter falls back to the
main repo's `.venv` (`GOLDEN_PY` overrides it). `check` fails if it changes the reference
inputs/baseline or the repo's own data/ and work/. `record` refuses a `GOLDEN_REF` outside its own
repo unless `GOLDEN_FORCE_RECORD=1`.

`scripts/gate.sh` runs `check` with `GOLDEN_OUT` in a temp dir and `GOLDEN_REF` defaulting to this repo's
`work/golden`, alongside the other gates (AGENTS.md "Regression gates").

Not covered: `ball.py track`, `players`, `activity`, `shots.py pose`, `proxy`, `calibrate` (hours
of detector work or video decoding) and
the Astra stages' paid calls. Stripped as volatile: `provenance.generated_at` and
`stages[].ran_at` of match.json, `made` of endings.json. Outputs: `work/golden/baseline/` and
`work/golden/current/` (canonical JSON; diff them directly for more detail).

## Structural fitness tests

`tests/structure/test_*.py` (run by `scripts/test.sh`, standard library only) keep the code's structure
from drifting back to what the 2026-12-17 tidy-up undid (`meta/sessions/2026-12-17-tidy-up.md`). Each is a
ratchet: today's state passes, and it may only get better. Their exceptions are in
`tests/structure/allowlist.json`, one reason each; an entry that is no longer needed (or whose ceiling is
now too high) fails the test, so the list only shrinks. Each failure says what to do.

| suite | enforces |
|---|---|
| `test_size.py` | Python files <= 800 lines, JS <= 500 (pipeline/, tools/, web/js/, src/, scripts/); listed files may not grow past their ceiling |
| `test_layering.py` | pipeline/ never imports tools/; `fusion/`, `player_tracking/` and the `ball_*.py` modules are imported only by their own stage (fuse.py, players.py, ball.py); no module imports a script run.py runs as a stage; `web/js/analyses/**` uses no DOM/window/storage/fetch and imports no views/viewer/ui; tabs (registry.js's imports) never import each other, a tab's helper serves one tab, `views/kit/` imports only kit/ |
| `test_artefact_owners.py` | no two stages in `orchestrator/stage_table.py` `stages()` declare the same output; every `artefacts.ARTEFACTS` file has exactly one declaring stage; a module that writes an artefact directly is part of that stage's code |
| `test_tracked_sources.py` | every in-repo Python import, relative JS import and web/*.html script/style path, and every pipeline/ stage input resolves to a file git tracks |
| `test_shared_facts.py` | schema.py COURT and web/js/config.js COURT agree; no bare 6.95 / 0.88 / 0.92 (service line, net tape) and no court-dimension constant outside those two owners |
| `test_complexity.py` | no function over the McCabe limit in ruff.toml `[lint.mccabe]` (ruff C901); today's offenders capped per function |

## Known limits

* Team totals in the analyses group by `players[].team`, so for set 3 "Team A" totals mix the
  two line-ups. Per-rally values (`shot.team`, `serving_team`, sides) use `rally.teams`.
* Rally ids are `R` + chronological index. A re-run that adds or removes rallies shifts ids, and
  overrides keyed by the old ids then show up as warnings (SCHEMA §9).
* Hit times are the ball tracker's refined times where its flight has quality >= 0.3 (median
  error 0.07 s on the audit, Astra's 0.2 s), but about 1 in 6 is still 0.25-0.75 s off (the
  tracker's ±0.5 s search follows Astra when Astra is far off).
* About 1 fused hit in 10 is a phantom (hit audit); fuse drops only the post-point ones it can
  prove, so hit counts and per-player shot totals are still inflated by roughly 5-8 %.
* The score model treats every gap as independent and the service order as fixed per set; a
  rally split into two by Astra costs one "not a point". Set results hinge on a few game
  winners: with near-coin-flip winner evidence, one changed source (e.g. 9 endings in game 1)
  can flip a set (set 1 between 3-6 and 6-3). Trust `score_before` only where its confidence is
  high.
* `score_before` comes from the jointly most likely path, `winner_team` from the per-rally
  marginals; they can disagree where the posterior is near 0.5 (flagged).
