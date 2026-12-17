# Tidy audit: web app shell and UI (2026-12-17)

**Summary**
1. The shell is in reasonable shape: one clock, one rAF loop, a narrow `ctx.player` facade (no view reaches past it), and views get analyses through `ctx.analyses.ready` + memoised `run()` as designed.
2. The mess is mostly *duplication across seams*. There are two DOM kits (`ui/dom.js` and `views/common.js`), two tooltips, two override-save paths, six court drawings, five copies of the ball/in/out palette, three keyboard dispatchers and three stylesheet injectors.
3. Overloaded modules: `views/common.js` (9 unrelated concerns), `viewer/viewer.js` (owns the rally card and the result editor), `analyses/lineups.js` (line-up domain + labels used by the shell + an analysis plugin), and rally presentation text is split over timeline/scoreboard/confidence/results.
4. One real latent bug came out of the duplication: `ui/players.js rename()` skips `corrections.persist`. It PATCHes `_pending_remove` into `overrides.json` and then wipes an unsaved revert (W-1). Fixing it changes behaviour in that edge case, so it needs its own commit outside the golden-diff pass.
5. Nearly every item below can be done with zero UI change by keeping the old import paths as re-export barrels. The risky ones are the `h()` merge (W-2) and anything that unifies text which currently differs in edge cases (W-5).

Method: I read every file in scope. Usages were checked with grep over `web/`, `tests/`, `scripts/` and `src/`. I ran a dead-export scan (exports with no reference outside their own file) and a scan for CSS classes that no JS or HTML references (dynamic class names checked by hand). Findings from `2026-12-17-web-model.md` and `-web-2.md` are not repeated unless still open (see the end).

---

### W-1: Two paths save the override layer; the rename path has a latent data-loss bug
- Where: `web/js/ui/players.js:75-95` (`rename`), `web/js/corrections.js:113-157` (`persist`/`persistNow`), `web/js/model.js:168-195` (local layer), `web/js/model.js:84` (pending removals).
- Problem: `corrections.persist` is the one correct save path: a per-match queue, `_pending_remove` stripped from the PATCH body, PUT+If-Match for removals, the same error texts. `rename()` reimplements PATCH and the error mapping by hand, outside the queue. It sends the *whole* local layer, including `_pending_remove`, then calls `clearLocalOverrides` on success. Confirmed by reading the code: if a result revert failed earlier and is still pending locally, a later rename (1) writes a junk `_pending_remove` key into `overrides.json` and (2) deletes the pending removal, so the reverted field comes back on reload. A rename can also interleave with a queued result save. Persistence is also spread over three modules: localStorage I/O in `model.js`, queue and server I/O in `corrections.js`, and a second copy of server I/O in a UI component.
- Fix: create `web/js/overrides-store.js` that owns the local key, read/write/clear of the local layer, the per-match queue, PATCH / PUT-with-If-Match and the `why(res)` messages. Generalise `persist(matchId, change)` to accept a plain patch (`{patch: {players: {P1: {name}}}}`) besides `{rallyId, set, remove}`. `rename()` then calls it and keeps only the toast. `model.js` keeps the pure `mergePatch` / `applyOverrides` and re-exports the local-layer functions for the worker client.
- Behaviour risk: medium for the bug fix: it changes what is written in the edge case, which is the point. Land it as a separate, labelled commit. The pure extraction (moving the functions, re-exporting) has no risk: `tests/review/run.mjs` stubs fetch/localStorage and covers persist; add a rename-with-pending-removal case.
- Effort: M
- Confidence: high (code paths read; `saveLocalOverride` returns the merged layer with `_pending_remove`).

### W-2: Two DOM kits with different semantics (`h`, `svg`/`s`, tooltips)
- Where: `web/js/ui/dom.js:4-45` vs `web/js/views/common.js:18-59`; `web/js/ui/tooltip.js` (`.tooltip`, used by the timeline) vs `common.js:118-138` (`showTip`/`tip`, `.pv-tip`, used by 6 views). Earlier review L7 left this DEFERRED; it is still open.
- Problem: 12 shell modules use `ui/dom.js h()`, 14 views use `common.js h()`. They differ. `dom.h` sets DOM *properties* for non-string values (`checked: true`, `value: 3`, `disabled`) and supports `--custom` / hyphenated style keys. `common.h` always calls `setAttribute` and `Object.assign(el.style)`, so `{style: {"--c": x}}` silently does nothing there. The SVG helpers also differ: `common.s` supports `on:`, `dom.svg` does not. There are two floating tooltip implementations with different placement and styles.
- Fix: keep one `h` / `svg` in `ui/dom.js` (a superset: add `on:` to `svg`) and make `common.js` re-export them. Before switching, grep the views' `h(` calls for property-vs-attribute cases: `checked: x || null`, `value:` numbers, `selected`, `disabled: … || null`, `tabIndex`. `dom.h` would set `checked` as a property, which is visually the same for initial render, but `value` on `<input type=number>` and `<option selected>` behave differently once the user interacts. Merge the tooltips into `ui/tooltip.js` with a `tip(el, lines)` helper that keeps the `.pv-tip` look for views.
- Behaviour risk: medium. Property vs attribute differences show up in form state (checkbox reset on re-render, select value). Catch them with Playwright screenshots of every tab plus a scripted toggle of each checkbox/chip.
- Effort: M
- Confidence: high (both implementations read; importer counts by grep).

### W-3: `views/common.js` is a grab-bag of 9 concerns, and a pure data module depends on it
- Where: `web/js/views/common.js` (420 lines); `web/js/views/shotdata.js:7` imports `OUTCOMES, outcomeGroup` from it.
- Problem: one file holds DOM helpers, number formatting, player/team labels, the tooltip, clip playback (`play`, `playable`), controls (`chips`, `exportBar`, which pulls in `ui/csv.js` and `ui/share.js`), layout atoms (`section`, `tile`, `empty`), court SVG + markers + outcome encoding + heat ramp, a sort comparator, subscription helpers (`listen`, `rerenderOn`, `needsOf`) and uncertainty decorations. `shotdata.js` is pure and tested in Node, yet it imports the outcome taxonomy from a DOM module.
- Fix: split into `web/js/views/kit/` files: `format.js` (NA, fmtNum, fmtStat, fracText, fmtTime), `labels.js` (playerOf/Name/Colour, teamName/Colour, playerTag, teamTag), `play.js` (play, playable), `controls.js` (chips, exportBar, section, tile, empty, legend), `court.js` (P, court, marker, markerSwatch, heatOpacity, heatLegend), `lifecycle.js` (listen, rerenderOn), `uncertainty.js` (uncLines, uncBar, withUncertainty). Move `OUTCOMES` / `outcomeGroup` (pure data) to `shotdata.js` or a small `outcomes.js`. Keep `common.js` as a re-export barrel, so no view import changes in the first pass.
- Behaviour risk: none (pure moves behind a barrel). `tests/views/run.mjs` imports explorer/shotdata.
- Effort: S
- Confidence: high.

### W-4: `analyses/lineups.js` is both a domain/label module for the shell and an analysis plugin
- Where: `web/js/analyses/lineups.js` (exports `rallyLineup`, `lineups`, `rotates`, `pairName`, `setsLabel`, `rallyTeamLabel`, `teamColumns`, `sliceMatch`, plus the default `partnerships` plugin). It is imported by `viewer/viewer.js:22`, `viewer/timeline.js:16`, `ui/scoreboard.js:8`, `ui/players.js:15`, `ui/results.js:4`, `ui/csv.js:6`, `views/review.js:17`, and listed in `index.html` modulepreload (with `analyses/util.js`, which it drags in).
- Problem: the Viewer's static start-up graph depends on an analysis plugin module and on `analyses/util.js`. Who-partners-whom and how a pair is labelled are model/presentation facts, not an analysis. An analyses refactor can therefore break or slow the shell.
- Fix: move the line-up domain (`rallyLineup`, `lineups`, `rotates`, `setOf`, `pairId`, `lineupKey`, `sliceMatch`) to `web/js/lineups.js` next to `model.js`, and the labels (`pairName`, `setsLabel`, `rallyTeamLabel`) to `web/js/ui/labels.js` (see W-5). `analyses/lineups.js` keeps the plugin and `teamColumns` and re-exports the rest. Update the modulepreload list (tests/viewer checks it).
- Behaviour risk: low (pure moves). The modulepreload test catches a missed preload.
- Effort: S
- Confidence: high (importers by grep). The analyses auditor may also flag this.

### W-5: Rally presentation text is scattered and re-implemented, with small divergences
- Where: `resultColour`/`resultText` live in `viewer/timeline.js:256-266` and are imported by `viewer.js`. `scoreLine` lives in the UI component `ui/scoreboard.js:13` and is imported by `timeline.js` and `views/review.js`. `endReasonLabel` lives in `confidence.js:64`, but `timeline.js:226` and `viewer.js:114` read `END_REASON_LABELS` directly. `describe()` is in `ui/results.js:10`. `pairName` is inlined in `viewer.js:148` and `ui/scoreboard.js:35`. The "NN% sure, methods disagree" line appears in both `viewer.js:161` and `timeline.js:232`. The "Ended" text appears in both `viewer.js:137` and `timeline.js:244`.
- Problem: the same facts about a rally are formatted in 4-5 places, and they already disagree. For an unknown `last_hitter` id the rally card says "Error, ?" while the tooltip says "Error". For a missing `end_reason` the card prints `undefined`-ish text while the tooltip prints "?". `confidence.js` (pure confidence maths) hosts a label helper.
- Fix: create `web/js/ui/rallytext.js` (pure) with `resultColour`, `resultText`, `scoreLine`, `endedText(match, r)`, `winnerStatus(r)` and `pairLabel(match, r, team)`, and use it in timeline, viewer, scoreboard, review and results. Re-export from the old locations. In the no-behaviour pass keep two variants of `endedText` (card / tooltip) so the edge-case output stays byte-identical; unify later as a deliberate UI change.
- Behaviour risk: low if the variants are kept; medium if unified (edge-case strings change). A DOM text snapshot of the rally card and the tooltip on synthetic data with an unknown hitter catches it.
- Effort: S-M
- Confidence: high (divergences read in code).

### W-6: `Viewer` owns the rally card, the result editor and the review shortcut
- Where: `web/js/viewer/viewer.js:107-206` (`_rallyCard`, `_resultEditor`, `_reviewLink`, `_shotCursor`), `:244-263` (`_banner`), `:208-226` (layers and settings panels).
- Problem: the Viewer is meant to assemble the parts (overlay, minimap, timeline, controls). Instead roughly 60% of the class is one side panel: the rally card with its shot list, auto-scroll cursor, winner/end-reason editor and "Review N unsure" link, which mutates `condensed` and `filters`. The card re-renders on four signals wired in the constructor. It is the largest piece of UI with no module of its own, and the correction UI is split between it and `ui/results.js`.
- Fix: create `viewer/rallycard.js` `class RallyCard { constructor(el, {match, player, state}); render(r); drawCursor(t) }` with the editor in it (or `ui/resulteditor.js`), plus a `viewer/banner.js` `PlaylistBanner`. The Viewer keeps the DOM skeleton, wiring and `draw(t)`.
- Behaviour risk: none (same DOM, same handlers). Playwright screenshots of the Viewer side panel before/after.
- Effort: S
- Confidence: high.

### W-7: The court is drawn six times from hand-written line lists
- Where: `viewer/overlay.js:55-71` (canvas, projected), `viewer/minimap.js:44-79` (SVG), `views/common.js:245-282` (SVG `court()`), `views/explorer.js:114-135` (canvas), `views/replayscene.js:65-80` (3D panels), `calibrate.js:25-28` (`COURT_LINES` with literal 5 / 10 / 6.95, bypassing `config.js COURT`; the landmark coordinates at `:11-24` are literal too).
- Problem: each renderer re-derives the same segments (service lines, centre line, back glass, side glass vs mesh split at `sideGlassLow[0]`, net overhang 0.25 / 0.3 m), with its own literals for the overhang. A court constant change, or a mistake in one copy, will not reach the others. Earlier review L7 ("two court drawings") is still open and the count has grown.
- Fix: add `courtSegments()` to `config.js` (or `web/js/court.js`) returning `[{kind: "line"|"service"|"centre"|"backGlass"|"sideGlass"|"mesh"|"net", a: [x, y], b: [x, y]}]` from `COURT`. Each renderer keeps its own styling and just maps kind to style. `calibrate.js` builds `LANDMARKS` / `COURT_LINES` from `COURT`. Do not unify the *look* (minimap bands vs view zone lines are intentional differences).
- Behaviour risk: low. The coordinates must come out identical (keep the 0.25 vs 0.3 net overhang per renderer as a parameter). Pixel-diff screenshots of the Viewer (court layer on), minimap, Serves, Explorer, Replay and calibrate.
- Effort: M
- Confidence: high.

### W-8: Ball / in / out palette copied into five JS modules, outside `config.js`
- Where: `viewer/overlay.js:21-23`, `viewer/minimap.js:15`, `views/replayscene.js:15-19`, `views/explorer.js:17-24`, `calibrate.js:114,121-122,181` (`#e4f25c`, `#5fd39a`, `#ff5d5d`, `#b9c4c2`). CSS also carries them as tokens (`app.css:15-21`) plus literal fallbacks in `views.css`, `insights.css` and `review.css`.
- Problem: `config.js` says "Change things here, not in views/analyses" and holds `TEAM_COLOURS` and `PLAYER_COLOURS`, but the ball/outcome colours are hard-coded per module. Explorer even has a third mechanism (reads `--pv-o-*` CSS vars with JS fallbacks).
- Fix: add `export const COLOURS = { ball, in, out, unknown, netHit, wall }` to `config.js` and import it in overlay, minimap, replayscene, explorer and calibrate. Leave CSS on its tokens (app.css is the CSS source of truth). A comment in each place points to the other.
- Behaviour risk: none (same values).
- Effort: S
- Confidence: high (grep of literals).

### W-9: Three keyboard dispatchers re-implement the same guard and dispatch; a view imports the transport's speed policy
- Where: `viewer/keyboard.js:8-41`, `views/replay.js:315-335`, `views/review.js:165-190`; `views/replay.js:19` imports `SPEEDS, stepSpeed, toggleSlowMo` from `viewer/controls.js`.
- Problem: each handler repeats the modifier / `isTyping` / `helpOpen` guard, the `key.length === 1 ? toLowerCase` normalisation, the held-key `e.repeat` rule for answer keys, `preventDefault` and the "blur a focused BUTTON" trick. Ownership is implicit: the Viewer's handler is global and gated by `isViewerActive`, while the other two add and remove window listeners. Escape-clears-playlist fires from every tab, including inside Review's H mode. Replay reaches into the Viewer's transport-bar component for speed logic. The help sheet (`ui/help.js SHORTCUTS`) is a separate hand-written list.
- Fix: create `ui/keys.js` `bindKeymap(target, actions, {when, noRepeat: [...]}) -> unbind`, holding the shared guard, normalisation and blur, used by all three. Move `SPEEDS`, `SLOW_MO`, `stepSpeed` and `toggleSlowMo` to `viewer/speed.js` (controls re-exports). Optionally derive the help rows from the keymap.
- Behaviour risk: low. Key routing is subtle (capture order, Escape precedence). A Playwright script pressing each documented key on Viewer, Replay and Review checks it.
- Effort: M
- Confidence: high.

### W-10: Review re-derives the video URL from the address bar
- Where: `web/js/views/review.js:34-39` (`videoSource(match)` parses `?video` / `?video_offset`) vs `web/js/app.js:98,187-188`.
- Problem: the `?video` / `?video_offset` dev aids and the proxy path rule are implemented twice. `ctx.player.videoSource()` exists for "a second element on the same file", but Review cannot use it as-is because it returns null until the Player's clock has loaded.
- Fix: put a pure `videoUrl(match, search)` → `{url, offset}` in `ui/urlstate.js`, used by `app.js` and `review.js`. Do not switch Review to `ctx.player.videoSource()`: that would change behaviour when Review opens before the proxy is known.
- Behaviour risk: none.
- Effort: S
- Confidence: high.

### W-11: Stylesheet injection copy-pasted three times; registry comments contradict the code
- Where: `views/registry.js:30-37`, `views/insights.js:16-23`, `views/review.js:23-30`; `views/registry.js:3,5` ("ctx = { match, player, config, state }", missing `analyses`; "the shell links it", then line 30 says it does not).
- Problem: the same 7-line `<link>` injection with a different data-attribute each time. A fourth view stylesheet would copy it again.
- Fix: `ensureStylesheet(relUrl, base = import.meta.url)` in `ui/dom.js` (idempotent by href). Fix the registry header.
- Behaviour risk: none (same load timing, still at module evaluation). Do not move the links into `index.html`: that changes first-paint work.
- Effort: S
- Confidence: high.

### W-12: View lifecycle boilerplate, and inconsistent re-render subscriptions
- Where: every view's `mount` / `unmount` (`root = h("div.pv-view.pv-…")`, `offs = []`, `offs.forEach(f => f())`). `review.js:426-430` and `replay.js:348` wrap `ctx.state?.on?.(…)` with `typeof off === "function"`. `app.js:160` re-implements `common.needsOf` (`common.js:348`), which is exported and never imported.
- Problem: about 12 copies of the same lifecycle. `insights`, `playercard` and `highlights` re-render on `players`/`results` through `rerenderOn`. `stats`, `heatmaps`, `serves`, `rallies`, `momentum` and `explorer` do not (explorer and replay listen to `players` by hand). In practice corrections and renames happen in the Viewer and Review tabs, so a remount covers it, but a reader cannot tell which behaviour is intended.
- Fix: a `defineView({id, title, needs, className, render(root, ctx), setup?(ctx, on)})` helper in `views/kit/lifecycle.js`. It creates and removes the root and gives `setup` an `on(source, evt, fn)` that records the unsubscribe. Use `needsOf` in `app.js`, or delete it. Keep each view's current subscription set exactly as it is (document it per view). Make "re-render on players/results" uniform only as a later, deliberate change.
- Behaviour risk: low (same DOM). Mount/unmount every tab twice in Playwright and check for console errors and duplicate handlers.
- Effort: M
- Confidence: high.

### W-13: State: several sources of truth, signals mixed with state, dead keys and events
- Where: `ui/store.js:23,42,47-48`; `app.js:167`; `viewer/player.js:41,179,185`; filter logic in `ui/store.js:13` (`DEFAULT_FILTERS`), `viewer/playlist.js:14-34` (`rallyPasses`, `filtersActive`, `rallyLength`) and `ui/filters.js`.
- Problem: sources of truth today:
  1. the store, which mixes persisted prefs (`padel.ui.v1`), transient UI (`filters`, `view`, `matchId`) and app *signals* (`"players"`, `"results"` via `state.emit`) in one namespace;
  2. `padel.lastMatch`, `padel.overrides.<id>` and `padel.review.v1.<id>` in localStorage, each with its own access code;
  3. the URL (`ui/urlstate.js` plus a manual `URL` edit in `app.js:168-170`);
  4. module-level view state in each factory;
  5. the Player's own fields (`custom`, `clips`, `ended`, `empty`).

  Dead: the store key `view` (set in `app.js:167`, never read), `store.snapshot()`, the `"*"` wildcard emit, `Player._lastT` (written, never read) and the Player event `playlistEnd` (no listener anywhere). Filter semantics are split over three files, one of them the pure playlist module.
- Fix: remove the dead key/method/event/field. Add `export const SIGNALS = { players: "players", results: "results" }` in `store.js` and use it at the 12 call sites, or give signals their own emitter on `ctx`. Move `DEFAULT_FILTERS`, `rallyPasses` and `filtersActive` into `ui/rallyfilter.js` (pure; playlist.js and store.js re-export). Use `buildUrl` in `showView` instead of the hand-edited `URL`.
- Behaviour risk: none for the removals (verified unused). For `buildUrl` in `showView`: check that `buildUrl` does not drop other params, or keep the hand edit.
- Effort: S
- Confidence: high (grep over web/tests/scripts).

### W-14: `renderPlayers` inserts DOM outside its own element
- Where: `web/js/ui/players.js:56-67` (`el.after(resetBtn)`).
- Problem: the roster component puts its "Reset local edits" button as a *sibling* of the element the Viewer gave it, so the Viewer's layout depends on a side effect. It also polls `readLocalOverrides` 1.5 s after every `results` signal (`:70`) to guess when a save has settled.
- Fix: the Viewer passes a container (or `renderPlayers` returns `{roster, reset}`). After W-1, the overrides store emits a "saved" event instead of the 1.5 s timer.
- Behaviour risk: none for the container change (same DOM order). The timer replacement changes timing slightly, so do it with W-1.
- Effort: S
- Confidence: high.

### W-15: `app.js` hosts the view-mount machinery and knows Highlights internals
- Where: `web/js/app.js:122-171` (`showView`: panes, tokens, spinner, needs, mount timing, URL), `:199-216` (`restoreMoment` imports `analyses/index.js run` and `analyses/highlights.js playlistLabel`, reads `.byId[...]`).
- Problem: the boot file is also the tab/pane host and a Highlights client. `restoreMoment` calls `run()` directly. That is correct only because `analyses.ready(["highlights"])` was awaited in the same `Promise.all`, a coupling nobody would notice when changing it.
- Fix: `ui/viewhost.js` `createViewHost({main, views, ctx, analyses, viewer, player})` → `{show(id), active()}`. Add `resolvePlaylist(match, id)` → `{rallyIds, label, id} | null` to `analyses/highlights.js` and have `restoreMoment` call it after `ready`.
- Behaviour risk: low. The mount ordering (rAF then setTimeout) must be kept verbatim; the time-to-content measurements in WEB.md "Performance" check it.
- Effort: M
- Confidence: high.

### W-16: Dead exports and dead guards (verified by grep over web/, tests/, scripts/, src/)
- Where:
  - `config.js`: `FAULT_REASON_LABELS`, `inCourt`, `serviceBox`
  - `model.js`: `PHASE_KINDS`, `isPractice`, `nearestEvent`, `segmentAt`, `toDisplay`
  - `viewer/balltrack.js`: `ballCoverage`
  - `views/common.js`: `needsOf` (see W-12)
  - `views/registry.js`: `viewsById`
  - `views/framegrab.js`: `cachedFrames`
  - `corrections.js`: `TEAM_RESULTS`
  - `viewer/overlay.js:14,334`: `import * as model` next to named imports from the same module, and the always-true `model.pxFromCourt3d ? … : null` guard
  - `css/insights.css`: `.pv-ins-allhead` (no reference, and not a dynamic name)
- Problem: noise. These suggest APIs that nothing uses.
- Fix: delete. For `config.js` / `model.js` helpers that mirror `pipeline/model.py`, check first whether the parity tests (`tests/model`) name them. Keep `registerLayer` (documented API in WEB.md).
- Behaviour risk: none.
- Effort: S
- Confidence: high (the scan matched whole words across all JS/MJS/CJS/HTML).

### W-17: CSS duplicates and a second set of tokens
- Where: `views.css:110` and `:368` both define `.pv-tile-sub` with different colour/margin (the later rule wins). `views.css:44` and `:194` both define `.pv-muted` (the first has `font-weight: 400`; both apply). `app.css:387-388` splits `.toast` into two rules. `app.css:364` `.tooltip` vs `views.css:176` `.pv-tip` (W-2). `views.css:5-22` redeclares every app token with literal fallbacks "so the views also render on their own", which never happens.
- Problem: the effective style of `.pv-tile-sub` is decided by source order, and anyone editing the first rule sees no effect. The fallback tokens are a second palette that can drift.
- Fix: merge each duplicate into one rule that keeps the *computed* result (for `.pv-tile-sub`: line 368's colour and margin, line 110's font-size; for `.pv-muted`: both declarations). Leave the fallbacks, or drop them in a separate, screenshot-checked step.
- Behaviour risk: low (cascade order). Computed-style diff of the affected elements on Stats and Insights, plus screenshots.
- Effort: S
- Confidence: high.

### W-18: Small shared UI helpers are missing, so views poke at each other's DOM
- Where: `chips()` (`common.js:177-203`) returns an element with no way to set its value, so `replay.js:344-347` re-syncs the speed chips by querying their buttons and `replay.js:336` rebuilds the preset chips. Enter/Space activation is hand-rolled in `highlights.js:41`, `explorer.js:293`, `insights.js:74` and `common.js:164`. Canvas DPR sizing is repeated in `overlay.js:302-316`, `explorer.js:97-110` and `replay.js:162`.
- Problem: replay depends on `chips()`'s internal markup (`button[data-id]`, `.on`, `aria-pressed`). The other two are small copy-paste.
- Fix: `chips()` attaches `el.setValue(v)` (re-runs its `render`). Add `activatable(el, fn)` (used by `playable`) and `sizeCanvas(canvas, cssW, cssH)` → `dpr` in `ui/dom.js`.
- Behaviour risk: none.
- Effort: S
- Confidence: high.

### W-19: `server.js`: two write handlers with duplicated preamble and atomic write; landmark list in three places
- Where: `src/server.js:243-278` (`writeOverrides`) and `:301-320` (`writeCalibrationPoints`); `:349` (`fs.accessSync` in an async handler); `:281-283` `LANDMARKS`, also in `web/js/calibrate.js:11-24` and `pipeline/calib_setup.py`; `:224-229` `mergeKeepNulls` mirrors `model.js mergePatch(…, {keepNulls: true})`.
- Problem: both handlers repeat refuse → id check → existence check → read body → lock → temp file → rename, and the temp naming differs (the calibration one has no random suffix). Routing is a flat if-chain, which is fine at this size. The landmark list must be kept in sync by hand across JS, CJS and Python.
- Fix: `async function guardedWrite(req, res, id, {requires, validate, file, serialise})` and `atomicWrite(dir, name, text)`. Use `fsp.access`. Put the landmark names (and court coordinates) in one JSON file, e.g. `pipeline/landmarks.json`, read by `calib_setup.py`, the server at start-up and `calibrate.js` (via fetch or a generated module). Keep `mergeKeepNulls` (CJS cannot import the ESM module synchronously) but add it to the server tests' parity cases.
- Behaviour risk: low. `tests/server/run.mjs` covers PUT/PATCH/412/415/403.
- Effort: S-M
- Confidence: high.

### W-20: `shotdata.js` is an analysis living in `views/`, with its own cache outside the job system
- Where: `web/js/views/shotdata.js` (per-shot records, filter, summary, breakdown; `onInvalidate` cache hook at `:6`). `review-data.js`, `replayscene.js rallyScene` and `camera3d.js` are pure too, but they are view-specific.
- Problem: shot records are match data (flight, phase, contact zone, depth, net clearance). The `placement` analysis's numbers are re-derived here (`breakdown`). It builds on the main thread (~0.2 s on the real match) and invalidates itself through a side channel, while every other derived dataset goes through `analyses/` + the worker.
- Fix: no move in the no-behaviour pass (tests import the path). Later, make it a `shots` analysis plugin computed in the worker, with `views/shotdata.js` keeping only the filter/UI-side helpers.
- Behaviour risk: none for now; low later (same output, different thread).
- Effort: M
- Confidence: medium (I did not compare `breakdown` against `placement` line by line).

### W-21: Defensive code that hides wiring errors
- Where: `common.js:340-345` (`listen` swallows exceptions from `ctx.player.on` and returns a no-op). Optional calls on a fixed facade throughout the views (`ctx.player?.seekRally?.(…)`, `ctx.state?.set?.(…)`, e.g. `replay.js:65,310,313`). `app.js:36-45` treats a failed registry import as "normal early on" and falls back to a single-tab app. Fallbacks for fields `hydrate` always sets: `common.js:99-101` (`PLAYER_COLOURS[id] ?? "#9aa0a6"`), `ui/players.js:30` / `analyses/lineups.js:136,148` (`` `Team ${t}` ``).
- Problem: a renamed facade method or a broken registry degrades silently into a dead button or a one-tab app instead of a console error.
- Fix: in the views keep `?.` only where the node tests pass a partial ctx (check `tests/views/run.mjs`'s stub), and make `listen` let exceptions through. In `app.js`, log every registry failure with `console.error`. Leave the hydrate fallbacks; they are harmless, just note them.
- Behaviour risk: low (only failure paths change).
- Effort: S
- Confidence: medium (I did not enumerate the test stubs).

### W-22: Stale copy and comments (flag only; changing them changes the UI)
- Where: `ui/scoreboard.js:54` tooltip "Correcting rally winners does not recompute it yet.", but `ui/results.js:22` runs `rescore` after every correction (WEB.md says so too). `views/registry.js:3,5` (see W-11). `common.js:89-90` has two doc comments for `fracText`.
- Fix: correct the tooltip text in a separate, UI-visible commit. Fix the comments in the tidy pass.
- Behaviour risk: the tooltip text is a visible change, so keep it out of the golden pass.
- Effort: S
- Confidence: high.

---

## Still open from earlier reviews

- web-model **L2** (DEFERRED): the condensed ribbon lays out unpadded `r.duration` for all rallies, including filtered-out ones (`timeline.js:48-58`), while playback uses padded, merged clips, so the playhead still jumps at the pre-roll. It is a behaviour change, out of scope here.
- web-model **L7** (DEFERRED): the two `h()` helpers and the two court drawings are W-2 and W-7 above; the court is now drawn six times.
- web-2 **L7** (DEFERRED, Out left/right rows with < 5 events) and **L5** (constant rule confidences): analyses side, not re-checked here.

## Proposed module layout (after the tidy, old paths kept as re-export barrels)

```
web/js/
  app.js                 boot only: pick match, open, build header, hand off
  config.js              + COLOURS (ball/in/out/unknown/net/wall), + courtSegments()
  model.js               load/build/normalise/hydrate/index/queries (pure)
  overrides-store.js     NEW: local layer, per-match save queue, PATCH/PUT, messages (from model/corrections/players)
  lineups.js             NEW: rallyLineup, lineups, rotates, sliceMatch, setOf, pairId (from analyses/lineups.js)
  corrections.js         pure result-field logic (persist re-exported from overrides-store)
  confidence.js          pure confidence (endReasonLabel moves to ui/rallytext.js)
  ui/
    dom.js               the only h/svg, isTyping, clamp, alpha, stackLabels, ensureStylesheet, sizeCanvas, activatable
    tooltip.js           the only floating tooltip (+ tip(el, lines) for views)
    keys.js              NEW: bindKeymap (Viewer, Replay, Review)
    rallytext.js         NEW: resultText/Colour, scoreLine, endedText, winnerStatus, pairLabel, setsLabel
    rallyfilter.js       NEW: DEFAULT_FILTERS, rallyPasses, filtersActive
    viewhost.js          NEW: tabs/panes/mount tokens/needs (from app.js)
    store.js, emitter.js, urlstate.js (+ videoUrl), share.js, csv.js, filters.js, players.js, results.js, scoreboard.js, tabs.js, help.js, names.js, toast.js
  viewer/
    viewer.js            assembly + draw(t) only
    rallycard.js         NEW: rally card, shot cursor, result editor, review link
    banner.js            NEW: playlist banner
    speed.js             NEW: SPEEDS, stepSpeed, toggleSlowMo
    player.js, clock.js, playlist.js, overlay.js, minimap.js, timeline.js, controls.js, keyboard.js, balltrack.js
  views/
    kit/                 NEW: format, labels, play, controls, court, lifecycle (defineView), uncertainty
    common.js            barrel over kit/ (removed once views import kit/ directly)
    <views as today>
```

## Not worth doing

- **Splitting `server.js` into several files or adding a router.** 382 lines, one if-chain of 6 routes, good tests. W-19's two helpers are enough.
- **Unifying the court *look*** (minimap bands vs view zone lines, posts, label text). It is a UI change; share only the geometry (W-7).
- **A generic table component.** The tables (Stats comparison with line-up column groups, Serves, Rallies with sorting, Pipeline) share little beyond `pv-table`. A helper would need as many options as there are tables.
- **Replacing the view factories with classes or a framework / state library.** The facade + store + emitter is adequate; `defineView` (W-12) removes the boilerplate without a new paradigm.
- **Moving `camera3d.js`, `replayscene.js`, `review-data.js` and `review-deck.js` out of `views/`.** They are view-specific and tests import their paths; moving them is churn.
- **Removing the `views.css` fallback tokens** in the golden pass. They are harmless, and dropping them risks a subtle colour change if a token is missing in a context.
- **Making the video inset / frame grabber go through `MediaClock`.** Each has its own `<video>` and a documented sync policy (`videoinset.js syncStep`). Wrapping them adds indirection without removing a bug.
