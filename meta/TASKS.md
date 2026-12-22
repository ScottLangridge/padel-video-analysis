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
- [x ] pipeline/astra.py: stop sending `-c mcp_servers.local-video.enabled=false` (the server is gone from ~/.codex/config.toml, so codex rejects the config) WITHOUT changing cache keys: the key hashes `' '.join(CODEX_FLAGS)`, so first freeze a key-flags constant (or add a legacy-key fallback) and prove with `tests/pipeline/test_astra_cache.py --check` that the court7 cache still hits. Done round 2 (G3: `KEY_FLAGS` frozen, flag dropped, `--check` keys identical).
- [ ] Broken answers (incomplete delivery): find out when and why they happen and prevent them, rather than just detecting and re-asking. Known cases: exp 2 and exp 4 (partial frames), chunk c16 (rejected), visual QA v2 2026-12-17 06:12. Check what they share (clip length, frame count, res, payload size vs the exec caps, page count, timing). Supersedes unifying the per-job "usable answer" rules (user decision 2026-12-17).

## Web: match phases (user correction 2026-12-17: 2 sets, then unscored practice)
- [ ] Global "Include practice" toggle (default off): practice rallies into playback and non-score stats (hits, movement, heatmaps), never point-won stats. Plan: `match.includePractice` + util.js `playRallies` / `playShots` (playWindows, hits, movement, heatmap, zones), a worker message to recompute (like "rally"), the toggle in the shell state.
- [ ] Timeline phase bands (Warm-up / Set 1 / Set 2 / Practice from `match.phases[].sets`), practice rallies drawn distinct (hatched/grey) on the ribbon; condensed mode skips practice unless the toggle is on.
- [ ] Rallies table / Review queue: show the phase; keep practice out of the review queue.
- [ ] Check Highlights / Momentum / Serves on match-only data in the browser (they read `rallies()` = points, so practice is already out).

## Web: Add match wizard (2026-12-22, branch am-web)
- [x] Worker integration of the AI calibration (branch am-integrate, 2026-12-22): phase `calib`, needs `calibration`
  with the proposal's score, the points file's status is the confirmation (docs/WORKER.md "Calibration").
- [ ] calibrate.html: after Confirm points the proposal card still says "Proposed by the AI: needs your
  confirmation" until the page is reloaded (the message below it is right).
- [ ] The wizard cannot show the proxy video in Playwright's headless Chromium (no H.264): the facts form's video
  and the app say "proxy not available" there; check on a phone that real browsers play it.
- [ ] Player check: a mix-up of identities (two players swapped in players.json) has no fix in the web; today the
  card says "do not confirm". Needs a pipeline-side way to swap ids (players.json naming / an override).
- [ ] Facts entered after the local phase make every stage that reads `match_config.json` stale (activity, players
  export, rallies_local, ...), so the Astra phase reruns them. The wizard asks for the facts as soon as the proxy
  exists; a finer fingerprint (only the keys a stage reads) would avoid the reruns.
- [ ] Re-record the UI baselines with Scott's OK: every header gains "+ Add match", the Pipeline tab a "Worker"
  section (the baseline of 2026-12-19 also predates court3's data: its switcher option differs too).
- [ ] Reads in LAN mode still accept any `Host` (a DNS-rebinding page can read data/ and work/); applying
  `policy.writeHostTrusted` to reads too would close it, if Scott never uses another name.
- [x] Uploads: abandoned unfinished uploads expire after 7 days; the disk check counts every unfinished upload
  (branch am-fix-web, 2026-12-22).
- [ ] Pipeline-side: `run.py status --json` could report `calibration.points_status` itself (calib_status.py);
  the web server adds it today (src/server.js pipelineStatus).
- [ ] A Caddy route `padel.homeserver` (needs `WRITE_TRUST_PROXY=1` on the `web` service; docs/WEB.md "Who may
  write", "Behind Caddy later"). Reads through a Funnel are not refused (only writes): never funnel the app.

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
- [x] Add-match wizard, calibration: the worker runs `calib_ai.py propose` when reuse fails and continues once
  calibrate.html confirms; `print_calibration_help` mentions the AI pass (branch am-integrate, 2026-12-22).
- [x] Same-camera reuse: the side-wall inlier floor 0.35 re-measured on court7's background and on shifted /
  rotated court3 backgrounds (docs/CALIBRATION.md "New match"; branch am-fix-pipe, 2026-12-22); the worker's
  calibration quality gate is the backstop. Measure again when a third court arrives.
- [ ] The claude CLI in the Docker image (2.1.353, seeded credential) is checked only in a throwaway image; run one
  `calib_ai.py propose` in `docker compose run --rm pipeline` after the next image build. Watch for the container's
  token refresh invalidating the host's login (the private copy refreshes on its own and is re-seeded only from a
  newer host copy since 2026-12-22; scottcast lives with this).
- [ ] Shot types: the local classifier (`shots.py`) has shipped and beats Astra on the hand labels (43/55 vs 28/55), but is still weak; next round with more labels in data/<m>/labels/shot_types.json.
- [ ] Hits: a detection-level phantom test (does one ballistic path explain the detections across the claimed hit?) in the ball stage (docs/PIPELINE.md "The audit").
- [~] Add match wizard (feature branch add-match): the worker is built (branch am-worker, docs/WORKER.md). Open: the
  web side (wizard + Pipeline tab read `work/<m>/job.json`, write request files, approve / confirm buttons, log tail);
  start the service (`docker compose --profile worker up -d worker`) once the web side is merged.
- [ ] Astra approval budget: a call killed mid-flight (cancel, worker stop) leaves no attempts.json entry, so
  `astra_cost.paid_usage` does not count it; an "attempt started" marker in astra.py (not in any cache key)
  would close it.
- [ ] Worker follow-ups: ETA for the Astra stages from the exact call count (now a per-video-second rate); ball
  progress covers the tracking only (candidate detection before it is indeterminate); a progress record for
  `appearance`/`shots` pose; own Pushover app token in ntfy.yml (`api_token`) if ntfy's shared default is ever rate-limited.
- [ ] court7 after the am-worker merge: its match_config gained `ball` (the old code defaults, identical behaviour),
  so `status` shows every stage after calibrate stale by `match_config.json`. Evidence that it cannot change
  outputs: `ball_config` returns exactly the old defaults (tests/pipeline/test_ball_config.py) and nothing else reads
  `ball`; then `run.py accept --match court7_2026-12-16 --stage ...` (docs/PIPELINE.md "Fingerprints").
- [ ] court3: `detect.crop_y0` 186 in its match_config is now what derive_tiles gives (even rounding): the
  WORKAROUND note can go.

## Infrastructure (homeserver)
- [x] Docker: one image for the app and the pipeline, web as a compose service (2026-12-19, LOGBOOK; meta/ENVIRONMENT.md "Docker").
- [ ] Astra from homeserver: blocked on login (2026-12-19 smoke test, 0 tokens: dead ChatGPT refresh token). Scott:
  `docker compose run --rm pipeline codex login --device-auth`. Then one smoke call (20 s at 1159 s, fps 1, res 240,
  frames; `--match astra-smoke --source work/proxy/match_360p10.mp4`, ENVIRONMENT "Docker"), check `delivery.ok` and
  `notes`, delete `work/astra-smoke/`. If it fails on the bubblewrap sandbox (unlikely: it wraps only shell
  commands): a container `security_opt` or another sandbox flag, a CODEX_FLAGS change, not a key change.
- [x] UI snapshot baselines re-recorded on homeserver (2026-12-19, LOGBOOK): the WSL ones differed only in fonts;
  `gate.sh` passes here. WSL set kept in `work/golden/ui-wsl-backup-2026-12-19/`.
- [ ] Optional: a Playwright dev image, only if the UI baselines are re-recorded with it (they are host-Chromium screenshots).
- [ ] Review gate (branch review-gate): once merged, Scott activates the hooks in the main checkout
  (`git config core.hooksPath scripts/git-hooks`; AGENTS.md "Branches and review").
- [ ] `gate.sh` from a bare worktree (no `.venv`, `work/` or real `data/<m>`): test.sh now shares gate.sh's Python lookup
  (`scripts/lib/python.sh`, 2026-12-19), but golden/ui/astra need `GOLDEN_REF`/`UI_REF`/`ASTRA_SNAPSHOT`
  or a `work/` symlink. Document the worktree setup in one place (docs/PIPELINE.md
  "Worktrees" still names the old `/home/scott/personal/padel-video-coach` path). The pre-push gate is unaffected: main
  is pushed from the main checkout.
- [ ] Docker `web` serves the live main working tree: after a restart it runs whatever branch is checked out there,
  and Node code is stale until the container restarts (no reload). Options: keep main checked out in the main
  checkout (AGENTS "Branches and review" already does), or serve a separate deploy checkout/worktree of main.
- [ ] The image needs a manual `docker compose build` after a requirements change, and never gets base-image
  updates (`pull_policy: never`, so `~/scripts/docker/update-all.sh` skips it). Consider a periodic rebuild.
- [ ] `uv.toml` `index-strategy = "unsafe-best-match"` lets any package come from the PyTorch index
  (dependency-confusion surface). Pin torch/torchvision to that index explicitly per package (uv `[tool.uv.sources]` /
  `index = ... explicit = true`) and go back to the default first-index strategy; check the resolved versions are unchanged.

## Reviews
- [ ] Adversarial review of ball v4 + shots.py (the pipeline-3 review covered ball v2/v3 + fuse).

## Tidy-up follow-ups (user decisions; behaviour changes deliberately not made in the 2026-12-17 tidy-up)
Details: meta/reviews/2026-12-17-tidy/PLAN.md "Deferred" and STATUS.md "Behaviour issues".
- [ ] P-6 set breaks: two sources with three predicates (no-Astra mode and the score model disagree when there is no changeover record). Parked (user 2026-12-17): part of a bigger match-structure effort later.
- [x] P-17 run.py stage inputs miss real dependencies (players ← overview/match_config; ball ← players.json, ball_flight/verify/weights, `ball_*.py`, court.py). Done round 2 (code inputs derived from imports, data inputs completed and checked by a static scan in test_stage_inputs.py; players reruns its export).
- [x] W-1 player rename saves overrides by hand (can resurrect an unsaved revert; races a result save). Done round 2 (rename goes through corrections.js persist, the one serialised writer; also a local layer holding only a pending removal is no longer discarded as empty).
- [x] W-5 rally text formats disagree in edge cases; W-22 stale scoreboard tooltip. Done round 2 (one pure `ui/rallytext.js` used by card, tooltip, scoreboard, toasts, review, tables; tooltip now says a correction recomputes the score).
- [x] A-2/A-4/A-5/A-11 latent Astra merge-safety bugs (no current output affected). Done round 2 (overview skips/merges only status ok or legacy parts; ask re-points tag files on a cache hit; adjudication merges drop frames_complete false; rebuilt answers get the delivery check).
- [x] B-2 shared default-argument RNG in contact_grid (track not reproducible); B-12 silent skip of the proxy sync. Done round 2 (per-flight seeded RNG from rally id + flight index; export prints a per-reason count of sync skips, WARNING for match-wide causes).
- [x] Stale codex flag `local-video` (see Astra tooling; needs the frozen cache-key constant first, A-1). Done round 2 (frozen `astra.KEY_FLAGS` hashed instead of CODEX_FLAGS; flag dropped; every key unchanged).
- [x] Silent excepts that change error reporting (corrections.js "server not reachable", review.js undo). Done round 2 (only a failed fetch reads "server not reachable", other errors are logged and shown with their message in the toast / review status; a failed review undo now says so in the status line).
- [x] hits_audit.py `default_match()` evaluated at parse time (latent crash with 2 matches); fps 50 default in the ball code. Done round 2 (match_cli.add_match_arg/match_arg; ball_cache.source_fps from match_config or ffprobe, no 50 fps default left).
- [x] Ball scripts' `--match` now defaults to `config.default_match()` instead of the hard-coded court7 id (identical today: court7 is the only match with a match_config). Done round 2 (accepted: identical today, correct for one-match repos).
- [x] Repo: commit or gitignore data/court7_2026-12-16/overrides.json (real names; the tests and UI baseline read it); empty .aws/.codex/.agents dirs; prototype zip in git; optional package.json / ruff / Playwright smoke test. ruff: done round 2 Done round 2 (overrides.json committed by the user; tool dirs ignored; zip out of the tree; package.json).
- [x] fuse: no-Astra ball events keyed by ext.astra_id (last-rally fallback); endings matched by id in trimming but by time in evidence; the line-up lookup raises IndexError before the first from_s. Done round 2 (ball events by ball.json's rally id only when the source's rallies are Astra's, else by time; endings by id everywhere via FuseInputs.ending_for; a time before the first line-up gets the first line-up).
- [ ] Astra jobs use different "usable answer" rules (kept, commented "deliberately preserved"). Parked: see "Broken answers" under Astra tooling.
- [ ] Score model flips a confident winner when the ball evidence drops out: R044 went B→A (0.88→0.37) after the round-2 re-track turned its last flight from `net` (wrong) to `unknown`, against the chunk answer and the ending. Look at how the game fit weighs a single rally against direct evidence.
- [x] Staleness is by mtime: any rewrite of an input (same bytes) marks later stages stale, e.g. the Astra stages after every players/merge rerun although their prompts and cache keys are unchanged. Consider content hashes in run.py status. Done 2026-12-19 (branch content-staleness): fingerprints recorded per stage in work/<m>/stage_state.json, `run.py accept`; mtime rule only without a record (docs/PIPELINE.md "Fingerprints"). After the merge: golden check, then on court7 `run.py accept --stage` only for the stages that pass vouches for (docs/PIPELINE.md "Fingerprints": astra_merge, rallies_local, fuse; ball/shots/astra_endings only if their other steps' code is unchanged); activity and the others need their own evidence or a rerun. Review fixes: inputs fingerprinted before the run, per-match lock, refreshed file times, bad records = no record, stale when inputs and outputs both changed.
- [ ] Two mtime rules remain inside stages, outside run.py's fingerprints: `players.py all` redoes each step when its own cache is older than the step before it (a same-bytes overview rewrite redoes the export), and `run.py calibrate` prefers clicked points newer than the guides. Not checked whether a same-bytes rewrite of calibration.json can redo the (expensive) detection step; move these to content checks if so.
- [x] Committed shots.json / rallies_local.json outputs are stale versus the current code; refreshing them changes outputs. Done round 2 (all local stages rerun on court7 after the round-2 fixes; baselines re-recorded).
- [x] UI: two 404s on the synthetic match (/api/status, overrides.json). Done round 2 (server answers 204 for a not-yet-written overrides.json; /api/matches has `pipeline`, and the Pipeline tab shows a note instead of calling /api/status for a match without match_config.json).
- [x] Court constants drift: net height 0.90 (ball flight fitter) vs model.COURT 0.88/0.92 vs players 0.9. Done round 2 (court.net_tape_height from schema.COURT, parabolic sag, used by the fitter and the players' net-tape row).

## Structure ratchets (tests/structure/allowlist.json: each entry is debt; remove it when fixed)
- [ ] Split the 6 over-budget files: ball_flight.py 1129, tools/ball/labels.py 1197, calibrate.py 844, run.py 841, web/js/model.js 612, scripts/ui-snapshots.mjs 516. Do it refactor-first when a feature next touches one.
- [ ] Layering: shots.py uses ball_flight.Chain (move Chain behind a public ball reader); the Astra scripts import each other (astra_merge→astra_annotate, astra_endings→astra_merge, astra_adjudicate→astra_endings: shared code belongs in astra_job.py or a small module).
- [ ] astra_adjudicate.py is not a stage in run.py, so adjudication.json has no declared owner. Make it a stage, or record why not.
- [ ] 29 functions above complexity 15 are capped at their current value (test_complexity.py); bring them down as they are touched.
- [ ] Gaps in the checks (G6-status.md "Left out"): writes through paths built by hand, one script shared by two stages (astra_merge.py), no layering rules for viewer/, ui/, insights/, src/.
