# Pipeline

The pipeline turns one fixed-camera match video into `data/<match>/match.json` + `tracks.json`
(docs/SCHEMA.md, `padel-match/2`). Each stage reads files and writes files; nothing is passed in
memory between stages, so any stage can be rerun alone.

```
python3 pipeline/run.py --status            # fresh / stale / missing per stage
python3 pipeline/run.py                     # every stale stage, in order (never the Astra calls)
python3 pipeline/run.py --stage fuse        # one stage, always reruns it (repeat --stage for more)
python3 pipeline/run.py --dry-run           # print the commands only
```

`run.py` compares modification times: a stage is **stale** when one of its inputs is newer than its
oldest output, and **missing** when an output does not exist. Cheap stages list their own script as
an input, so a code change reruns them. The expensive CV stages (`players`, `ball`) do not: they
have finer caches of their own (per 60 s chunk or per window) and are rerun on purpose with
`--stage`. `astra_annotate` never runs implicitly, because a chunk that is not cached costs credits.
CV stages use `.venv/bin/python` (CPU torch, OpenCV, OpenVINO); `model.py`, `fuse.py` and `run.py`
need only the standard library.

## Stages

| # | stage | script | inputs | outputs | cost (court7) |
|---|---|---|---|---|---|
| 0 | proxy | ffmpeg (in `run.py`) | `assets/<source>.mp4` | `work/proxy/match_360p10.mp4`, `match_720p25.mp4`, `audio_16k.wav` | ~3 h (decode-bound) |
| 1 | activity | `pipeline/activity.py` | 360p proxy, audio | `work/activity.csv`, `work/rallies_candidates.csv` | minutes |
| 2 | calibrate | `pipeline/calibrate.py` | `data/<m>/calibration_guides.json`, source frames | `data/<m>/calibration.json` (+ copy in `work/<m>/`) | ~1 min |
| 3 | players | `pipeline/players.py all` | source video, calibration | `work/<m>/players.json` (5 Hz tracks, line-ups, changeovers) | ~1.6 h detect + appearance |
| 4 | ball | `pipeline/ball.py --rallies ...`, then `--export` | source video, calibration, rally windows, audio, person boxes | `work/<m>/ball/track_*.json`, `work/<m>/ball.json` | ~2-4 h full match |
| 5 | astra_annotate | `pipeline/astra_annotate.py plan` / `run` | activity, overview, prompts | `data/<m>/astra/chunks.json`, raw answers `work/<m>/astra/chunk_*.json` (cached forever) | Astra credits |
| 6 | astra_merge | `pipeline/astra_merge.py all` | cached overview + chunk answers | `data/<m>/astra/overview.json`, `annotations.json` | seconds |
| 7 | fuse | `pipeline/fuse.py` | annotations, overview, chunks, calibration, players.json, ball.json | `data/<m>/match.json`, `tracks.json`, `work/<m>/fuse_report.md` | ~10 s |

Details per stage: docs/CALIBRATION.md, docs/PLAYERS.md, docs/BALL.md, meta/ASTRA.md. Proxy encode
settings and timings: meta/ENVIRONMENT.md.

The browser plays `video.proxy.path` = `work/<m>/proxy/match_720p25.mp4`. The proxies live in
`work/proxy/`; `fuse` creates the symlink `work/<m>/proxy/match_720p25.mp4 -> ../../proxy/...`
(the server allows symlinks that stay inside the repo). `match.json` and `tracks.json` are small
(about 1.1 + 3 MB), so they are committed.

## fuse

Deterministic: the same inputs give byte-identical outputs (`provenance.generated_at` is the newest
input's mtime, not the clock). It tolerates partial inputs: missing player tracks mean no contact
positions and sides from the overview; ball data only where `ball.json` has windows. It never reads
Astra rally ids, so a re-merge that drops or renumbers rallies only changes the output rallies.

1. **Players.** P1-P4 with the overview's appearance (first sentence; full text and the tracker's
   colours in `ext`). `players[].team` is the starting line-up.
2. **Line-up and ends per rally.** `rally.teams` is Astra's line-up at the rally start (partners
   rotate for set 3: P1+P4 vs P2+P3), cross-checked against the tracker's `lineups` (200/200
   agree). `rally.sides` comes from the player tracks when every player's median half over the
   rally agrees with the line-up, else from the overview (`prov.sides` says which).
3. **Shots and hits.** One shot per Astra hit; Astra's serve results become serve shots
   (`fault`, `let`, `in`) inside one point. Clean-ups: a serve marked `in` that is followed by
   another serve is a fault; hits between a fault and the next serve (the receiver playing back a
   fault) are dropped and listed in `rally.ext.dead_ball_hits`. Astra's `return` and
   `off_the_glass` are situations, not strokes: type `unknown`, Astra's word in `shot.ext`.
   **Hitter:** Astra is reliable for the *team* (it matches the tracks' ends 1339/1339) but not for
   the player within the team, so the player is chosen by the first rule that decides:
   `serve_depth` (one teammate >= 2.5 m deeper), `ball_contact` (ball-track hit within 0.3 s, one
   teammate within 2.5 m and >= 1.5 m nearer), `return_diagonal` (the receiver across the centre
   line from the server), else `astra` (confidence x 0.7). `event.prov.player` holds the method and
   Astra's original player. `contact_court`/`px` = the hitter's feet from the tracks at the hit time.
   **Sanity checks** (flags in `rally.ext.flags`, lower hit confidence): hitter on the wrong half
   for its team, same team hitting twice in a row, server in front of |y| = 5 m.
4. **Winner.** Rule, in order: (a) from the last hit's player and the end reason: `winner` -> the
   hitter's team; `net`, `out_*`, forced or unforced error -> the other team; `double_fault` -> the
   receivers; (b) only if (a) has no answer, Astra's `winner_team` (confidence x 0.7); (c) only if
   neither exists, the score reconstruction's winner (confidence 0.3). Astra's winner, the merge's
   `winner_team_game_fit` and the score-fit winners (both formats) are kept in
   `rally.prov.winner_team.candidates`; a score-fit disagreement caps the confidence at 0.35.
   The reconstruction never overwrites (a): the winner stays consistent with the end reason.
5. **Score.** A Viterbi search per set over padel score states (games, points, deuce or golden
   point, tie-break at 6-6, set won at 6 by 2 or 7-5/7-6). Observations: the evidence winner (cost of
   choosing the other one = log-odds of its confidence, clamped to 0.55..0.95) and the observed
   server against the server the state implies (8 possible service orders per set tried; teammate
   mismatch 0.8, other team 2.5). It may insert up to 2 missed points before a rally (cheap in long
   gaps or in time no Astra chunk covered) and treat a fragment as not a point. Set boundaries are the
   overview changeovers; an unfinished set costs extra. Advantage and golden point are both run;
   the cheaper is `format.golden_point`. `rally.score_before` comes from the best path;
   `rally.ext.score` has the fit winner, missed points, the other format's score. On court7:
   advantage fits far better (cost 30 vs 61); 5 of 30 games fit with Astra's winners unchanged.
   The fit is weak (point winners are near coin flips), so `prov.score_before.confidence` <= 0.5.
6. **Ball.** `ball.json`'s group is copied to `tracks.json` (`ball`). Bounce, wall and net events
   go to the shot whose hit precedes them; a bounce before the first serve is `pre_serve`. The
   first bounce after a hit gets `in`: in the opponents' half; for a serve, in the diagonal service
   box (diagonal from the server's tracked x).
7. **Segments.** Warm-up up to the first play segment; play = rally window +- 0.4 s; the rest is
   dead, except overview changeovers and breaks.
8. **Validate and save.** `model.validate` must report no errors, or nothing is written. The report
   (counts, coverage, contradictions, score fit) goes to `work/<m>/fuse_report.md`.

Constants (source video, proxy, title, recording times) come from `data/<m>/match_config.json`
(through `pipeline/config.py` when it exists), with built-in court7 defaults.

## Known limits

* Team totals in the analyses group by `players[].team`, so for set 3 "Team A" totals mix the
  two line-ups. Per-rally values (`shot.team`, `serving_team`, sides) use `rally.teams`.
* Rally ids are `R` + chronological index. A re-run that adds or removes rallies shifts ids, and
  overrides keyed by the old ids then show up as warnings (SCHEMA §9).
* Hit times are Astra's (median 0.16 s from the ball tracker's); they are not snapped yet.
