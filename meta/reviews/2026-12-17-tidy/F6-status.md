# F6 (analyses + insights + score.js) resume note

Branch: worktree-agent-a79e5b58be5994eaa (based on 761f098, tidy/sturdy-base).
Last gate-passing commit: 824d9e3 (test.sh 35/35, golden web,model 127/127 identical).
UI snapshot check last passed at 95dd8f6 (after the last index.js change).
Gates helpers: scratchpad F6/gate.sh, F6/uiwt.sh <commit> (UI check on a detached snapshot).

## Done
- N-15 dead exports in F6 files: clientOf, BASIS_LABELS, addCounts, rallyPairId, LOW_CONFIDENCE,
  fracOf, plural, rulesById removed; prewarmTasks un-exported.
- N-19 always-true `recompute` flag dropped (client.js no longer sends it; worker always
  recomputes on a "rally" message); stale `rallyChanged(match, r, change)` comment fixed.
- N-3 servingBox / receivedPoints moved to analyses/common/serve.js (6fa3188); docs/ANALYSES.md reference updated.
- N-4 partnerships plugin in analyses/partnerships.js (06b6393).
- N-2 analyses/common/stats.js (insights/stats.js deleted; wilson/kn/pooled/rate moved) (5759890).
- N-1 + N-6 comparison via generic needs; compute(match, opts, ctx={deps, depsOf}) (4da391e).
- N-5 tunables in settings.js DEFAULTS (9c09f27).
- N-7 score.js rule predicates + table test (0c07be6).
- N-9/N-10 (part) rule helpers versus/bothBig/winnerNote/typeNote/CLIP_BLEND (b7f0e9c).
- N-12 util.js matchCache/forgetMatch; lineups cache exempt and documented (95dd8f6).
- N-13 util.js playerById/playerName (e4ae61d).
- W-15 (F5 request) highlights.js resolvePlaylist(match, id, result?) (21ceddf).
- N-16 (part) moments.js folded into util.js (824d9e3).

## In progress
Nothing uncommitted.

## Next steps (each its own commit, gates before each)
1. F5 request 3: one isNum for the analyses in analyses/common/ (util.js re-exports it). A new
   module in the eager import graph needs a line in web/index.html's modulepreload list
   (tests/viewer/run.mjs checks it): add it after merging tidy/sturdy-base, and say so.
2. N-8 hydrated-field re-derivations (conservative), N-17 constant lists where identical.
3. N-20 tests/analyses shared harness; N-21 real-match pins -> invariants (list each).
4. docs/ANALYSES.md accuracy pass; merge tidy/sturdy-base; all three gates; final report.
Plan changes: the full N-16 split of util.js is deferred: every new module util.js re-exports
joins the eager graph and needs web/index.html modulepreload lines (F5's file). F5 request 1
(W-4): lineups.js is already utilities only (partnerships.js split, 06b6393); every export
the shell uses stays at analyses/lineups.js.
Notes: shotClip's next-shot lookup requires isNum(t), nextShot does not: not interchangeable.

## Needs F5 (outside F6 files)
- Dead exports in model.js (done by F5).
- app.js restoreMoment: use resolvePlaylist(match, id, run(match, "highlights")).
