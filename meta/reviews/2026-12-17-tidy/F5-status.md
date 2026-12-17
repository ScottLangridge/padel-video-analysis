# F5 (web shell) resume note

Branch: `worktree-agent-abc8501cf2282195e` (worktree `.claude/worktrees/agent-abc8501cf2282195e`), based on 761f098.

## Last gate-passing commit
761f098 (baseline). All three gates passed there: test.sh 35/35, golden web+model identical, and ui-snapshots 160 files matching.
No F5 change has been gated yet.

## Findings done
None committed yet.

## In progress (WIP commit, not gated)
W-3: the new `web/js/views/kit/` modules are copied verbatim from `views/common.js`:
dom (h, s, clear, with a header that documents how they differ from ui/dom.js), format (isNum, NA, fmtTime, fmtNum,
fmtStat, fracText, cmp), labels, tooltip, play, controls (chips, exportBar, section, empty, tile, legend),
court (P, court, heatOpacity, heatLegend, marker, markerSwatch), outcomes (OUTCOMES, outcomeGroup),
lifecycle (listen, rerenderOn; needsOf dropped as dead), uncertainty.
Nothing imports them yet. common.js is unchanged, so the app behaves the same.

## Next steps
1. Point each view's imports at kit/* (the per-view name lists are in the current `import … from "./common.js"` lines), delete common.js, run `node --check` and the gates, commit.
2. W-2: keep both DOM kits. Rename the views' attribute-only `h` (e.g. `hAttr`), or else document it only; keep the tooltips apart (they look and place differently).
3. Then, in order: W-8 COLOURS in config.js; calibrate.js LANDMARKS/COURT_LINES from COURT (identical values; ui-snapshots does not cover calibrate);
   W-9 viewer/speed.js plus small shared key helpers (ui/keys.js: blocked/keyName/run); W-10 videoUrl in urlstate;
   W-11 ensureStylesheet; W-6 viewer/rallycard.js + banner.js (keep the subscription order in the Viewer constructor);
   W-15 ui/viewhost.js (keep the rAF→setTimeout order); W-16/W-13 dead code (check tests/model parity and
   golden-analyses.mjs first); W-17 CSS merges (check computed styles); W-19 server guardedWrite/atomicWrite; W-12 lifecycle.
4. W-7: unifying the six court renderers would change draw order and segment splits, so it is not pixel-safe. Do only the calibrate part.
5. Gate helper: /tmp/claude-1000/s/369534157311/scratchpad/F5/gate-rev.sh <rev> runs the gates on a detached copy, so editing can continue. The scratchpad may not survive a reboot. Recreate the helper from the gate commands in the F5 brief.
