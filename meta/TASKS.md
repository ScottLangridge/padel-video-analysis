# Tasks

Legend: [ ] todo · [~] in progress · [x] done · [-] dropped

## Phase 0: Setup
- [x] Astra capability research → meta/ASTRA.md
- [x] Prototype analysis → meta/PROTOTYPE_NOTES.md (different 59 min video; same court/camera; reference only)
- [~] Proxies, CV env, activity signal → meta/ENVIRONMENT.md
- [x] Repo skeleton, .gitignore, meta/

## Phase 1: Model + calibration + rally candidates
- [ ] docs/SCHEMA.md + pipeline/model.py (dataclasses + JSON writer/validator)
- [x] Court calibration (1 px RMS, 3D camera P, masks)
- [ ] Rally candidate windows from activity → work/<m>/rally_candidates.json

## Phase 2: Astra experiments
- [x] Experiments (6 calls): recipe = 180 s chunks, fps1 res240 +audio, ~51k tok/chunk
- [x] pipeline/astra.py cached wrapper

## Phase 3: CV tracking
- [ ] Court mask (exclude neighbouring courts) from calibration
- [ ] Auto-estimate audio/video offset (do not hard-code)
- [ ] Ground-truth set: ~3 rallies densely labelled (Astra + Claude frame checks) to MEASURE accuracy of every stage
- [ ] Auto end-change detection (teams swap sides)
- [~] Player tracking full match → court coords, identity by team/side/colour
- [x] Ball tracking R&D: pipeline/ball.py, ~85% position precision, bounce 13/15
- [ ] Ball full-match run (after players done; ~1–2 h, 3 procs)
- [ ] Ball v2: segment flights using Astra hit times (audio-snapped) as anchors; arcs across gaps/lobs; wall contacts; hitter from player tracks
- [ ] Ball: CNN verifier for seed candidates (precision)

## Phase 4–5: Annotation + fusion
- [x] Astra batch annotation: overview → pilot → full (resumable, cached) → data/court7_2026-12-16/astra/annotations.json
- [ ] Astra winners are weak (4/30 games fit scoring): optional dense end-of-rally pass
- [ ] Fusion → data/<m>/match.json

## Phase 6–7: Web app + analyses
- [x] Viewer: condensed playback, rally timeline, skip controls (synthetic data)
- [x] Overlays: ball trail, bounces, players
- [x] Minimap
- [x] Stats + comparison table (13 analyses, 6 views)
- [x] Serve view, heatmaps, shot placement, momentum
- [ ] /api/matches must only list dirs with match.json; default to the real match once built
- [ ] Verify real H.264 proxy playback (headless Chromium lacks H.264; Astra record_localhost QA)

## Phase 8–9: QA + polish

## Reviews
- [~] web+model review (meta/reviews/2026-12-17-web-model.md): fixes in progress
- [ ] Review: players pipeline
- [ ] Review: ball pipeline
- [ ] Review: fusion

## Next (orchestrator queue, 04:00)
- [x] Re-run fuse after the annotations re-merge (fixer)
- [x] Fusion v2 score model (median winner conf 0.96; 23/30 games explained): game boundaries from server changes; serve-side (deuce/ad) parity from player x at serve → detect missing/extra points; feed Viterbi
- [x] Astra rally-endings pass (25 calls, 1.51M in) (winner + end reason): concatenated labelled end clips, fps≈4, res 360, ~20 endings/call; validate on 10 first
- [x] Re-fuse with full ball v2 data
- [ ] Review: ball v2 + fusion
- [ ] Astra QA of the app via record_localhost (sparingly, once real ball data is in)
- [~] Web QA + polish on real data; winner-correction UI; per-line-up team stats
- [x] Web QA + polish (partnership stats, unsure hatching, correction UI, 0.5 s first paint)
- [~] Investigate low net-zone time (zones vs position bias)
- [ ] Client-side score recompute after manual winner corrections (port the deterministic tally; posterior stays from fuse)
- [ ] New feature ideas backlog → meta/IDEAS.md (orchestrator to curate)
- [ ] Validate top speed (1.5–2.2 m/s seems low; check smoothing vs 5 Hz sampling; use raw 0.2 s displacements with outlier rejection)
- [~] Astra adjudication: set-1 game 2, 4 missing-point gaps, 5 not-a-point rallies
- [~] Ball v3 verifier
- [~] Rally replay 3D + shot explorer
- [ ] Review: ball v2/v3 + fuse v2 (after ball v3)
- [ ] Astra QA of the app (record_localhost) once features settle
- [x] Client-side score recompute (web/js/score.js + pipeline/score.py, parity-tested)
- [x] Rally replay 3D + shot explorer
- [x] Astra adjudication (3 calls, 177k): no missing points; 4 non-points; game 2 resolved
- [x] Single test entrypoint (scripts/test.sh: every suite incl. .venv pytest), documented in AGENTS.md
- [x] Merge the old Shots (placement) tab into Shot explorer; 0.25x slow-mo (S key)
- [ ] Video inset in Rally replay (picture-in-picture)
- [x] Minimap vs overlay ball: one rule (ballpath.js ballWindow, rally + 1 s post-roll)
- [x] astra.py delivery check from the clip's real aspect (ffprobe), not 16:9
- [x] Tab order/groups + "More" overflow menu (ui/tabs.js); screenshots 1000-1920 px
- [ ] Final review sweep (whole codebase, fresh eyes) + README for the user (morning summary)
- [x] Web review #2 fixes (points-only stats, honest Insights with BH q=0.1, prewarm)
- [x] Review queue (one-key verification → overrides)
- [ ] First-tab-open 2–4 s: move analyses to a Web Worker (or precompute in fuse → analyses.json cache)
- [~] Ball v3 verifier · [~] Shot-type classifier (local)
- [x] Analyses in a Web Worker (no >200 ms main-thread tasks at normal load)
- [x] Hit audit: ~10% phantom hits (mostly dead-ball); hit times from the ball track (median 0.07 s)
- [x] Adjudication round 2 (8 calls, 516k): 7 of 19 flips accepted by the posterior
- [~] Set-1 score investigation; robust score tests
- [~] Ball v3 export + in-play phantom test + re-fuse

## Match phases (2026-12-17, user correction: 2 sets, then unscored practice)
- [x] `phases` in match_config / match.json (padel-match/3, upgrade path in model.py and model.js, parity case); `rally.phase`
- [x] fuse: practice rallies kept, no winner or score; score model on match-phase rallies only (calibration too); finished-match constraint (best-of-3 in 2 sets -> AA/BB) and the players' `result` as a hard constraint -> 6-3, 7-5, team A
- [x] isPoint / is_scored exclude practice (manual winner included); score tally skips practice (score.js / score.py)
- [ ] Web: global "Include practice" toggle (default off): practice rallies into playback and non-score stats (hits, movement, heatmaps), never point-won stats. Plan: `match.includePractice` + util.js `playRallies` / `playShots` (playWindows, hits, movement, heatmap, zones), a worker message to recompute (like "rally"), the toggle in the shell state
- [ ] Web: timeline phase bands (Warm-up / Set 1 / Set 2 / Practice from `match.phases[].sets`), practice rallies drawn distinct (hatched/grey) on the ribbon; condensed mode should skip practice unless the toggle is on
- [ ] Web: Rallies table / Review queue: show the phase; keep practice out of the review queue
- [ ] Check Highlights / Momentum / Serves on match-only data in the browser (they read `rallies()` = points, so practice is already out)

## Stats uncertainty, reaction, replay inset, serves gallery, Progress (2026-12-17, web agent)
- [x] Rate uncertainty in Stats + Player card (`analyses/uncertainty.js`, `comparison.js BASIS`, `row.unc`; docs/ANALYSES.md "Uncertainty of a rate")
- [x] `reaction` analysis + Insights rules `reaction-delay`, `first-step`, `recovery` (tests/analyses/reaction.mjs)
- [x] Rally replay video inset (`views/videoinset.js`, tests/views/videoinset.mjs)
- [x] Serves: 1st/2nd filter, Play all, serve gallery with frame grabs (`views/framegrab.js`)
- [ ] **Progress view (multi-match)**, not started in the repo. Design worked out:
  - pure `web/js/views/progressdata.js`: `PROGRESS_KEYS = ["hits", "outcomes", "zones", "movement"]`;
    `matchMetrics(match, results, meta)` per player: hits (`hits.players[p].hits.v`), % in
    (`outcomes.players[p].inPct`), errors per point played (`outcomes…errors.v` / points where the
    player is in `rallyLineup`, `util.js rallies` = match-phase points only), net time
    (`zones.players[p].share.net`), top speed (`movement…topSpeed`), each with its n;
    `trends(entries)` groups players by `nameKey(name)` (trimmed, lower-case) across matches in
    `recorded_at` order (both current matches share the same timestamp: tie-break by id);
    `isDefaultName` ("Player 3") to warn that default names link seats, not people.
  - view `views/progress.js` (registry after Player card): fetch `/api/matches`; the open match
    from `ctx.match` + `run`; every other match sequentially via `analyses/client.js
    openMatch(id)` → `analyses.ready(PROGRESS_KEYS)` → read `run(m, k)` → `analyses.dispose()`,
    cached per session; table of matches (synthetic badge, "Open" link), one small line chart per
    metric with a line per player; "Include synthetic matches" checkbox (default off); friendly
    empty state + this match's table when fewer than two matches share a player name.
  - tests: synthetic + real + degraded through matchMetrics/trends; Playwright with
    `page.route("**/data/*/overrides.json")` giving the same names in both matches (e.g. synthetic
    P3 renamed to the real P1's name) to show trend lines, and once without for the empty state.
- [ ] Serve gallery: far-end servers are small at the 2.5× crop; zoom by contact depth (more for the far end).
- [ ] Uncertainty elsewhere: Insights headlines ("based on N, x% low-confidence"), Serves tables, Rallies.
- [ ] `reaction` runs once per line-up slice for the team columns (~0.1 s each on the real match); share per-event results with the slices if it matters.

## Ball overlay after the blind benchmark (2026-12-17; per-frame work closed at 97.8% on TEST)
- [x] Blind random benchmark (TUNE/TEST) + adjudication; TEST 397/406 = 97.8% [95.8, 98.8]; detector ceiling 98.8% (meta/sessions/2026-12-17-ball-overlay-blind-benchmark.md)
- [ ] Continuity check of the ball track: suppress one-frame/short jumps to off-court objects (hall, roof, neighbour courts: TEST te0363, te0662, te0746; false markers te0633, te0806). Measure glitches per rally, not only per-frame accuracy; TEST has been seen, so use it only as a sanity check.
- [ ] Lob pointer: marker pinned to the top edge that follows the ball while it is above the frame (user policy B; smooth ball→pointer transition only if nearly free).
- [ ] Do not draw a marker pinned to the bottom edge when the ball leaves the bottom of the frame (TEST te0772).
- [ ] Separate session: accuracy of the 3D flights behind the stats (bounce points, in/out, speed). Reuse the verified positions in data/court7_2026-12-16/labels/ball_random.json as ground truth.
- [ ] Optional: 21 adjudicator disagreements await a human in work/court7_2026-12-16/balllab/human_queue.json (cannot change the conclusion).
- [ ] Check in a real browser whether the ball overlay is drawn 1–3 frames behind the picture on fast shots (Astra audit, headless; web/js/viewer/clock.js pictureTime + rAF).
- [ ] pipeline/astra.py CODEX_FLAGS: drop `-c mcp_servers.local-video.enabled=false` (the server is gone from ~/.codex/config.toml, so codex rejects its config).
