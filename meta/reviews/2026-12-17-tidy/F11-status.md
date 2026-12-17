# F11 status (web fix package): done

All of the brief's items 1 to 9 are done, plus the coordinator's extra item: tests/analyses now use tests/lib/harness.mjs. The tidy/sturdy-base merges are at ab6314b. Three gates passed on the final tree: `scripts/test.sh`, golden check (IDENTICAL, ball-bench text included) and ui-snapshots check (160 files match).

- B-9: `scripts/ballbench-lib.mjs` `markerAt(match, t)` and `scripts/ball-marker.mjs` call `balltrail.js` `ballMarker`. There is no canvas stub and no second ballTrail call, and the `overlay.js` re-export is gone. The `ball-marker.mjs` output was md5-identical at 120k times for tracks.json and ball.json, and `tools/ball/markers.py` runs.
- W-15: `app.js` `restoreMoment` uses `resolvePlaylist(match, id, run(match, "highlights"))`.
- Caches: shotdata and the Insights report use `matchCache` (`analyses/common/cache.js`). invalidate() clears them at the same moment as before, because both are only keyed by the whole match. `onInvalidate` had no other user and is removed.
- `analyses/util.js` is split into `common/cache.js`, `common/vocab.js` and `common/shots.js`.
- The name helpers are renamed: `playerNameOrUndefined` (analyses), `playerLabel` (views/kit) and `nameOrId` (insights).
- Moved helpers:
  - `ui/speed.js`.
  - `model.js` `rallyShotCount`.
  - `views/kit/export.js`.
- Polish: view isNum copies, cmp, aliases, ctx only for plugins with needs, comments, server tmpSeq.
- tests/analyses use `tests/lib/harness.mjs`, which gains `pass()`. The pass counts are unchanged.

Docs left for the docs package, because they now name old identifiers:
- docs/BALL_BENCH.md:11 ("canvas stub").
- docs/ANALYSES.md:151/160 (`playerName` from kit/labels.js is now `playerLabel`).
- docs/ANALYSES.md:338 (insights `name` is now `nameOrId`).
- docs/WEB.md:186 (`viewer/speed.js` is now `ui/speed.js`).
- Any mention of `onInvalidate`, `COACHABLE_TYPES` or util.js holding the cache registry, shot types or prevShot/nextShot.
