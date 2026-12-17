# Fresh-eyes review: web refactor 8ba2148..db7b264 (web, src, scripts/*.mjs|cjs)

Scope read: the full diff (7.3k lines), AGENTS.md, docs/WEB.md, docs/ANALYSES.md, meta/reviews/2026-12-17-tidy/{web-architecture,ball,F5-status}.md.
Method: line-by-line diff of every non-mechanical hunk. For the views I diffed the old files with `h(`→`hAttr(` substituted, which leaves only real changes. I scripted import-set checks (old common.js imports vs new kit imports, per view), checked the app.js static import graph against the modulepreload list, grepped every removed export over web/tests/scripts/src/tools, and ran `node tests/server/run.mjs` (37/37 pass).

## (a) Behaviour changes

**None found.** I checked these uncovered paths and found them equivalent, with evidence:

- **View host** (`ui/viewhost.js` vs old `app.js:131-176`). The function body is verbatim: the unmount order, `player.pause()` on leaving the Viewer, the mount token, and `rAF → setTimeout(mount, 0)`. The URL write changed from a hand-edited `URL` to `buildUrl(location.href, {view})`. `buildUrl` drops `view=viewer` and keeps the other params (`urlstate.js:28-38`), so the URL is the same.
  - The removed `state.set("view")` had no reader: grep finds no `get("view")` or `on("view")`. It was not in PERSIST, and nothing used `"*"` or `snapshot()`. `ui-snapshots.mjs` uses only `padel.state.patch`.
  - `app.showView` is now an arrow over a `const host` declared later. It is reached only through `ctx.player.playlist` after a view mounts, so there is no TDZ risk.
- **Keyboard** (`viewer/keyboard.js`, `views/replay.js:320-336`, `views/review.js:159-185`). `ignoreKey`, `keyName` and `runShortcut` are the old inline code verbatim: same guard order, preventDefault, then blur the focused BUTTON, then fn. The `e.repeat` A/B early-return and the Escape/`?`/helpOpen ordering are unchanged.
  - `onActivateKey` (explorer row, highlights item, insights stat, `playable`) has the same Enter/Space test and preventDefault. `playable` still passes `e`, so stopPropagation still happens.
- **Replay speed chips.** `syncSpeed` now calls `chips().setValue`, which also updates the closure `value`. In single mode a click always overwrites `value`, so nothing visible changes.
- **Viewer.** The `RallyCard` and `renderBanner` bodies are verbatim moves. The subscription order in the `Viewer` constructor is unchanged. `RallyCard` is created before `player.on("frame")` is registered, so `drawCursor` never runs on undefined. `renderPlayers` returns the reset button and `viewer.js:61` places it with `rosterEl.after`, which gives the same DOM position.
- **Store/emitter.** The only removals are the `"*"` emit, `snapshot()` and the `view` key. No dynamic `state.get(var)` reads any of them (the only variable-key use is `viewer.js:114`, which reads padBefore/padAfter).
- **Worker protocol.** The `recompute` flag was only sent by `client.js:218` (always true). Nothing else sends or reads it (grep over web/tests/scripts). The worker now always runs `invalidate` + `start` in `finally`, which is the same as before.
- **Cache invalidation.** `forgetMatch` clears the matchCaches that exist: `index.js` results, `util.js` sampleCache and `common/formation.js` pair rows. These are exactly the three that the old `invalidate()` cleared (`cache.delete`, `invalidateSamples`, `invalidatePairRows`). Untouched: `lineups.js`, `movement.js` winCache, `balltrack.js`, plus the `onInvalidate` listeners (shotdata, insights reports). Invalidation happens at the same moments.
- **Analysis deps.** The `needs`→`ctx.deps` change: every reader of the old `opts.deps`, `opts.results` and `opts.resultsFor` was migrated (coordination, partners, comparison). `planKeys` now uses `byId.comparison.needs`, which is the same id list as DEPENDS.
  - comparison's `colPlayers` fallback was dead. `teamColumns` always sets `players` (`lineups.js:135,140`), and `[]` is not nullish.
- **Server.** `beginWrite` keeps the old check order and the same status codes and bodies: 403 refused, then 400 bad id, then 404 with the same texts, then the body errors.
  - `atomicWrite` keeps the same temp file + rename in the same folder. The calibration temp name gains a random suffix, which nobody can see.
  - `pipelineStatus` changed `accessSync` to `await fsp.access` with the same result.
- **hAttr vs h.** Every view call site that used the old `common.js h` now uses `hAttr`, which is byte-identical to it. No view switched to `ui/dom.js h` or the reverse. `rallycard.js` and `banner.js` keep `ui/dom.js h`, as `viewer.js` did.
- **Other.** `ensureStylesheet` gives the same `data-pv-*` marker and the same insertion order (insights, then review, then views.css from the registry body). The modulepreload list matches app.js's eager static graph exactly: nothing missing, nothing extra, no typos. All `BALL_COLOURS` values equal the old literals. The two removed CSS duplicates are covered by later or superset rules (`.pv-tile-sub` at views.css:366, `.pv-muted` at :44).

## (b) Structural defects / half-done refactors

1. **B-9 is half-done; `ballMarker` is dead code.** `web/js/balltrail.js:47` `ballMarker(match, t)` has no caller in web/, scripts/ or tests/. The B-9 fix (`meta/reviews/.../ball.md:91`) said the trail layer should draw from it and that `markerAt` and `ball-marker.mjs` should call it, with "no stub, no second ballTrail". None of that happened:
   - `scripts/ballbench-lib.mjs:59-68` `markerAt` still drives `layer.draw` through a canvas stub.
   - `scripts/ball-marker.mjs:15-21` still calls `ballTrail` a second time to recover conf and run.
   - The overlay uses `trailMarker`/`trailSeen` and not `ballMarker`.
   - docs/WEB.md:181 advertises `ballMarker`, and F5-status says it was "checked equal to the bench's marker at 100k times".

   Either wire it in or delete it.
2. **The `overlay.js` re-export shim stays alive only because its importers were not moved.** `viewer/overlay.js:22` has `export { ballTrail }` "for the bench scripts and tests". Its importers are `scripts/ball-marker.mjs:7` and `tests/viewer/ball.mjs:3`. Point them at `web/js/balltrail.js` and drop the shim.
3. **The W-15 `resolvePlaylist` change is half-done.** `analyses/highlights.js:34` `resolvePlaylist` was added "for the deep-link restore", but it is used only by `tests/analyses/insights.mjs`. `app.js:155-161` `restoreMoment` still imports `run` + `playlistLabel` and reads `.byId[...]` itself, which is the exact coupling W-15 flagged. F5-status says this was deferred to the analyses package, and the analyses package then did not do it either.
4. **Two per-match invalidation mechanisms remain.** Commit 95dd8f6 says "one per-match cache mechanism", but `views/shotdata.js:24-25` and `insights/engine.js:198-199` still use a private `WeakMap` + `onInvalidate`. Only three caches use `matchCache`/`forgetMatch`. The `util.js:162-173` header explains the lineups exemption but not these two.
5. **Same export name, different contracts.** `analyses/util.js:49` `playerName` returns `undefined` when there is no name. `views/kit/labels.js:7` `playerName` returns the id, or `"?"` when id is falsy. `insights/util.js:21` `name` returns the name, else the id, else `"?"`. Auto-import or a copy-paste between layers will silently change the labels. Rename one of them (for example `nameOf` / `displayName`).
   - Relatedly, `playerById` (`util.js:44`) and `playerOf` (`kit/labels.js:6`) differ only in `undefined` vs `null`.
   - `playerById` is exported but has no importer outside util.js.
6. **`analyses/util.js` is a grab-bag that keeps growing.** It now holds number helpers, player lookup, the cache registry, shot-type vocabularies, `isPt`, prev/next shot, `typeConfidence` (824d9e3 folded moments.js into it), clip helpers, and re-exports of `isNum`, `isServeFault` and `isPoint`. This is the opposite direction to the views/kit split. The cache registry in particular is infrastructure and belongs in its own module (for example `analyses/common/cache.js`).
7. **Cross-package placement.** `views/replay.js:23` imports `viewer/speed.js`. W-9 flagged "a view imports the transport's speed policy"; the policy moved to a new file but stayed in `viewer/`.
   - `ui/rallyfilter.js` is pure domain logic (filters and `rallyLength`) under `ui/`, so the analyses cannot use it. `rally_length ?? n_shots ?? 0` is still re-spelled in `analyses/highlights.js:20`, `views/replay.js:61`, `views/review.js:352` and `ui/csv.js:46`.
8. **`views/kit/controls.js` mixes layout atoms with the CSV export.** It holds `section`, `tile`, `empty` and `legend` together with `exportBar`, so every view that wants `section()` also loads `ui/csv.js` + `ui/share.js`. This is mild, but it is the kind of coupling the W-3 split was meant to remove.

## (c) Polish

9. **Stale docs and comments that still name deleted modules.**
   - docs/ANALYSES.md:109, :149 (the "Add a view" example imports `{ h, ... } from "./common.js"`, which is now broken), :166, :169 and :266 still describe `views/common.js`. Commit 7de9417 claims ANALYSES.md was brought up to date.
   - `ui/results.js:17` says "views/common.js".
   - `css/app.css:431` and `ui/tabs.js:6` say "app.js showView" (it is now `ui/viewhost.js show`).
   - docs/BALL_BENCH.md:11 (canvas stub) is accurate only because of finding 1.
10. **The `isNum` copy-paste survives.** `views/kit/format.js:5` exports it, yet `views/{highlights:19, insights:20, playercard:21, serves:20, stats:16}.js` keep local copies. Also `confidence.js:7`, `score.js:356` and `ui/csv.js:8` (there are 13 copies at 8ba2148 and 10 now).
11. **`tests/analyses/worker.mjs:89,104` still call `rallyChanged(W, r, change)`** with the third argument that was removed from the signature (`client.js:46`).
12. **Leftover compatibility wrappers.**
    - `insights/summary.js:12` `winsGame` is a one-line adapter over `score.js winsGameOn` and is kept only for tests.
    - `insights/util.js:31` `COACHABLE_TYPES = NAMED_SHOT_TYPES` is an alias. It shares the same array object, so it is mutable through either name.
    - `util.js` `export { isServeFault }` (re-exported from model.js) should be imported from model.js directly by serves/rallies.
13. **`kit/format.js` holds `cmp`** (a table sort comparator), which is not formatting.
14. **`analyses/index.js:52` defines `depsOf` per compute.** It is rebuilt on every non-memoised `run()`, even for plugins without `needs`, and is then passed in ctx unused. The cost is negligible, but `ctx` could be `undefined` when `a.needs` is empty, to match the comment "A plugin called directly gets no ctx".
15. **`src/server.js:257-258`** puts `let tmpSeq` between the doc comment and the function it documents, so the JSDoc attaches to the `let`.

## Not checked

- I ran no browser interactions. The (a) findings come from code equivalence, not live runs.
- I did not re-run the golden or ui-snapshot gates.
- I did not review the analyses/insights rule internals beyond the deps/caching wiring, because the byte-identical gate covers them.
