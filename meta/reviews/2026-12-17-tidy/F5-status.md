# F5 (web shell) status

Branch: `worktree-agent-abc8501cf2282195e` (worktree `.claude/worktrees/agent-abc8501cf2282195e`), based on 761f098.
Gate helper: scratchpad `F5/gate-rev.sh <rev>` runs the three gates on a detached copy of `<rev>`. Results go to `F5/gate-results.txt`.

## Gate state
All three gates (test.sh, golden web,model, ui-snapshots) pass on 1db711e, 4301a98 and 314d1b6.
4301a98 includes the earlier WIP commits cccd562 and 92b890d, so those are now gated.
Later commits are gated as listed in the final report.

## Done
- W-3: views/common.js split into views/kit/ (common.js deleted).
- W-2: the views' builder is renamed hAttr; the kits and tooltips stay separate, with documented differences.
- W-8: BALL_COLOURS in config.js. W-7 (part): calibrate.js points come from COURT.
- W-9: viewer/speed.js and ui/keys.js. W-10: videoUrl. W-11: ensureStylesheet and the registry header.
- W-6: viewer/rallycard.js and banner.js. W-15: ui/viewhost.js. W-14: renderPlayers returns its reset button.
- W-16/W-13: dead exports and keys removed, including model.js PHASE_KINDS, isPractice, nearestEvent, segmentAt
  and toDisplay. ui/rallyfilter.js. buildUrl now writes `?view`.
- W-17: CSS merges. W-19: server beginWrite/atomicWrite, plus a landmark parity test.
  W-12: subscriptions documented. W-18: chips setValue, onActivateKey.
- B-9/B-22 (web side): balltrail.js with ballTrail and ballMarker, checked equal to the bench's marker at 100k times.
- docs/WEB.md updated.

## Skipped / deferred
- W-7: unifying the court renderers is not pixel-safe.
- W-12: no defineView helper.
- W-13: no SIGNALS constant (the call sites span the analyses package).
- W-18: no sizeCanvas.
- W-21: changes failure paths, so it is a behaviour change.
- W-4 and the restoreMoment/resolvePlaylist change: these belong to the analyses package.
- W-1, W-5, W-22, L2: deferred as briefed.

## Next
Only the final gate run on HEAD and the report remain.
