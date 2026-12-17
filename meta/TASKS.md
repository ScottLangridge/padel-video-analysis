# Tasks

Legend: [ ] todo · [~] in progress · [x] done · [-] dropped. History of finished work: meta/LOGBOOK.md and git
(this list was cleaned up on 2026-12-17; the done items it used to hold are in the log).

## Ball
- [ ] Track continuity: suppress one-frame/short jumps to off-court objects (hall, roof, neighbour courts: TEST te0363, te0662, te0746; false markers te0633, te0806; the R104 run from the Astra audit). Measure glitches per rally, not only per-frame accuracy; TEST has been seen, so use it only as a sanity check.
- [ ] Lob pointer: a marker pinned to the top edge that follows the ball while it is above the frame (user policy B; smooth ball→pointer transition only if nearly free).
- [ ] Do not draw a marker pinned to the bottom edge when the ball leaves the bottom of the frame (TEST te0772).
- [ ] Check in a real browser whether the ball overlay is drawn 1–3 frames behind the picture on fast shots (Astra audit, headless; web/js/viewer/clock.js pictureTime + rAF).
- [ ] Separate session: accuracy of the 3D flights behind the stats (bounce points, in/out, speed). Reuse the verified positions in data/court7_2026-12-16/labels/ball_random.json as ground truth.
- [ ] Optional: 21 adjudicator disagreements await a human in work/court7_2026-12-16/balllab/human_queue.json (cannot change the conclusion).
- [ ] Next steps in docs/BALL.md "Next steps" (verifier retrain with hard negatives, ending-constrained terminal flight, per-match restitution/drag).

## Astra tooling
- [ ] pipeline/astra.py: stop sending `-c mcp_servers.local-video.enabled=false` (the server is gone from ~/.codex/config.toml, so codex rejects the config) WITHOUT changing cache keys: the key hashes `' '.join(CODEX_FLAGS)`, so first freeze a key-flags constant (or add a legacy-key fallback) and prove with `tests/pipeline/test_astra_cache.py --check` that the court7 cache still hits.
- [ ] Broken answers (incomplete delivery): find out when and why they happen and prevent them, rather than just detecting and re-asking. Known cases: exp 2 and exp 4 (partial frames), chunk c16 (rejected), visual QA v2 2026-12-17 06:12. Check what they share (clip length, frame count, res, payload size vs the exec caps, page count, timing). Supersedes unifying the per-job "usable answer" rules (user decision 2026-12-17).

## Web: match phases (user correction 2026-12-17: 2 sets, then unscored practice)
- [ ] Global "Include practice" toggle (default off): practice rallies into playback and non-score stats (hits, movement, heatmaps), never point-won stats. Plan: `match.includePractice` + util.js `playRallies` / `playShots` (playWindows, hits, movement, heatmap, zones), a worker message to recompute (like "rally"), the toggle in the shell state.
- [ ] Timeline phase bands (Warm-up / Set 1 / Set 2 / Practice from `match.phases[].sets`), practice rallies drawn distinct (hatched/grey) on the ribbon; condensed mode skips practice unless the toggle is on.
- [ ] Rallies table / Review queue: show the phase; keep practice out of the review queue.
- [ ] Check Highlights / Momentum / Serves on match-only data in the browser (they read `rallies()` = points, so practice is already out).

## Web: features and polish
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
- Feature ideas not yet planned: meta/IDEAS.md.

## Pipeline
- [ ] Shot types: the local classifier (`shots.py`) has shipped and beats Astra on the hand labels (43/55 vs 28/55), but is still weak; next round with more labels in data/<m>/labels/shot_types.json.
- [ ] Hits: a detection-level phantom test (does one ballistic path explain the detections across the claimed hit?) in the ball stage (docs/PIPELINE.md "The audit").

## Reviews
- [ ] Adversarial review of ball v4 + shots.py (the pipeline-3 review covered ball v2/v3 + fuse).

## Tidy-up follow-ups (user decisions; behaviour changes deliberately not made in the 2026-12-17 tidy-up)
Details: meta/reviews/2026-12-17-tidy/PLAN.md "Deferred" and STATUS.md "Behaviour issues".
- [ ] P-6 set breaks: two sources with three predicates (no-Astra mode and the score model disagree when there is no changeover record). Parked (user 2026-12-17): part of a bigger match-structure effort later.
- [ ] P-17 run.py stage inputs miss real dependencies (players ← overview/match_config; ball ← players.json, ball_flight/verify/weights, `ball_*.py`, court.py).
- [x] W-1 player rename saves overrides by hand (can resurrect an unsaved revert; races a result save). Done round 2 (rename goes through corrections.js persist, the one serialised writer; also a local layer holding only a pending removal is no longer discarded as empty).
- [x] W-5 rally text formats disagree in edge cases; W-22 stale scoreboard tooltip. Done round 2 (one pure `ui/rallytext.js` used by card, tooltip, scoreboard, toasts, review, tables; tooltip now says a correction recomputes the score).
- [ ] A-2/A-4/A-5/A-11 latent Astra merge-safety bugs (no current output affected).
- [ ] B-2 shared default-argument RNG in contact_grid (track not reproducible); B-12 silent skip of the proxy sync.
- [ ] Stale codex flag `local-video` (see Astra tooling; needs the frozen cache-key constant first, A-1).
- [x] Silent excepts that change error reporting (corrections.js "server not reachable", review.js undo). Done round 2 (only a failed fetch reads "server not reachable", other errors are logged and shown with their message in the toast / review status; a failed review undo now says so in the status line).
- [ ] hits_audit.py `default_match()` evaluated at parse time (latent crash with 2 matches); fps 50 default in the ball code.
- [ ] Ball scripts' `--match` now defaults to `config.default_match()` instead of the hard-coded court7 id (identical today: court7 is the only match with a match_config).
- [ ] Repo: commit or gitignore data/court7_2026-12-16/overrides.json (real names; the tests and UI baseline read it); empty .aws/.codex/.agents dirs; prototype zip in git; optional package.json / ruff / Playwright smoke test.
- [ ] fuse: no-Astra ball events keyed by ext.astra_id (last-rally fallback); endings matched by id in trimming but by time in evidence; the line-up lookup raises IndexError before the first from_s.
- [ ] Astra jobs use different "usable answer" rules (kept, commented "deliberately preserved"). Parked: see "Broken answers" under Astra tooling.
- [ ] Committed shots.json / rallies_local.json outputs are stale versus the current code; refreshing them changes outputs.
- [x] UI: two 404s on the synthetic match (/api/status, overrides.json). Done round 2 (server answers 204 for a not-yet-written overrides.json; /api/matches has `pipeline`, and the Pipeline tab shows a note instead of calling /api/status for a match without match_config.json).
- [ ] Court constants drift: net height 0.90 (ball flight fitter) vs model.COURT 0.88/0.92 vs players 0.9.
