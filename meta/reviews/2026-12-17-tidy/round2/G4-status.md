# G4 (web app) status, round 2

Branch: the G4 worktree branch, on top of f1b0708. Scope: web/, src/server.js, their tests, docs/WEB.md
(docs/ANALYSES.md for the cache note). pipeline/ not touched.

## Items

| Item | State | Commit |
|---|---|---|
| W-5 one rally text formatter + W-22 stale scoreboard tooltip | done | 6635c68 |
| Silent excepts (corrections.js "server not reachable", review.js undo) | done | d4cb368 |
| W-1 rename through the one overrides writer | done | faf53cc |
| 404s on the synthetic match (/api/status, overrides.json) | done | 204ba3e |
| Line-ups cache never invalidated | done (found: `analyses/lineups.js`) | 1bb0cd1 |
| Extra (coordinator): Shot Explorer net tape parabola | done | 4f76770 |
| Extra (coordinator): a rename invalidates what holds names | done | 317c9fb |

- **W-5 / W-22.** New pure `web/js/ui/rallytext.js` (`resultColour`, `resultText`, `endReasonLabel`,
  `hitterName`, `endedText`, `sureText`, `resultSummary`, `scoreLine`), used by the rally card, ribbon
  tooltip, scoreboard, result toasts (`ui/results.js`), review queue status, Rallies table / chips,
  momentum tooltip and filter bar. Old homes removed (timeline.js `resultColour/resultText`,
  scoreboard.js `scoreLine` and the `shortPair` re-export, confidence.js `endReasonLabel`); index.html
  preloads rallytext.js. Edge cases now agree: missing end reason reads "?" (the card printed
  "undefined"), an unknown last-hitter id is left out (the card printed "?"); toasts and the review
  status use one summary ("Reds won (unforced error, Ann)", "let, point replayed", "result unknown
  (net)", "not a point"), so the Viewer's toasts now include the error type and last hitter. Scoreboard
  "?" tooltip: "Correcting a rally winner recomputes it." Tests: tests/viewer/run.mjs.
- **Silent excepts.** `persist` wraps only the fetches: a failed fetch is "server not reachable",
  anything else (bad JSON from the server, a bug in the merge) is `console.error`ed and returned as
  `save failed: <message>`, which the existing toast / review status line shows. Review undo: a
  rejected save sets the warn status line (same pattern as a failed answer). Tests: tests/viewer.
- **W-1.** `rename()` now calls `corrections.persist(matchId, {patch: {players: {P: {name}}}})`
  (`applyChange` accepts a generic `patch`). One queue per match, `_pending_remove` never sent, pending
  removals replayed. Found and fixed on the way (same resurrection symptom): `writeLocalOverrides`
  treated a layer holding only `_pending_remove` as empty and deleted it, so a failed revert with no
  other local edit was lost and came back on reload. `saveLocalOverride` (unused now) removed. Tests:
  lone pending revert kept; rename replays it (GET+PUT, no annotation on the server); rename queued
  behind an in-flight result save; server-down warning text. Both new checks fail on the old code.
- **404s.** Server: GET/HEAD `data/<id>/overrides.json` for a match with match.json but no overrides
  answers 204 (no body). That is "no override layer", not fake data. `fetchJson`, the worker's
  `getJson` and `persist` (PUT with If-Match "none") treat 204 as no file. `/api/matches` gains
  `pipeline` (match_config.json exists); the Pipeline tab shows "No pipeline for this match ..."
  instead of calling /api/status. Static hosting without the server is unchanged (still 404 → null).
  Tests: tests/server (204, HEAD, 404 without match.json, `pipeline` flag), tests/viewer (204 → PUT "none").
- **Line-ups cache.** `analyses/lineups.js` kept line-ups and slices in a private WeakMap that was never
  cleared. They read `score_before` (line-up sets; rescore re-tallies them) and the slices copy the
  players. Now a `common/cache.js matchCache`, so `index.invalidate` (on every result correction)
  forgets it with the slices. New slices keep the same line-up keys (jobs keys unchanged). Test in
  tests/analyses/run.mjs (fails on the old code). Renames: see the next item.
- **Rename invalidation (extra).** Names are in memoised results (highlights playlist labels, insights
  texts, the comparison) and in the slices' player copies. A rename only copied the names into the
  worker, so these stayed stale until a correction or a reload. `client.js namesChanged`, bound to state
  "players", now uses the correction path (`restart`: `index.invalidate`, a new generation, the worker
  sets the names, invalidates and recomputes every key). It clears everything because that is simple, and
  a rename is rare. It runs synchronously once index.js is loaded, so a view's `ready()` in the same
  signal waits for the new results. It runs only when the names really changed: a rename signals
  "players" twice (before and after the save). Test in tests/analyses/worker.mjs (synthetic and court7):
  results dropped at once, one recompute per rename, new name in the results, old name in none, worker
  equals the main thread. It fails on the old code.
- **Net tape (extra).** `views/shotdata.js netTape` now uses the parabola of pipeline/court.py
  `net_tape_height` (u = min(1, |x|/halfWidth); centre + (post − centre)·u²). The constants come from
  web/js/config.js `COURT` (the documented parity copy of model.py COURT). The court constants do not
  reach the web through match.json, so no second copy was added. Test in tests/views/run.mjs.

## Gates (after all commits, clean tree)
Re-run after the rename-invalidation commit (317c9fb), from a clean tree:
1. scripts/test.sh: all 48 suites passed.
2. test_astra_cache --check: snapshot identical, zero calls.
3. golden check: IDENTICAL (393/393) at 4f76770, so every commit except the last is covered. After
   317c9fb the full check twice stopped with "real data/ or work/ files changed during the run". Other
   work was writing the shared work/court7_2026-12-16 (ball/rallies, then shots/pose); this branch
   writes nothing there. 317c9fb changes only the "players" message path of worker-core.js and
   client.js, which golden never sends. I confirmed this by A/B: `scripts/golden-analyses.mjs` on
   synthetic and court7 (frozen golden inputs, with and without overrides), with worker-core.js at
   317c9fb and at 4f76770, gave 0 of 144 files different. Re-run gate 3 once nothing else writes work/.
4. UI snapshots: 16 differences, all intended (list below). Identical before and after 317c9fb.

### Intended UI differences
- `synthetic/{1280x800,1920x1080}/log.json`: `console` is now `[]` and `http_errors` is empty. The
  "Failed to load resource 404" error and the two 404s (`/api/status?match=synthetic`,
  `/data/synthetic/overrides.json`) are gone. Cause: the 404s item.
- `synthetic/1280x800/view-pipeline.{txt,png}`, `synthetic/1280x800/narrow-more-active-pipeline.{txt,png}`,
  `synthetic/1920x1080/view-pipeline.{txt,png}`: the Pipeline tab text changes from "Pipeline state
  unavailable (404 No such match (no match_config.json)) ..." to "No pipeline for this match:
  data/synthetic/ has no match_config.json (synthetic or hand-made data)." (5730 px). Cause: the 404s item.
- No difference from W-5 / W-22 / W-1 / silent excepts in the snapshots. The snapshots have no unknown
  hitter or missing end reason on screen, never make a save, and the score "?" tooltip text is a title
  attribute that is not captured.
- `court7_2026-12-16/{1280x800,1920x1080}/view-explorer.{txt,png}`: one clearance in the shot table changes
  from 0.76 m to 0.77 m (407 px). `synthetic/{1280x800,1920x1080}/view-explorer.{txt,png}`: "+1.27 m" becomes
  "+1.28 m" (171 / 636 px). Cause: the net-tape item. Between the centre and the posts the parabola is lower
  than the old linear sag (by up to 1 cm at |x| = 2.5 m), so the clearance over the tape grows by up to 1 cm.

## Pipeline stages to rerun
None. All changes are in the web app and the dev server. The UI baseline needs re-recording for the
differences above (orchestrator).
