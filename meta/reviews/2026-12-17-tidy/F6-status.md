# F6 (analyses + insights + score.js) resume note

Branch: worktree-agent-a79e5b58be5994eaa (based on 761f098, tidy/sturdy-base).
Last gate-passing commit: 9c09f27 (test.sh 35/35, golden web,model 127/127 identical).
UI snapshot check last passed at 4da391e (after the last index.js/jobs.js change).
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

## In progress
Nothing uncommitted.

## Next steps (planned order, each its own commit, gates before each)
6. N-7 score.js predicates (winsGame / setOver / validSet / game-point) with a table test
   comparing old and new before swapping summary.js, pressure.js, highlights.js.
7. N-9/N-10 rule candidate helper + named thresholds (0.5 winner note vs 0.6 engine ⚠, distinct
   names). Do NOT abs() error-zone magnitude (negative values are rejected today).
8. N-12 one per-match cache registry (lineups cache never invalidated: preserve, document).
9. N-13 player lookup, N-16 util.js split, N-20 test harness, N-21 real-match pins -> invariants.
Notes: shotClip's next-shot lookup requires isNum(t), nextShot does not: not interchangeable.
Gates: see the F6 brief (test.sh, golden --only web,model, ui-snapshots check at the end).

## Needs F5 (outside F6 files)
- Dead exports in model.js: PHASE_KINDS, isPractice, nearestEvent, segmentAt, toDisplay.
