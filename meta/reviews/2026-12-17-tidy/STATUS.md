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

## In flight at shutdown (worktree branches; each has a <pkg>-status.md resume note)
- F2 ball: branch `worktree-agent-a523d05eae3583c7a`. Code finished and gated through 6963d3f;
  751792a adds the note. ball.py → ball_camera/cache/detect/seeds/rally/export/params + court.py;
  research tools → tools/ball/. Before merging:
  (a) review its `--match` default change (court7 id → config.default_match()), a small CLI behaviour
      change: revert it, or list it for the user;
  (b) its config.py accessors sit just before `if __name__`, which may conflict with F1's config.py;
  (c) optionally re-run the track_rally equivalence harness (rebuild it from F2-status.md).
- F5 web shell: branch `worktree-agent-abc8501cf2282195e`. Barely started: cccd562 is "WIP (not gated)":
  views/kit/* copied from common.js, not imported yet. Next steps are in F5-status.md. W-7 (one court
  drawing) is not pixel-safe; do only the calibrate.js part.
- F6 analyses/insights: branch `worktree-agent-a79e5b58be5994eaa`. 2dc9dbb gated (N-15 dead exports,
  N-19); 7e0f3b7 adds the note. Remaining order and traps are in F6-status.md. Needs F5: 5 dead model.js
  exports.
Gate helper scripts in /tmp scratchpads will not survive a reboot; rebuild them from the gate commands
above. The baselines in work/golden/ are on disk and do survive.
Worktrees are under .claude/worktrees/. Commits starting "WIP (not gated):" are NOT verified. Gate
them, or drop them, before merging.

## Remaining steps
1. Finish F2, F5 and F6 (resume from their status notes), then merge them one at a time, with all gates after each.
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
