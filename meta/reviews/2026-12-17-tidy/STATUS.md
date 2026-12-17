# Tidy-up status: resume point

Branch `tidy/sturdy-base`. Plan and rules: [PLAN.md](PLAN.md). The audits (P, B, A, W, N, X, R) are the
other files in this folder.

## Gates (run all of them after every merge)
```
scripts/test.sh
.venv/bin/python tests/pipeline/test_astra_cache.py --check work/golden/astra_snapshot.json
GOLDEN_OUT=/tmp/golden-main scripts/golden.sh check                       # 393 files, must say IDENTICAL
UI_OUT=/tmp/ui-main node scripts/ui-snapshots.mjs check                   # 160 files; after web merges
```
The baselines live in work/golden/ (gitignored, recorded at 8ba2148 / 761f098). Never re-record them
during the tidy-up. Worktree checks: set GOLDEN_REF / UI_REF to the main checkout's work/golden
(docs/PIPELINE.md "Golden regression check", docs/WEB.md "UI regression snapshots").

## Done and merged into tidy/sturdy-base (all gates green)
- Safety nets: golden check (751f4af), UI snapshots (761f098), Astra cache/key/argv gate (F3).
- F4 other stages: players.py → pipeline/player_tracking/, media.py, player_tracks.py, calibrate main split.
- F3 Astra layer: astra_job.py, astra_clips.py, jsonio.py (atomic writes), adjudication round 2 as config.
- F1 fuse/model/scoring: fuse.py → pipeline/fusion/ (14 modules), model.py split behind its facade,
  config.ARTEFACTS, one scoring-rules owner. All gates green after the merge.

- F2 ball: merged (ball.py → ball_camera/cache/detect/seeds/rally/export/params + court.py; research
  tools → tools/ball/). `--match` now defaults to config.default_match() instead of the hard-coded court7
  id: identical today (court7 is the only match with a match_config), listed for the user. Optional:
  re-run the track_rally equivalence harness (rebuild it from F2-status.md).

## In flight at shutdown (worktree branches; each has a <pkg>-status.md resume note)
- F5 web shell: branch `worktree-agent-abc8501cf2282195e`, HEAD 1db711e. Last fully gated commit: 761f098
  (the base). 55d4962 (views/common.js → views/kit/*) passed test.sh + golden, but the UI check was cut
  off. 2353185 (hAttr rename) and 92b890d (BALL_COLOURS in config.js; calibrate.js from COURT) are NOT
  gated. Next: run all three gates on HEAD (bisect the three commits if the UI check fails), then follow
  the order in F5-status.md. W-7 (one court drawing) is not pixel-safe; do only the calibrate.js part.
- F6 analyses/insights: branch `worktree-agent-a79e5b58be5994eaa`, HEAD e381543. Last gated commit:
  6fa3188 (N-15, N-19, N-3). Next: N-4, then the order and traps in F6-status.md. Needs F5: 5 dead
  model.js exports.
Gate helper scripts in /tmp scratchpads will not survive a reboot; rebuild them from the gate commands
above. The baselines in work/golden/ are on disk and do survive.
Worktrees are under .claude/worktrees/. Commits starting "WIP (not gated):" are NOT verified. Gate
them, or drop them, before merging.

## Remaining steps
1. Finish F5 and F6 (resume from their status notes), then merge them one at a time, with all gates after each.
2. Integration pass: adopt the shared helpers across packages (media.py in astra_endings, ball and run.probe;
   player_tracks in fusion and ball; jsonio for the other JSON writers; config.artefact paths;
   fuse ENDING_HOW → astra_endings.HITTER_WINS; run.py unanswered_chunks → the Astra AnswerIndex;
   hits_audit comment about PHANTOM_MODEL → fusion/rallies.py).
3. F7 tests and repo hygiene (shared test helpers, test_merge real-value pins, skip reported as PASS,
   zz-/zz_ prefixes, `!pipeline/models/*.pt`, `.claude/` in .gitignore, sklearn pin, ASTRA_USAGE table).
4. F8 docs and meta (AGENTS.md contradiction and structure, TASKS.md cleanup, PLAN.md, README numbers,
   new module paths).
5. Fresh-eyes review of the whole diff 8ba2148..HEAD. Then final gates, and a summary for the user with
   the "Deferred" list from PLAN.md plus the behaviour issues the packages reported (below).

## Behaviour issues found by the packages (not changed; for the user)
- fuse: ball events in no-Astra mode keyed by ext.astra_id (last-rally fallback); endings match by id
  in trimming but by time in evidence; line-up lookup raises IndexError before the first from_s (kept).
- Astra: different "usable answer" rules per job, now explicit and commented "deliberately preserved".
- Committed shots.json / rallies_local.json are stale versus the current code (pre-existing; refreshing
  them would be new progress).
- UI: two 404s on the synthetic match (/api/status, overrides.json), pre-existing.

## Update (usage limit reached; resume from here)
Merged into tidy/sturdy-base since the entries above, all gates green after each merge (43 suites,
golden 393/393 identical, Astra cache snapshot identical, UI 160 files matching): F5 web shell,
F6 analyses/insights, F9 pipeline integration (shared media/player_tracks/jsonio/artefact paths,
--match helper, run.py MOVED_CODE stage inputs), F8 docs/meta (AGENTS.md restructure, PLAN.md as built,
TASKS.md cleanup with a "Tidy-up follow-ups (user decisions)" section). Fresh-eyes reviews:
review-pipeline.md, review-web.md (in this folder).

Still on worktree branches when the limit hit (each should have an Fn-status.md; check `git log` on it):
- F7 tests/repo hygiene: branch worktree-agent-adfc80ca0bc51c0cb
- F10 pipeline review fixes: branch worktree-agent-a07dc2dbd9514bb54. MUST land: logo masks applied to every
  video again (a refactor regression, affects new matches only), staleness inputs (config.py for fuse,
  mask module for ball), v1 cache fallback check.
- F11 web review fixes: branch worktree-agent-af56e1af4b2ce32a7 (ballMarker wired into the bench,
  resolvePlaylist in app.js, caches, grab-bag splits, stale comments)
- F8 follow-up R-8 (5 match.json keys missing from SCHEMA.md): branch worktree-agent-ac96079ea7abe052d,
  may or may not have a commit after b830dd7.
Next: gate and merge each one (all four gates), then final full gates and the summary for the user.
Cleanup left for the end: remove merged worktrees under .claude/worktrees (delete the .venv/assets/work
symlinks inside each first; never rm -r through them).

## Final state (7d48c80 + this note): tidy-up complete
All packages merged (F1–F11). Final gates on 7d48c80: test.sh 48/48, Astra cache snapshot identical,
golden 393/393 identical, UI snapshots identical. The stages the golden check does not cover
(calibrate, calib_setup, players, activity, shots pose, ball track on 4 rallies, CLI surface, run.py
status/dry-run) were run side by side at 8ba2148 and 7d48c80 on the same inputs: byte-identical
apart from timestamps and the commit id ([equivalence.md](equivalence.md)).
Accepted interface changes (no output change): research tools run as `python -m tools.ball.<name>`
(old `ball.py check`, `ball_verify.py dataset|train|sheet`, `ball_labels.py`, `ball_diag.py` are gone);
ball tools default `--match` to the only match instead of a hard-coded id; help texts reworded;
run.py counts moved code as stage inputs, so ball/fuse/shots/astra_merge show stale once after the
merge (rerunning them reproduces the same outputs).
Open decisions for the user: meta/TASKS.md "Tidy-up follow-ups (user decisions)".
Agent worktrees and branches were removed after confirming each was fully merged.
