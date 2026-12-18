# G2 status (fusion and run.py), round 2

Branch: worktree-agent-abc2e0f2d1356bed3 (tidy/sturdy-base 25b8ac4 merged in, commit 2dbbec5). All four items
and the coordinator's extra item done.

## Items
1. **P-17 stage inputs: done** (commit 2fdfa69).
   - Code inputs are derived: `run.code_inputs(script)` = the script plus every `pipeline/` module
     it imports, transitively (AST walk, function-level imports included). `MOVED_CODE` is gone.
     Used by activity, rallies_local, astra_merge, ball, shots, fuse. Calibrate, players and the
     Astra stages still leave their code out on purpose (`run.stages` docstring says why).
   - Data inputs added (what each stage's code actually reads):
     players ← match_config, overview; rallies_local ← match_config, overview; activity ←
     match_config; astra_merge ← players.json (line-ups), overview(+ overview_*.json answers),
     match_config; ball ← players.json, match_config, `pipeline/models/ball_verifier.pt`
     (+ ball_flight, ball_verify, config, lineup_rules ... through imports); shots ← source video,
     overview (line-ups without players.json), match_config; astra_endings (report only) ←
     source, calibration, players.json, overview; fuse ← overview also in the no-Astra mode.
     The Astra stages leave out match_config on purpose (it holds changeovers/phases their
     questions do not depend on; a "stale" on a paid stage after every config edit would invite
     a re-ask).
   - players now runs `players.py all` and then `players.py export`: `all` only re-exports when
     identities.json is newer, so without this a new overview/config would leave players
     perpetually stale and players.json unchanged (the P-17 naming bug itself).
   - tests/pipeline/test_stage_inputs.py rewritten: a synthetic import-closure test, a check that
     each code stage lists its whole closure, and a static scan of each stage's code for the
     files it reads (artefacts.artefact/artefact_rel("name"), overview/players_json, config.load
     followed through library functions, model file names) that fails when one is not an input
     or output; reasoned exemptions in `NOT_READ_BY_THE_STAGE` (themselves checked to still be
     read). The scan found astra_merge ← players.json and shots ← overview, which I had missed.
2. **No-Astra ball events: done** (commit 579b55e). `ball_events(works, ball, by_rally_id)`:
   ball.json's `ext.rally_id` is used only when the source's rallies are the ones the ball stage
   tracked (`AstraRallies.ball_rally_ids = True`, keyed by `w.ann["id"]`); `LocalRallies` →
   by time only (rally window ± 0.5 s). Before, `finish()` popped `ext.astra_id`, so the dict
   was `{None: last rally}` and every event without a rally id fell to the last rally.
   Astra mode: `w.ann["id"]` == the old `ext.astra_id`, so court7 is unchanged.
3. **Endings: one rule, by id: done** (579b55e). `evidence` now uses `FuseInputs.ending_for` like
   trimming, phantoms and hitters; `match_ending` and its time window are gone. Why id: the
   endings pass asks about one annotations.json rally and records its id (exact link); time
   matching (start − 1 s .. end + 3 s) can pick a neighbouring rally's ending, and local
   (no-Astra) windows are not the rallies any endings record describes. court7: 195/195 rallies
   matched by id, the time fallback was never used, so no output change.
4. **Line-up before the first from_s: done** (579b55e). `_lineup_at_strict` → `lineup_teams_at`,
   which delegates to `lineup_rules.lineup_at` (a time before the first line-up gets the first
   one; docstring says so). Unit tests on a synthetic line-up (before, at and just before a
   boundary) in tests/pipeline/test_fusion_units.py, plus a synthetic ball-events test (by id /
   by time / no-Astra) that fails on the old code.

5. **Extra (coordinator): overview estimate counts only usable parts: done** (commit 9fd7cdd).
   `run._estimate_overview` counts a cached `overview_*.json` as answered only if
   `overview_usable(r)` holds (status ok or absent, and an answer). That rule (added by G3 in
   astra_annotate.py) is moved to `astra_job.py`, and `astra_annotate.overview_usable` is now an
   alias of it, so astra_annotate run, astra_merge and run.py share one definition. Why it moved:
   astra_annotate imports pandas, and run.py is standard library only (it runs under the system
   python3). astra_job.py is standard library only. tests/pipeline/test_run.py: an unusable part
   (status incomplete_delivery) is not counted as answered. court7 estimate unchanged (0 calls,
   2 parts). Golden identical.

Not touched: P-6 set breaks, Astra usable-answer rules (parked).

## Gates (worktree clean)
Final run after the merge and all commits (logs in /tmp/claude-1000/s/369534157311/scratchpad/round2/G2/):
1. scripts/test.sh: all 49 suites passed.
2. test_astra_cache.py --check: 74 differences, all `items[*]/dry_run_stdout_sha`. They are the
   ones G3 reported (the dry-run command line no longer has the local-video flag, A-1), inherited
   through the merge. No cache key, lookup, ask argument, prompt or write differs. Before the
   merge (G2 items 1-4 only) the check reported "snapshot identical".
3. golden check: IDENTICAL, 393/393 (also identical before the merge). Intended golden
   differences: none. Item 2 changes only no-Astra runs that have a ball.json, and golden's
   noastra variant has none. Item 3: on court7 every rally matched its ending by id. Item 4:
   every line-up starts at 0.0.
4. UI snapshots: check passed (rc 0, no differences).

## Stages to rerun on the real match (orchestrator; I ran none)
- None is needed for items 2-4 to take effect on court7 (no output change). Fuse is already stale
  on main for code reasons and will pick these up on its next run.
- With the new inputs, `run.py status` on the real data (main checkout's files, new rules)
  shows `players` stale in addition to what was already stale (match_config.json is newer than
  players.json). Before: activity, rallies_local, astra_annotate (report only), astra_merge,
  ball, shots, fuse stale; players fresh. After: the same plus players. `run.py all` would
  therefore rerun players (`all` from its caches, then `export`), and then rallies_local,
  astra_merge, ball (track resumes from checkpoints, then export), shots, fuse.
- Note for the future: an edit to match_config.json now makes every local stage after calibrate
  stale (activity, players, rallies_local, astra_merge, ball, shots, fuse). That is correct
  (they read it) but costs a players export + ball export + shots per edit. `ball.py track`
  keeps existing per-rally checkpoints, so a change that should refit flights still needs a
  forced re-track (pre-existing, ball area).
