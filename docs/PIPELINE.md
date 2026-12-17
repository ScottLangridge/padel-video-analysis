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
`--stage`. `astra_annotate` and `astra_endings` never run implicitly, because an answer that is not cached costs credits.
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
| 6b | astra_endings | `pipeline/astra_endings.py plan` / `run` / `merge` | annotations, source video, calibration | `data/<m>/astra/endings.json` (per-rally ending: last hitter, end type, winner, confidence) | Astra credits |
| 7 | fuse | `pipeline/fuse.py` (+ `score_model.py`) | annotations, overview, chunks, endings, calibration, match_config, players.json, ball.json | `data/<m>/match.json`, `tracks.json`, `work/<m>/fuse_report.md` | ~5 s |

Details per stage: docs/CALIBRATION.md, docs/PLAYERS.md, docs/BALL.md, meta/ASTRA.md. Proxy encode
settings and timings: meta/ENVIRONMENT.md.

The browser plays `video.proxy.path` = `work/<m>/proxy/match_720p25.mp4`. The proxies live in
`work/proxy/`; `fuse` creates the symlink `work/<m>/proxy/match_720p25.mp4 -> ../../proxy/...`
(the server allows symlinks that stay inside the repo). `match.json` and `tracks.json` are small
(about 1.1 + 3 MB), so they are committed.

## fuse

Deterministic: the same inputs give byte-identical outputs (`provenance.generated_at` is the newest
input's mtime, not the clock). It tolerates partial inputs: missing player tracks mean no contact
positions and sides from the overview; ball data only where `ball.json` has windows; endings only
for the rallies `endings.json` has answered (`--no-endings` ignores the file, for A/B runs). It
never reads Astra rally ids except to join `endings.json`, so a re-merge that drops or renumbers
rallies only changes the output rallies.

1. **Players.** P1-P4 with the overview's appearance (first sentence; full text and the tracker's
   colours in `ext`). `players[].team` is the starting line-up.
2. **Line-up and ends per rally.** `rally.teams` is Astra's line-up at the rally start (partners
   rotate for set 3: P1+P4 vs P2+P3), cross-checked against the tracker's `lineups` (195/195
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
7. **Segments.** Warm-up up to the first play segment; play = rally window +- 0.4 s; the rest is
   dead, except overview changeovers and breaks.
8. **Validate and save.** `model.validate` must report no errors, or nothing is written. The report
   (counts, coverage, contradictions, score model per set and per game) goes to
   `work/<m>/fuse_report.md`.

Constants (source video, proxy, title, recording times, changeovers) come from
`data/<m>/match_config.json` (through `pipeline/config.py`), with built-in court7 defaults.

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
  `ext.rally_id`; a bounce with `ext.before_hit` goes to the previous shot. New winner source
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

## Known limits

* Team totals in the analyses group by `players[].team`, so for set 3 "Team A" totals mix the
  two line-ups. Per-rally values (`shot.team`, `serving_team`, sides) use `rally.teams`.
* Rally ids are `R` + chronological index. A re-run that adds or removes rallies shifts ids, and
  overrides keyed by the old ids then show up as warnings (SCHEMA §9).
* Hit times are Astra's (median 0.16 s from the ball tracker's); they are not snapped yet.
* The score model treats every gap as independent and the service order as fixed per set; a
  rally split into two by Astra costs one "not a point". Set results hinge on a few game
  winners: with near-coin-flip winner evidence, one changed source (e.g. 9 endings in game 1)
  can flip a set (set 1 between 3-6 and 6-3). Trust `score_before` only where its confidence is
  high.
* `score_before` comes from the jointly most likely path, `winner_team` from the per-rally
  marginals; they can disagree where the posterior is near 0.5 (flagged).
