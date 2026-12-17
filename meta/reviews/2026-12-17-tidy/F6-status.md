# F6 (analyses + insights + score.js) resume note

Branch: worktree-agent-a79e5b58be5994eaa (based on 761f098, tidy/sturdy-base).
Last gate-passing commit: e1a65d0 (tidy/sturdy-base 33a74dd merged; test.sh 43/43, golden web,model 127/127).
UI snapshot check: run on the final commit (see the final report).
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
- F5 request 3: one isNum in analyses/common/num.js; web/index.html modulepreload line (decb7aa).
- N-8 (part) util.isServeFault re-exports model's; N-17 isPt, NAMED_SHOT_TYPES, SHOT_TYPES (6216b46).
- N-20 tests/analyses/harness.mjs; N-21 real-match pins -> invariants; score.mjs real optional (747c5e0).
- docs/ANALYSES.md accuracy (7de9417). Merged tidy/sturdy-base twice (1ec171e, e1a65d0).

## In progress
Nothing uncommitted.

## Next steps
F6 plan complete. Skipped or deferred (reasons in the final report): N-11, N-14 (behaviour /
view changes), N-16 full util.js split (needs modulepreload lines in web/index.html for every
new eager module), N-18 (docs only), N-22, N-23 (F8), the remaining N-8 fallbacks, the
fixed per-rule confidences of N-10, and the rule-local mean/median copies (NaN semantics differ).

## Needs F5 (outside F6 files)
- Dead exports in model.js (done by F5).
- app.js restoreMoment: use resolvePlaylist(match, id, run(match, "highlights")).
