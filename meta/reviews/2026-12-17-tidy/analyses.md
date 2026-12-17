# Tidy-up audit: analyses, insights, score/model parity, analysis tests

Scope: `web/js/analyses/**`, `web/js/insights/**`, `web/js/score.js` vs `pipeline/score.py`,
`web/js/model.js` vs `pipeline/model.py`, `tests/analyses/*`, `tests/model/*`. Audit only, no code changed.
Dead-export check: every `export` grepped (word match) across `web/`, `tests/`, `scripts/`, `src/`.

## Summary

1. The plugin layer is mostly sound: plugins are pure (no DOM, globals or mutation), the points-only filter is in one place (`util.js rallies/shots/playWindows`), and the Python/JS pairs (overrides + normalise, score tally) are well covered by parity tests.
2. The biggest structural problem is that `comparison` was added on top of the plugin system, not inside it. `index.run()` has an `id === "comparison"` branch, and comparison's private `DEPENDS` list leaks into `index.js`, `jobs.js` and the docs. The generic `needs` mechanism should handle sliced dependencies too.
3. The layers depend the wrong way and import each other in circles. Analyses import their statistics from `insights/` (`wilson`, `fisher`). `serves.js` and `returns.js` import each other (with an import in the middle of a file). `lineups.js` is both a utility module and the `partnerships` plugin.
4. Code is duplicated in several places: padel "wins the game" logic (4 copies outside `score.js`), tunables spread over 5 places although the docs say one, `settings(opts)` deep-merging whole dependency results, the candidate boilerplate repeated in about 27 insight rules with unnamed magic confidence and gain constants, and player-name lookups written 7 times.
5. Housekeeping: 13 exports are fully dead, `util.js` and `insights/util.js` are grab-bags, the test scaffolding is copied 7 times, and a few real-match test checks are close to the pinned real-match facts that AGENTS.md forbids.

---

### N-1: `comparison` is special-cased in `run()`; its DEPENDS leaks into index/jobs
- Where: `web/js/analyses/index.js:52-56` (`if (id === "comparison")`), `index.js:16` (imports `DEPENDS`, unused there except in that branch), `comparison.js:100,133-144`, `jobs.js:10,30-31`, docs/ANALYSES.md "Add an analysis" ("also add the plugin to DEPENDS").
- Problem: The registry already has a generic dependency mechanism (`needs` → `opts.deps`). Comparison also needs its dependencies on every line-up slice, so it got its own side channel instead: `opts.results` plus `opts.resultsFor` built by a hard-coded branch in `run()`, and `compute()` holds three fallback paths (`resultsFor` closure, lines 136-140). `jobs.planKeys` reaches into comparison's `DEPENDS` to schedule slice keys. A second plugin that needs per-slice dependencies would need a second special case. `colPlayers` (line 153) has a fallback that never runs, because `teamColumns` always sets `players`.
- Fix: Extend the generic mechanism. `run()` passes `opts.deps` for `a.needs` (as now) plus `opts.depsOn(sliceMatch)` = `Object.fromEntries(a.needs.map(d => [d, run(slice, d, opts)]))` for every plugin. Comparison declares `needs: DEPENDS.map(a => a.id)` and uses `opts.deps` / `opts.depsOn(c.slice)`. Delete the branch in `run()` and the `results`/`resultsFor` fallbacks. Keep the direct-compute fallback for callers that bypass `run()` (tests call `a.compute(match)`) as one helper. `jobs.planKeys` iterates `byId.comparison.needs` (or a generic "plugins whose deps are sliced" flag) instead of importing `DEPENDS`. Drop `c.players ??` dead fallback.
- Behaviour risk: low. The same memoised `run()` calls produce the same results. Check that the dependencies' memo keys stay the same: `run(slice, d, opts)` with the same `opts`. The worker deep-equality test (`tests/analyses/worker.mjs`) covers this.
- Effort: M
- Confidence: high (all call sites read).

### N-2: Analyses import their statistics from the insights layer (inverted layering)
- Where: `analyses/uncertainty.js:15` (`import { wilson } from "../insights/util.js"`), `analyses/comparison.js:14` (`import { fisher } from "../insights/stats.js"`). `insights/engine.js:29` imports `analyses/index.js`.
- Problem: Insights is meant to consume analyses. Here analyses depend on insights for basic statistics, and `insights/util.js` (which also pulls in `confidence.js`, formatting and names) is loaded only to get `wilson`. There is no cycle today, but one import away there will be. Statistical primitives are spread out: `wilson`/`pooled`/`kn`/`rate` in `insights/util.js`, `fisher`/`binomialTest`/`permutationTest`/BH in `insights/stats.js`, `wilson90`/`Z90` in `analyses/uncertainty.js`, a hand-rolled pooled reduce in `comparison.js:115`, and `mean`/`median` in `analyses/util.js:17-23`, re-implemented in `insights/rules/reaction.js:88-89` (`mean`, `med`), `rules/stamina.js:60` (`avg`), `stats.js:98` and `summary.js` (4 inline `reduce/length` means).
- Fix: Create one neutral module (e.g. `web/js/stats.js` or `analyses/common/stats.js`) with `wilson`, `fisher`, `binomialTest`, `rng`/`seedOf`, `signFlipTest`, `permutationTest`, `benjaminiHochberg`, `pooled`, `kn`, `rate`, `mean`, `median`. `insights/stats.js` and the stats part of `insights/util.js` re-export from it, or callers import it directly. Replace the local `mean`/`med`/`avg` copies with the shared ones. They are numerically identical on these finite arrays: same left-to-right sum, same sort.
- Behaviour risk: none (pure moves). Check `mean` on arrays that may contain non-numbers: `util.mean` filters them, the rule copies do not. The rule inputs are already finite, but assert this or keep the old semantics where in doubt.
- Effort: S
- Confidence: high.

### N-3: Circular import between the `serves` and `returns` plugins
- Where: `analyses/serves.js:14` imports `receivedPoints` from `returns.js`; `analyses/returns.js:21` imports `servingBox` from `serves.js`. The import statement sits in the middle of `returns.js`, after a function.
- Problem: Two plugins depend on each other. It only works because both imports are functions used at call time. Plugins should depend on shared helpers, not on each other. The mid-file import is a sign it was bolted on.
- Fix: Move `servingBox` and `receivedPoints` to `analyses/common/serve.js` (next to `common/teams.js`'s `servingTeam` / `receivingTeam`, which `receivedPoints` already uses). Both plugins import from there. Keep re-exports from `serves.js` / `returns.js` only if views import them (`grep` shows `servingBox` is used only by returns.js; `receivedPoints` only by serves.js and returns.js).
- Behaviour risk: none.
- Effort: S
- Confidence: high.

### N-4: `lineups.js` mixes the line-up utility module with the `partnerships` plugin
- Where: `analyses/lineups.js:152-209` (plugin), `index.js:17` (`import partnerships from "./lineups.js"`), `index.js:26` (a second import from the same file).
- Problem: The file both supplies line-ups, slices, `pairName`, `teamColumns` and `setsLabel`, which 14 analyses, 5 views and 3 rules import, and is the `partnerships` analysis as its default export. Everyone who wants line-ups imports a plugin. The id/file mismatch (`partnerships` lives in `lineups.js`) breaks the "one file per analysis" rule from PLAN.md and ANALYSES.md.
- Fix: Move the default export to `analyses/partnerships.js` and import it in `index.js`. `lineups.js` keeps only utilities.
- Behaviour risk: none.
- Effort: S
- Confidence: high.

### N-5: Tunables live in five places, not in `settings.js DEFAULTS` as the docs say
- Where: `analyses/settings.js:11-41` (DEFAULTS); `movement.js:15` (`INTENSITY`, merged at :137), `netgain.js:17` (`DEF`, :41), `reaction.js:30` (`REACTION`, :117), `coordination.js:40` (inline literal). Also `formations.js:79` / `netgain.js:63` pass literal clip windows, while the shared `s.clip` exists.
- Problem: docs/ANALYSES.md says "Tunables are in `web/js/analyses/settings.js` (`DEFAULTS`)" and documents `ANALYSIS.movement` / `.coordination` / `.reaction` / `.netGain` overrides. Those defaults are not in DEFAULTS. Each plugin merges them by hand (`{ ...DEF, ...(s.x ?? {}) }`), so a reader cannot see every knob in one place. The default clip window `{pre: 1.5, post: 1.0}` is also written twice: `settings.clip` and the `util.shotClip` default argument.
- Fix: Move the four objects into `DEFAULTS` (`movement`, `netGain`, `reaction`, `coordination`). Plugins read `s.movement` and so on directly. Keep `export const REACTION = DEFAULTS.reaction` for `tests/analyses/reaction.mjs:11`, and the same for `INTENSITY` (used for `cleanRuns`/`windowSpeeds` parameter defaults).
- Behaviour risk: none. `deepMerge` over a flat object equals the spread. Arrays such as `excludeTypes` are replaced in both cases.
- Effort: S
- Confidence: high.

### N-6: `settings(opts)` deep-merges the dependency results into the settings object
- Where: `analyses/index.js:52` puts `deps` into `opts`; `partners.js:21` and `coordination.js:39` then call `settings(opts)`, and `settings.js:53` deep-merges every key of `opts`. Also: comparison's fallback path passes `opts.results` to `a.compute(m, opts)`, where `settings()` merges all 10 results.
- Problem: `deepMerge` walks the whole `formations` / `placement` result trees, copying each nested object for every call. As a side effect, every settings object for those plugins carries a `deps` key. Tunables and inputs share one bag.
- Fix: Pass dependencies separately (`compute(match, opts, deps)`), or have `settings()` merge only keys that exist in `DEFAULTS` plus `zones`. The first option is cleaner and fits N-1.
- Behaviour risk: none (no settings key is named `deps` or `results`).
- Effort: S
- Confidence: high.

### N-7: Padel game and set rules re-implemented outside `score.js` (4 copies)
- Where: `insights/summary.js:12-29` (`PV`, `winsGame`, `setDone`, `validSet`); `analyses/pressure.js:13,37-44` (`PV`, `gp()` game-point test); `analyses/highlights.js:73-74` (`done`: a won game, golden or tie-break); `score.js:49-75` (`point`, `setOver`, `gamesAfter`); also `score.py` (the reference).
- Problem: `score.js` is the tested, Python-parity padel engine. The other three files each encode "would this point win the game" and "is this set over" in their own way (string-to-value maps, tie-break special cases, golden point). They agree today (checked: `winsGame` and `pressure.gp` are equivalent, `setDone` equals `setOver`). A rules fix in `score.js`, such as the long tie-break shift, would not reach them.
- Fix: Export small predicates from `score.js` (`winsGameOn(points, team, golden)`, `setOver(games)`, `validSetScore(games)`), built on `parseScore` / `point` or as plain helpers next to them. Use them in `summary.js`, `pressure.js` and `highlights.js`. Unit-test them in `tests/model/score.mjs`. They are not in `score.py`, so no parity is needed. Note them as JS-only.
- Behaviour risk: low. Write a table test (all point labels × winner × golden, tie-break scores) that compares old and new predicates before swapping.
- Effort: M
- Confidence: high (all four read).

### N-8: Analyses re-derive fields that `model.js hydrate` already sets
- Where: `util.js:234-240` (`isServeFault(match, shot)` wraps `model.isServeFault` and ignores `match`; `isServeLet`), `rallies.js:8-13` (`rallyLength`: shot filter fallback), `highlights.js:21` (`len = r.rally_length ?? r.n_shots ?? 0`), `rallies.js:12` (`isServeFault(null, x)`).
- Problem: `hydrate()` (`model.js:432-445`) always sets `s.fault`, `s.let`, `r.n_shots` and `r.rally_length`. The helpers re-derive them with their own fallbacks. Two "rally length" definitions exist (highlights falls back to `n_shots`, `rallyLength` to a shot filter), but on a hydrated model both return `r.rally_length`, so the fallbacks never run. `isServeFault(match, shot)` with an unused first argument invites `null` calls.
- Fix: Drop the `util.isServeFault` wrapper (re-export `model.isServeFault`, or use `s.fault`). Make `isServeLet` `s.let`-backed. Highlights uses `rallyLength`. Keep one definition with one documented fallback for unhydrated input, which only tests may pass.
- Behaviour risk: low. The analyses only ever see hydrated models (`buildModel` / `finishModel`). Confirm that no test feeds raw rallies to `compute()` (they all go through `buildModel`).
- Effort: S
- Confidence: high.

### N-9: Insight rules copy the same candidate boilerplate about 27 times
- Where: `insights/rules/*.js`: `n: Math.min(a.n, b.n), evidence: { a, b }, magnitude: Math.min(1, Math.abs(pa - pb) * k), polarity: pa > pb ? …` (grep `n: Math.min(` = 27 hits); `big()` / `a.n >= cfg.minN && b.n >= cfg.minN` (about 12 sites); hand-rolled `{k, n}` pooling `reduce((acc, …) => ({ k: acc.k + …, n: acc.n + … }))` in `rules/errors.js:27,52,77` although `pooled()` exists; `dataNote: c < 0.5 ? WINNER_NOTE : undefined` 7 times.
- Problem: Every rule re-states the comparison candidate's mechanics. A change to the contract (for example how `n` or `magnitude` is computed) has to be made in about 27 places, and small differences creep in: some take `Math.min(1, …)`, `rules/errors.js:160` and `partnerships.js:175` do not, and the engine clamps anyway.
- Fix: Add `contrast(a, b, { gain = 1, higherIsGood = true })` to `insights/util.js`, returning `{ pa, pb, good, n, evidence, magnitude }`, plus `bothBig(x, minN)` and `winnerNote(c)`. Rules spread `...contrast(a, b, { gain: 2.5 })` and add headline, detail and clips. Use `pooled()` in `errors.js`.
- Behaviour risk: none if each `gain` and the clamp-or-not are kept exactly. The engine clamps magnitude to 0..1 (`engine.js:120`), so `Math.min(1, …)` is redundant there and differences in it do not change the output.
- Effort: M
- Confidence: high.

### N-10: Magic confidence and gain constants in the rules
- Where: `rules/errors.js:109` (`0.85 * clipsConfidence + 0.1`), `:133,160` and `stamina.js:105` (`0.75 * … + 0.2`), fixed `confidence: 0.6 / 0.7 / 0.8` (`serve.js:48,68`, `returns.js:21`, `reaction.js:110,130`, `stamina.js:74`), gains `1.5 / 2 / 2.5 / 3` throughout, `WINNER_NOTE` cut-off 0.5 (7 sites) against `engine.lowConfidence` 0.6, `TYPE_NOTE` cut-off 0.7 (`shots.js:191`), `return-depth-payoff` cap `Math.min(c, 0.6)`.
- Problem: The tunables in `insights/settings.js` cover `minN` only. Data-quality weights that change the ranking are anonymous literals, and two different "low confidence" cut-offs exist (0.5 for the note, 0.6 for the ⚠).
- Fix: Name them in one place: a `CONFIDENCE` table in `insights/util.js` (`fixed: { trackBased: 0.6, typeBased: 0.7 }`, `clipBlend: { errors: [0.75, 0.2], zone: [0.85, 0.1] }`, `winnerNote: 0.5`, `typeNote: 0.7`), or per rule in `settings.js rules`. Document why 0.5 and 0.6 differ, or merge them later (that would change behaviour, so not in this refactor).
- Behaviour risk: none (renaming only).
- Effort: S–M
- Confidence: high.

### N-11: Rules that compute from the raw match, and a `needs` that is never read
- Where: `rules/partnerships.js:183-221` (`rally-length`: `needs: ["rallies"]` but `evaluate(_res, …)` re-walks `rallies(match)`, `rallyLineup` and `rallyLength`); `rules/stamina.js:13-27,36,90-95` (re-derives set per rally, partners per set, and rally-shot counts per set and player from the match).
- Problem: The rule contract is "rules turn analysis results into findings". These rules do analysis work themselves on the main data. `rally-length` declares a dependency only so that it gets scheduled: `jobs.planKeys` puts `rallies` in the Insights priority group for nothing. `stamina-errors` recounts shots with `shots(match).filter(...)` inside a per-player, per-set closure: O(players × sets × shots).
- Fix: Add the per-pair short/long tallies to the `rallies` (or `partnerships`) analysis result, and the per-set rally-shot counts and partners to `error-map` / `outcomes` (`bySet`, as `movement.bySet` already does). The rules read them. Alternatively, keep them but make `needs` honest (drop `"rallies"`) and accept that rules may read the match.
- Behaviour risk: low–medium (new result fields must produce exactly the same counts. The golden diff covers insights).
- Effort: M
- Confidence: high.

### N-12: Five per-match caches, each with its own manual invalidation
- Where: `index.js:34` (results), `util.js:160` (`sampleCache` + `invalidateSamples`), `common/formation.js:55` (`pairRows` + `invalidatePairRows`), `lineups.js:16` (lineups/slices, never invalidated), `lineups.js:34` (`luMemo` per rally), `movement.js:102` (`winCache` per window), `engine.js:199` (reports, via `onInvalidate`).
- Problem: `index.invalidate()` has to know about the internals of `util.js` and `common/formation.js` (it imports `invalidateSamples` and `invalidatePairRows`). Every new cache needs another hand-wired call, and the slices have to be listed by hand (`index.js:90`). The lineups cache is correct only because corrections never change `rally.teams` or the set of rallies (`luMemo` checks object identity), which is not written down where it matters.
- Fix: Add one `matchCache(name)` helper (WeakMap per match, registered in a module-level list) and one `invalidateMatch(match)` that clears all registered caches for the match and its slices. `index.invalidate` calls it and fires listeners. Document why the lineups cache is exempt, or register it too: rebuilding it gives equal values.
- Behaviour risk: low (if lineups/slices get invalidated too, slices become new objects. That is fine, because results are re-memoised, but the client's `m?.parent === this.match` warning logic still holds).
- Effort: M
- Confidence: medium (reasoned about invalidation, not executed).

### N-13: Player and pair name lookup written 7 times with slightly different fallbacks
- Where: `insights/util.js:42` (`name`, falls back to `"?"`), `insights/util.js:43` (`pairName`), `analyses/lineups.js:111-114` (`pairName`, falls back to id), `analyses/highlights.js:27` (`playlistLabel`), `insights/engine.js:64` (`names`, index only), `analyses/util.js:43` (`teamOf` player lookup), plus `views/common.js:97` `playerOf` and `ui/csv.js:28` outside the area.
- Problem: Two `pairName` functions with different fallbacks, and the rules use both (`rules/coordination.js:3` imports the lineups one; `formations`, `net` and `partnerships` use the insights one). There are 7 copies of `match?.index?.players?.get?.(id) ?? (match?.players ?? []).find(...)`.
- Fix: Add `playerById(match, id)` in `analyses/util.js` (next to `rallyById`). Build `name` / `pairName` on it in one module, with the fallback as a parameter if the `"?"` must stay. Also use `rallyById` in `insights/util.js:60` (`clipsConfidence` has its own rally lookup).
- Behaviour risk: low (keep each fallback exactly: `"?"` against id).
- Effort: S
- Confidence: high.

### N-14: `matchSummary` is an analysis outside the registry, computed on the page
- Where: `insights/summary.js:62-94` (`matchSummary`, `finalScore`), called from `views/insights.js:171`.
- Problem: It walks every rally (score confidence, type confidences, longest rally, final score) on the main thread on every Insights render, bypassing the worker that ANALYSES.md says runs "the analyses and the Insights report". Its result keeps a match record (`longest.rally`), which the plugin contract forbids. The score-confidence mean is computed twice (`finalScore:52-53` and `matchSummary:67,88`).
- Fix: Register it as an analysis (`id: "summary"`, `needs: ["partnerships"]`), drop `longest.rally` (the view should use `longest.clip` / `rally_id`), and add it to the Insights view's `needs`. Compute the score-confidence mean once.
- Behaviour risk: low–medium (the view must stop reading `S.longest.rally`. Check `views/insights.js:98`).
- Effort: M
- Confidence: medium (view usage of `longest` not read in full).

### N-15: Dead exports (verified: no use anywhere, not even in their own file)
- Where: `analyses/client.js:42` `clientOf`; `analyses/uncertainty.js:43` `BASIS_LABELS`; `analyses/util.js:243` `addCounts`; `analyses/common/teams.js:33` `rallyPairId`; `insights/engine.js:36` `LOW_CONFIDENCE`; `insights/util.js:38` `fracOf`, `:39` `plural`; `insights/rules/index.js:16` `rulesById`; `model.js:323` `PHASE_KINDS`, `:326` `isPractice`, `:572` `nearestEvent`, `:600` `segmentAt`, `:631` `toDisplay`.
- Also exported but used only inside their own file (the `export` keyword can go): `chains.js CHAIN_TYPES, chainOf`, `errors.js ERROR_KINDS`, `jobs.js REPORT`, `pressure.js SITUATIONS`, `prewarm.js prewarmTasks`, `returns.js SIDES, RETURN_DEPTHS`, `serves.js BOXES, DIRECTIONS`, `uncertainty.js Z90`, `util.js allShots, manualLastHitter, playWindows`, `worker-core.js MODEL_PARTS`, `teams.js startingTeams`, `descriptive.js DESCRIPTIVE`, `stats.js rng`, `summary.js validSet, finalScore`, `score.js phantomPoints, tallyAct, needsRescore`, `model.js numKey, segmentKey`. Some of these are deliberate API (`SITUATIONS`, `BOXES` describe result keys). Remove only the first list.
- Fix: Delete the first list. `BASIS_LABELS` duplicates text the view builds itself, so check `views/common.js uncLines` before deleting.
- Behaviour risk: none.
- Effort: S
- Confidence: high (grep `-w` over web/ tests/ scripts/ src/).

### N-16: `analyses/util.js` is a grab-bag; `moments.js` is a two-function leftover
- Where: `analyses/util.js` (259 lines: number helpers, stat cells, team helpers, point filters, point-ender logic, clip builders, track sampling with a cache, geometry, outcome constants); `analyses/moments.js` (`nextShot`, `typeConfidence`); `util.js:132` repeats `nextShot`'s lookup inside `shotClip`; `util.js:225` `prevShot` sits apart from `nextShot`.
- Problem: Every plugin imports 8–15 names from one file that covers five concerns. The track-sample cache (the heaviest code) is mixed in with one-line predicates. `moments.js` exists only because `nextShot` was added later, and its header has to explain where everything else lives.
- Fix: Split along the existing seams, with `util.js` re-exporting so imports keep working during the move: `common/stat.js` (stat cells, `countStat`, `pctStat`, `mergeCount`), `common/points.js` (`rallies`, `shots`, `decided`, `endingShot`, `pointEnder`, `prevShot`, `nextShot`, outcome constants), `common/samples.js` (`playWindows`, `playerPlaySamples`, `hasTracks`), `common/clips.js` (`rallyClip`, `shotClip`, `runClips`). Fold `moments.js` into `points.js`, with `shotClip` using `nextShot`.
- Behaviour risk: none.
- Effort: M
- Confidence: high.

### N-17: Same constant lists copied between modules
- Where: shot types: `highlights.js:20 NAMED_TYPES` equals `insights/util.js:52 COACHABLE_TYPES`; `chains.js:8 CHAIN_TYPES` equals `hits.js:7 TYPE_ORDER` (and `pipeline/model.py SHOT_TYPES`). Error outcomes: `model.js:24 ERROR_OUTCOMES`, `util.js:231-232 OUT_OUTCOMES/ERROR_END_REASONS`, `returns.js:27 ERR_OUTCOMES` (same as model's). Point validator `ok(pt)` written 4 times (`placement.js:22`, `reaction.js:109`, `returns.js:28`, `serves.js:45`).
- Fix: Export `SHOT_TYPES` / `NAMED_SHOT_TYPES` and `ERROR_OUTCOMES` once (`model.js` already has the latter; export it), and add `isPt` to `util.js`.
- Behaviour risk: none (identical arrays; check order where it matters, e.g. `hits` type order is display order).
- Effort: S
- Confidence: high.

### N-18: Two ways to resolve a player's team in a rally
- Where: `model.js:389 rallyTeamOf(rally, pid, fallback)` (any `rally.teams` entry listing pid) used by `hits.js:39` (and by hydrate for `s.team`); `lineups.js:24 rallyLineup(match, r)` (uses `rally.teams` only when both A and B are non-empty arrays) used by every other analysis.
- Problem: They differ on a partial `rally.teams` (only one team given). `hits.teamShare` then uses a different team notion from the rest. Today `rally.teams` is always complete, so the outputs agree.
- Fix: Make `hits.js` use `rallyLineup` (via `common/teams.js`), or document that `rallyTeamOf` is the hydrate-level primitive and `rallyLineup` the analysis-level one.
- Behaviour risk: medium if changed (partial teams would behave differently). Treat it as a documentation fix in this refactor.
- Effort: S
- Confidence: medium.

### N-19: Worker protocol carries a flag that is always the same value, and a stale signature
- Where: `worker-core.js:143` (`if (msg.recompute)`); `client.js:218` always sends `recompute: true`, and no test sends a rally message without it. `client.js:18` documents `rallyChanged(match, r, change)` but the function takes `(match, r)` (`client.js:49`). `prewarm.js` is a 36-line module whose only export used elsewhere is `prewarm` (`prewarmTasks` is internal).
- Problem: A protocol option nobody varies, and documentation that does not match the code. Otherwise the client/worker/jobs/prewarm layering is justified: one pure key planner (`jobs.js`), the transport (`client.js`), the worker logic split out for node tests (`worker-core.js`), and the fallback scheduler (`prewarm.js`). It is not over-built.
- Fix: Drop `recompute` (always recompute), fix the comment, and un-export `prewarmTasks`. `prewarm.js` could fold into `client.js`'s `startPrewarm`, but it is fine as is.
- Behaviour risk: none.
- Effort: S
- Confidence: high.

### N-20: Test scaffolding copied across 7 files; degraded fixtures copied 3 times
- Where: `root` / `check` / `failures` / `isNum` / `near` / `load` in `tests/analyses/{run,insights,points,reaction,worker}.mjs` and `tests/model/{run,score}.mjs`. `load()` is identical in `insights.mjs:28-33` and `points.mjs:19-24`, and varies in `reaction.mjs:22-28`. The degrade recipe (null courts every 3rd event, `P9` hitters, nulled winners, …) is in `run.mjs:156-171`, `insights.mjs:304-319` (plus `score_before: {points: ["??"]}`) and `reaction.mjs:100-101`.
- Fix: Add `tests/lib/harness.mjs` (`root`, `check`, `near`, `isNum`, `done()`, which prints the summary and sets the exit code) and `tests/lib/fixtures.mjs` (`loadMatch(id)` → `{raw, tracks}` or null, `degrade(raw, {extras})`, `empty(raw)`). Keep each file's extra degradations as options so every fixture stays byte-identical.
- Behaviour risk: none (tests only. Check that pass counts stay the same).
- Effort: S–M
- Confidence: high.

### N-21: Real-match test checks that depend on current data facts
- Where: `tests/analyses/insights.mjs:342` (requires a `pressure-points` note, which holds only while real scores are low-confidence. Once fuse improves score confidence, the test fails). `insights.mjs:351` (`returns.v > 20 && depth.num > 20` per player). `reaction.mjs:118-119` (`delay.n > 50`, `firstStep.v > 0.5`). `insights.mjs:345` (`topSpeed` 3–7 m/s, a plausibility range, acceptable). `tests/model/score.mjs:17` loads the real match unconditionally, so the suite crashes when it is absent (the other suites skip).
- Problem: AGENTS.md: "Tests must not pin values from real-match outputs … Test invariants on real data." The 342 check pins a data-quality fact, and the count thresholds are soft pins.
- Fix: Turn 342 into an invariant ("if any rally has score confidence < `CONFIDENCE.score`, a pressure-points note exists, else none"). Keep plausibility ranges but derive the count floors from the data (e.g. `returns.v === number of returns in points`). Guard `score.mjs` real cases with `existsSync`, as `insights.mjs:332` does.
- Behaviour risk: none.
- Effort: S
- Confidence: high.

### N-22: Python/JS duplication: necessary and well guarded, with small gaps
- Where: `model.js applyOverrides/normalise/upgrade/isServeFault/rallyTeamOf` against `model.py`; `score.js` (370 lines) against `score.py` (440); `tests/model/run.mjs` + `parity.py` (15 cases over overrides and normalise), `tests/model/score.mjs:237-281` + `score_parity.py` (10 named + 6 seeded random-flip cases).
- Assessment: Both sides need this code. The pipeline writes and validates, and the browser re-applies overrides and re-tallies after a correction. The parity coverage is good, and no drift was found in the function inventory (one-to-one names: `point`/`point`, `gamesAfter`/`games_after`, …, `isScored`/`is_scored`). Gaps: (a) `upgrade()` v1→v2 is in both but no fixture is v1, so it has no parity or unit test; (b) `isPoint` (`model.js:338`) is JS-only, which is correct because Python never filters points, but its comment could say so; (c) `PHASE_KINDS` is defined in `pipeline/config.py:37` and `pipeline/model.py:82` (and dead in JS).
- Fix: Add a v1 case to `parity.py` / `run.mjs` (a v1 header on the synthetic match is enough). Have `model.py` import `PHASE_KINDS` from one place. Delete the JS `PHASE_KINDS` (N-15).
- Behaviour risk: none.
- Effort: S
- Confidence: high.

### N-23: PLAN.md and ANALYSES.md disagree on the plugin contract
- Where: `meta/PLAN.md:33` ("each exports `{id, title, compute(match) -> result, render(el, result)}`") against `docs/ANALYSES.md` (plugins are `compute` only; views render) and the code (no plugin has `render`; `comparison` / `partners` / `coordination` take `opts.deps` / `opts.results`).
- Fix: Update PLAN.md to `{ id, title, description, needs?, compute(match, opts?) }`, with views registered separately.
- Behaviour risk: none.
- Effort: S
- Confidence: high.

---

## Not worth doing

- **Centralising the points-only filter further.** `util.js rallies/shots/playWindows` already own it. `shots()` and `playWindows()` each build the non-point id set, but merging them saves only a few lines and would add a cache that needs invalidation.
- **Merging `analyses/settings.js` and `insights/settings.js deepMerge`.** Two copies of an 8-line function. Fold them into one module only if N-5/N-6 touch the file anyway.
- **The `{v, n}` against bare-number shape.** Results consistently use stat cells `{v, num?, den?, clips?}`. Bare numbers appear only for metadata (`gapMin`, `window`, `available`), which is fine.
- **Splitting `Client` in `client.js`.** At 240 lines with worker/main/disposed modes it is dense, but each method is small. A split would add indirection without making it simpler.
- **Display labels inside plugins** (`SITUATIONS`, `SIDES`, `partners.LABELS`, `highlights.playlistLabel`). They describe result keys and travel with the data. Moving them to views would split one concept in two. (`playlistLabel` could go to `views/highlights.js`, but it is harmless.)
- **`goldenForSet(format, "2")` with a string in `highlights.js:113`.** It works because `goldenForSet` does `String(setNo)`. Changing it is cosmetic.
- **Porting `isPoint` or the analyses to Python.** No consumer needs them.
