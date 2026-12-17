# F5 (web shell) resume note

Branch: `worktree-agent-abc8501cf2282195e` (worktree `.claude/worktrees/agent-abc8501cf2282195e`), based on 761f098.

## Gate state
- 761f098 (base): all three gates pass.
- 55d4962 (kit split): test.sh 35/35 and golden web,model IDENTICAL. The UI snapshot check was stopped at shutdown before it finished.
- 2353185 and 92b890d: not gated.

So the last fully gated commit is still 761f098.

## Commits so far
1. cccd562 WIP: kit modules added. 55d4962 supersedes it.
2. 55d4962 W-3: views/common.js split into views/kit/ (dom, format, labels, tooltip, play, controls, court,
   outcomes, lifecycle, uncertainty). Views import kit/* directly, common.js is deleted and the dead needsOf is dropped.
3. 2353185 W-2: the views' attribute-only builder is renamed hAttr. ui/dom.js h() is unchanged. Both headers document how the
   two kits differ. The tooltips stay separate, and their headers document how they differ.
4. 92b890d (WIP, not gated) W-8 + calibrate: a BALL_COLOURS palette in config.js, used by overlay, minimap, replayscene,
   explorer and calibrate. calibrate.js builds LANDMARKS and COURT_LINES from COURT.

## Next steps
1. Run the gates on HEAD with scratchpad F5/gate-rev.sh HEAD. If the scratchpad is gone, use the three gate commands from the brief.
   If the UI check fails, bisect 55d4962 / 2353185 / 92b890d. Then reword the WIP commit (or add a commit that says it is gated).
2. Then, in order: W-9 viewer/speed.js (Replay must not import viewer/controls) plus small key helpers in ui/keys.js;
   W-10 videoUrl() in ui/urlstate.js for app.js and review.js; W-11 ensureStylesheet in ui/dom.js (registry, insights, review; fix
   the registry header); W-6 viewer/rallycard.js + banner.js (keep the subscription order in the Viewer constructor); W-15
   ui/viewhost.js (keep the rAF→setTimeout order); W-16/W-13 dead code, including the model.js exports PHASE_KINDS, isPractice,
   nearestEvent, segmentAt and toDisplay (check tests/model parity, golden-analyses.mjs and the pipeline mirrors first);
   W-17 CSS merges (verify by computed style); W-19 server guardedWrite/atomicWrite; W-12 lifecycle helper.
3. Ball package request (B-9/B-22): extract ballMarker(match, t) and move ballTrail to web/js/balltrail.js, but only if
   pixel-identical. scripts/ball-bench.mjs and ballbench-lib.mjs depend on the overlay hooks, and the golden check runs the bench.
4. W-7: unifying the six court renderers would change draw order and segment splits, so it is not pixel-safe. Only the calibrate part is done.
5. For F8 (docs): docs/ANALYSES.md still mentions views/common.js.
