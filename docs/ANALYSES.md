# Analyses and views

Stats are computed in the browser from the loaded match model (`web/js/model.js`,
spec `docs/SCHEMA.md`). There are two layers:

* **Analysis plugins** (`web/js/analyses/*.js`) are pure functions with no DOM:
  `compute(match, opts?) -> result`. Node can run them (see `tests/analyses/run.mjs`).
* **Views** (`web/js/views/*.js`) are the tabs that draw results and play clips
  through the shell's player. They are registered in `web/js/views/registry.js`.

Run the tests with `node tests/analyses/run.mjs` (also `node tests/model/run.mjs` for the loader and
`node tests/geometry/run.mjs` for the projection). `scripts/test.sh` runs every suite in the repo.

## Conventions

* **Stat cell**: any number a view might show is `{ v, num?, den?, clips? }`.
  `v === null` means "n/a". A percentage is `v` in 0..1 with `num/den`.
  `clips` are `[{ t0, t1, rally_id, label }]` windows that a view passes to
  `ctx.player.playlist(clips, { label })`, so clicking a number plays its evidence.
* **Points only.** A stat counts points: `model.js isPoint(r)` is false for a rally a person marked
  not a point (`not_a_point`), a let without a winner, `ext.flags` `adjudicated_not_a_point` and
  `ext.score.map_not_a_point`; a manual winner wins over the pipeline. `util.js rallies(match)`,
  `shots(match)` and `playWindows` return points only (use them); `allRallies` / `allShots` are for
  the Viewer and the Rallies table, which list non-points marked "not a point". `decided(r)`,
  `endingShot(r)` (the last hitter's last rally shot; null for a serve, so a lone serve fault is a
  serve fault, not a rally error) and `hasShots(match)` are in `util.js` too.
* **No shot data is n/a, not 0**: `countStat(clips, known)` gives `v: null` when `known` is false
  (pass `hasShots(match)`, or whether the player hit any shot).
* **Per player and per team**: results are keyed `players: { P1.. }` and
  `teams: { A, B }`. Team values are re-aggregated from counts; they are not averages of percentages
  (distance and speed: the partners' mean, per player). Build `teams` with `common/teams.js
  perTeam(match, fn)`: on an unsliced match with rotating partners there are no fixed teams and it
  returns `{}` (run on a slice instead). Per rally, `rallyPair(match, r, t)` / `servingTeam(r)` /
  `receivingTeam(r)` are always right.
* **Shared helpers** in `analyses/common/`: `formation.js` (formations, fast `positionAt`,
  `pairRows`: the partners' joined samples per play window, cached per match and shared by
  `formations`, `partners`, `coordination`), `clips.js runClips` (runs of samples as clips),
  `teams.js`, `serve.js` (`servingBox`, `receivedPoints`), `stats.js` (Wilson intervals, the
  significance tests and Benjamini–Hochberg; insights import it too), `cache.js` (`matchCache`,
  `forgetMatch`), `vocab.js` (`SHOT_TYPES`, `NAMED_SHOT_TYPES`, `OUT_OUTCOMES`,
  `ERROR_END_REASONS`), `shots.js` (`prevShot`, `nextShot`, `typeConfidence`), `num.js` (`isNum`). A plugin can declare
  `needs: [ids]`: `run()` then calls `compute(match, opts, ctx)` with their memoised results as
  `ctx.deps`, and `ctx.depsOf(slice)` gives them on a line-up slice (the comparison uses both).
  Called directly (tests), a plugin gets no `ctx` and computes what it needs itself.
  A per-match cache goes through `common/cache.js matchCache()`: `index.invalidate(match)` clears every
  such cache for the match and its slices (`forgetMatch`), the line-ups and slices of `lineups.js` too
  (their sets come from the re-tallied `score_before`; new slices get the same line-up keys).
* **Rotating partners** (`rally.teams`, SCHEMA.md §5; the real match has P1+P4 vs P2+P3 in set 3).
  `analyses/lineups.js` finds the line-ups (`lineups(match)`) and cuts the match into one slice
  per line-up (`sliceMatch`: its rallies, shots, events and play segments, players re-teamed to
  that line-up, records shared, cached). Running any analysis on a slice gives correct team values
  for those partners. `teamColumns(match)` is what tables show: `A`, `B` for a single line-up,
  else one column per partnership and line-up (`"P1+P4@2"`, label = the pair, sub = "Set 3"),
  each computed on its slice. Never sum `teams.A` across line-ups: it is a different pair.
  `hits.teamShare` uses the partner of the moment (per rally) as the denominator.
* **Missing data never throws.** Without tracks, a null bounce, an unknown hitter or no
  rallies, the value becomes `null`, and the view shows "n/a" or an empty state.
* **Tunables** are in `web/js/analyses/settings.js` (`DEFAULTS`, the `movement`, `netGain`,
  `reaction` and `coordination` knobs included). To override them, export
  `ANALYSIS = { serve: { tMax: 1.5 } }` from `web/js/config.js`, or pass `opts` to `compute`.
  The depth zones (`ZONES`) and court geometry (`COURT`) always come from `config.js`.
* **Tracks** only count inside `play` segments. If there are no segments, the rally spans are used instead.
  Steps faster than `tracks.maxSpeed` and gaps longer than `tracks.maxGap` are not counted as running.
* Rally summaries (`server`, `last_hitter`, ...) are derived from the shots at load time (SCHEMA.md §5), so
  a corrected hitter moves serve and error stats with it. Analyses read `r.server` / `r.last_hitter`.
* `playerPlaySamples` is cached per match object (zones, movement, partners and heatmap share it); a
  line-up slice filters its parent's samples instead of recomputing them.
* **Speed.** The analyses and the Insights report run in a Web Worker, never on the page's thread
  (see "Where the analyses run" below); the app shows a "Computing …" placeholder until a tab's
  results are there.
* `run(match, id)` in `analyses/index.js` memoises results per match object and returns
  `{ error }` instead of throwing. Views use `run`.
* **Pure and portable.** Analyses, `insights/` and everything they import must run in node (the
  tests) and in a module worker: no DOM, `window`, `localStorage` or `fetch`. A result must be
  plain data that survives `structuredClone` (no functions, no class instances; references shared
  between two results arrive as copies), and must not keep match records (rallies, shots, events)
  in it: those would be copied to the page with all their links.

## Where the analyses run

`analyses/client.js openMatch(id)` (called by `app.js`) starts a module worker
(`analyses/worker.js`; logic and message protocol in `analyses/worker-core.js`):

1. The page fetches `match.json`, `tracks.json` and `overrides.json` at once (`model.js
   matchUrls`) and transfers the raw bytes to the worker, which is still loading its modules
   (`worker.js` imports the whole load path one level deep, so those modules arrive in one round
   trip; the analysis modules load while the match is parsed). The worker parses them
   (`model.js fetchMatch` with its `fetchJson` reading those bytes, plus the page's localStorage
   override layer) and runs `prepareModel`. It posts the result to the page one part per
   message (rallies, shots, events, segments, tracks, the rest) before linking its own records, so
   each part is a short task for the page to read; the page runs `finishModel` on the parts. The
   model is the same as `loadMatch` gives (checked by the test below).
2. The worker computes every **key** of `analyses/jobs.js planKeys(match)` in order: the analyses
   the Insights rules need, the report (`"insights"`), the Stats analyses per line-up slice
   (`"serves@<line-up key>"`) and on the match, the comparison, then every other analysis. One key
   per task, so the worker answers requests between keys.
3. A view declares the keys it reads (`needs: [...]` on the view, or a function of the match;
   views/registry.js). The shell calls `analyses.ready(needs)` before `mount`: the client asks
   the worker for those keys only (computed first if not done yet), each arrives as its own
   message, and is stored as the memoised result of `run(match, id)` / `report(match)`
   (`index.js seed`, `engine.js seedReport`). The view then calls `run` as usual and gets it at
   once. Results a view does not need stay in the worker. A `run` call for something the view did
   not declare is computed on the page (correct, but slow) and logs a console warning naming it.
4. A correction (`ui/results.js`: result editor, A/B keys, Review queue verdicts) is applied on the
   page, then `rallyChanged` drops the memoised results, bumps the generation, and sends the
   rally's corrected fields (`corrections.js snapshotResult(r, REVIEW_FIELDS)`); the worker applies
   them in place, re-tallies the score (`score.js rescore`, as the page did) and recomputes every
   key from its loaded match (no re-fetch, no rebuild); answers of an older generation are dropped.
   Every correction recomputes, a `verified` verdict included (it feeds `confidence.js`, so
   tentative clips and confidences change). Views that stay open re-render once their keys are
   back (`views/kit/lifecycle.js rerenderOn`). A rename (state `"players"`, `client.js namesChanged`) goes the
   same way: names are in some results (playlist labels, insight texts) and in the line-up slices' player
   copies, so the caches are dropped and every key recomputed with the new names (once per actual change).

Fallback: without module workers, or when the worker fails to start or dies, the client loads the
match on the page (`loadMatch`) and computes there: `ready(keys)` one key per task, plus
`analyses/prewarm.js` (the same `planKeys`) in idle time while the video is paused. `?worker=0`
forces this (a QA aid). Both paths call the same functions on the same model.
`tests/analyses/worker.mjs` drives `worker-core.js` directly (each message structured-cloned, as
`postMessage` does) and checks the model, every key, the results after a correction and after a
few `verified` verdicts against the main-thread computation (deep equality).

A new analysis needs nothing extra here: `planKeys` lists every registered analysis. A new key of
another kind (an analysis with `opts`, a slice) goes into `planKeys` and `jobs.js` resolves it.

## Add an analysis

```js
// web/js/analyses/lobs.js
import { perPlayer, shots, shotClip, pctStat } from "./util.js";
export default {
  id: "lobs", title: "Lobs", description: "Share of each player's rally shots that are lobs.",
  compute(match) {
    const play = shots(match).filter((s) => s.type !== "serve");
    return { players: perPlayer(match, (pid) => {
      const mine = play.filter((s) => s.player === pid), lobs = mine.filter((s) => s.type === "lob");
      return { lobShare: pctStat(lobs.length, mine.length, lobs.map((s) => shotClip(match, s))) };
    }) };
  },
};
```

Then add it to `analyses` in `web/js/analyses/index.js`. To show it in the Stats table, add a
row to `ROWS` in `comparison.js`:
`["lobShare", "Hitting", "Lobs", "pct", null, (r, w, t) => t ? null : r.lobs.players[w]?.lobShare]`
(also add the plugin to `DEPENDS` in that file).

## Add a view

```js
// web/js/views/lobs.js
import { run } from "../analyses/index.js";
import { hAttr } from "./kit/dom.js";
import { playable } from "./kit/play.js";
import { playerLabel } from "./kit/labels.js";
import { fmtStat } from "./kit/format.js";
export default function lobsView() {
  let root;
  return { id: "lobs", title: "Lobs",
    needs: ["lobs"],
    mount(el, ctx) {
      const r = run(ctx.match, "lobs");
      root = hAttr("div.pv-view", Object.entries(r.players ?? {}).map(([p, x]) =>
        playable(hAttr("div", `${playerLabel(ctx.match, p)}: ${fmtStat(x.lobShare, "pct")}`), ctx, x.lobShare.clips, "Lobs")));
      el.append(root);
    },
    unmount() { root?.remove(); } };
}
```

Give the view `needs: ["lobs"]` (the analysis keys it reads, see "Where the analyses run"): the
shell waits for them before `mount`. A view that re-renders on `"results"` (a correction) or
`"players"` subscribes with `kit/lifecycle.js rerenderOn(ctx, needs, isMounted, render)`, which waits for
the recomputed results first.

Then add `lobsView()` to `views` in `web/js/views/registry.js`. `views/kit/` has the shared parts:
`dom.js` (`hAttr`/`s`, DOM/SVG), `court.js` (`court()`: top-down court in metres, near end at the bottom),
`controls.js` (`chips()` filters, sections, tiles), `export.js` (`exportBar`, CSV export), `tooltip.js` (`tip()`), `play.js` (`playable()`/`play()`), `outcomes.js`
(outcome markers), `format.js`, `labels.js`, `lifecycle.js` and `uncertainty.js`. Styles go in
`web/css/views.css` (class prefix `pv-`, variables from the shell's `app.css` with fallbacks).
`registry.js` loads that stylesheet itself.

## Catalogue: analyses

| id | What it computes |
|---|---|
| `hits` | Hits per player (serves included) and team, a breakdown by shot type, and each player's share of the team's hits. |
| `outcomes` | Rally shots only (no serves): % in, out left/right/back (from the hitter's view), net, winners, point-ending errors, and **forced / unforced errors**: a person's verdict (`rally.error_type` from the Review queue) where given (`errorsChecked` counts those), else an estimate: unforced when the incoming ball was not a smash/víbora/bandeja and arrived ≥ `unforced.minTime` s after the previous hit. A hand-set `rally.last_hitter` wins over the last shot's hitter here, in `error-map` (which also carries `errorType`) and in `chains` (`util.js pointEnder`). Also forced errors, errors that can't be classified, double faults, and the winner/error ratio. |
| `explorer` | Shot explorer: every shot's ball flight on one court, filterable by hitter, phase, contact zone, type and outcome; coloured by hitter, height or outcome (outcome = landing markers coloured and shaped by outcome, the old Shots tab; `?view=shots` opens it). Breakdown: outcome counts, depth and lane of rally shots that landed in, a per-hitter depth table. Hover for details, click to play, "Play all". See WEB.md. |
| `replay` | Rally replay: an animated 3D replay of the rally at the video's playhead (WEB.md). |
| `serves` | Per server and team: serves, service lets, 1st/2nd serve in %, faults (a let is not a fault), double faults, serve winners, points won on serve (overall, on 1st, on 2nd: by the `attempt` of the deciding serve), and return points won (team). Attempts come from the shot's `attempt` (SCHEMA.md §6): a let keeps the attempt it replays, so a let on the second serve is still a second serve. Every serve has a fault reason (if a fault), a contact and a bounce, both raw and normalised (server at the near end), a box: the box it had to land in, from the server's half (deuce = receiver's right / ad), with `wrongBox` when it landed in the other one, a direction (T / body / wide by the bounce's distance from the centre line) and a depth. Per server and box: % in, direction %, deep %, a 1σ ellipse and the RMS spread. |
| `returns` | Return of serve per player and team, overall and per serve side (`sides.deuce` / `sides.ad`, the box the serve had to land in: `common/serve.js servingBox`): returns, % in, errors (out / net, or the return ended the point as the returner's error), points won and lost when returning, **depth** in metres from the net (the return's bounce when the ball tracker has one, else where the serving pair hit the next shot, `depthFromBounce` counts the former), depth classes by `ZONES` (net = the next shot was played inside 4.5 m of the net: mostly where the incoming server stood, not proof of a volley; mid; back = deep) and points won by depth class (`wonByDepth`). `returns[]` lists every return. |
| `rallies` | One row per rally (duration, length in shots without faulted or let serves (`rally.rally_length`; a double fault is 0), server, winner, end reason, score), histograms by shots and by seconds with win % per bucket for each team, the longest rallies, and a summary. |
| `momentum` | One segment per line-up (`segments`; the differential restarts when partners change, so "team A" always means one pair): running point differential (A − B) after each decided point, points won, the biggest lead per team, the longest run and the number of lead changes. |
| `zones` | Seconds and share of tracked play time in each depth zone (net / no-man's land / back, from `ZONES`), per player and team. Boundaries: net < 4.5 m, no-man's land 4.5–7 m, back ≥ 7 m (behind the service line); see "Court-zone time" below. |
| `movement` | Distance run during play (total, per rally, per minute), average distance from the net, average lateral position in the player's own view, the average position mirrored to the near end, **top speed** (median of the 5 fastest per-rally peaks of the 0.4 s speed from raw positions; clips = those 5 moments; see "Top speed" below), **sprints** (≥ 3 m/s for ≥ 0.6 s, as clips) and the same per set (`bySet`). Tunables: `ANALYSIS.movement` (`lag`, `topN`, `minRallies`, `jumpDelta`, `sprintSpeed`, `sprintMin`). |
| `partners` | Per team: partner spacing (mean, median, lateral, depth gap), plus the time and share spent in each formation: both at net, both back, split, other. Formation clips are the runs of ≥ 1 s. |
| `heatmap` | Seconds per `heatmap.cell` m cell for each player: as filmed, split by the end the team occupied, and mirrored to one end. Samples outside the floor count in the nearest edge cell, so totals match `zones`. |
| `contact` | Where rally shots were hit from (the zone of the contact point), per player and team. |
| `placement` | The landing point of every shot: the first bounce, or for a direct out the first wall/fence contact. Each point has outcome, type, raw and hitter-normalised coordinates, zone and lane. Per player: depth and lane distribution of rally shots that landed in. |
| `comparison` | About 35 headline metrics side by side for P1–P4 and the team columns (`teamCols`, from `teamColumns`: both teams, or each partnership per line-up when partners rotate), grouped, each with a format and a "better" direction. `rows[].teams` is keyed by column id. The best player (and team column) is marked; ties of more than half the players are not marked. A cell that is `null` (not a stat) means the metric does not apply to that column. |
| `partnerships` | Per pairing (merged over line-ups): rallies played, won, lost, unknown, lets, points won %, points won on serve and on return, opponents, sets, and how many decided results are unsure (`confidence.js isTentative`). |
| `formations` | Pair formation per tracked play sample with the partners of the moment (`rally.teams`), from the config `ZONES`: both at net, split, both back, other (someone in no-man's land). Time share per pair (`pairs`) and per line-up (`lineups`), runs ≥ 1 s as clips, and points won by the formation held one shot before the point-ending shot (`beforeEnd`, `shotBeforeEnd(r)`: the formation that led to the end, not the end itself; serves excluded; `allClips` = every such point). Shares leave out the first `formation.settle` = 1.5 s after the serve (`settled`), and `anyNet` is the share with at least one partner in the net zone. The partner rows come from `common/formation.js pairRows` (shared with `partners` and `coordination`). Per player over all their partners. |
| `net-gaining` | Every lob (shot type `lob`, or any rally shot whose ball track rises above `netGain.lobHeight` = 4 m): did the lobbing pair get both players into the net zone within `netGain.window` = 2.5 s (`netWon`, excluding lobs hit while already both at the net), how long it took, did the lobber follow the lob in (`followed`), and points won after it. Per lobber and per pair. |
| `chains` | Shot-outcome chains per player and shot type: points won by the hitter's pair, shots that ended the point (winner / error), and the opponents' reply (error, winner against, kept in play). `rally` = all non-serve shots. Faulted and let serves are skipped. |
| `pressure` | Points won on game points (serving), break points faced and on return, deuce (golden point: the deciding point counts as both), and tie-break set points, against the other points, per player and pair. Rallies whose `score_before` confidence is below `CONFIDENCE.score` are skipped and counted (`skipped`, `used`). |
| `error-map` | Every point-ending error (net, out, unknown kind) with the contact position (raw and mirrored to the near end), zone, lane, kind and shot type; per player by zone (with the error rate: errors / rally shots from that zone), kind, type and lane. |
| `coordination` | Partner coordination per pairing of the moment (`rally.teams`): lateral spacing (mean, median), **moving together**: correlation of the partners' sideways (`corrX`) and up/back (`corrY`) movement over 1 s steps, and `depthSync` = how often a move up or back by the pair (once per step, the partner who moved more: ≥ 1 m in 1 s) is matched by the other moving the same way (≥ 0.5 m; clips = moments they moved apart; `moves` = a conservative count of independent moves for statistics), **middle gap**: share of play with the partners ≥ `gapMin` = 6 m apart laterally (`gapShare`, runs ≥ 1 s as clips, `gapRallies` = rallies with such a run), points won with the gap open or closed when the point-ending shot was hit (`gapOpenWon`, `gapClosedWon`), and the opponents' winners that landed in the middle lane of the pair's half (`middleWinnersAgainst`, only where the landing point is known). Tunables: `ANALYSIS.coordination` (`gapMin`, `lag`, `minRun`, `moveMin`, `followMin`). |
| `reaction` | Reaction and anticipation from the 5 Hz tracks and the ball-refined hit times (points only). After each opponent hit, per receiving player: **time to get moving** (`delay`: until the speed of the median-of-3 filtered positions, per 0.2 s step placed at the step's middle and interpolated, reaches `REACTION.speed` = 1.2 m/s; about ±0.1 s, and it includes the time to accelerate, so it is not a neural reaction time; clips = the 12 slowest), `anticipated` (already at that speed at the hit), `stayed` (never reached it before the next hit or 1.5 s), **first step** (`firstStep`: did the first 0.4 s of movement go towards the shot's first bounce in the receivers' half, else the next contact; steps < 0.2 m or targets < 1 m away are not judged; clips = wrong-way steps). After each own shot the opponents returned: **recovered** (in a good position when they hit back: not in no-man's land and within 1.5 m of the centre of their side, x = ±2.5 m, the side away from the partner; clips = caught out of position) and `recoveryTime` (median time to a good spot, shots hit from a poor spot only). Windows under 0.6 s are skipped. Per player and per team (slice). Tunables `ANALYSIS.reaction`. |
| `highlights` | Automatic reels (`playlists`, `byId`): `longest` (10 longest by duration), `most-hits` (10 with the most shots), `best` (10 best points: score = length / longest rally × winner confidence (manual = 1) × variety, variety = mean of distinct hitters / 4 and distinct named shot types / 4, floored at 0.25), `winners-<P>` (every rally the player ended with a winner) and `comebacks` (games won after trailing by ≥ 2 points, from the low point to the game-winning point; games are runs of the same `score_before` set and games, points come from the rally winners, which must add up to a won game (else skipped); the low point is never the game-winning point; golden point per set from `format.golden_point_by_set` (`score.js goldenForSet`); a normal game with a deficit above 3, or more than 7 points with golden point, mixes games and is skipped). Each reel: `items` (rally, note, score), `rallyIds`, `clips`, `duration`. `playlistLabel(match, pl)` is the banner label. |

### Court-zone time: why the net zone ends at 4.5 m

The net zone used to end at 3 m, and court7_2026-12-16 showed 2–7 % of play time at the net. The
positions were checked first (court lines and foot points on 12 source frames, distributions per
player and per end; docs/PLAYERS.md "Hidden feet"): visible feet sit on the painted lines within
~0.2 m, and the time window is not the cause (counting from the serve instead of the play-segment
start changes the shares by < 1 point). The cause was the 3 m cut: these players volley with their feet 2.5–4.5 m
from the net (the net mode of the |y| histogram is 3–4 m, the valley 4.5–5.5 m, and the server's
partner stands at a median 4.0 m at the serve), so a 3 m cut counted most net play as no-man's land.
4.5 m splits the two populations; 7 m is the service line (6.95 m). With these zones (play
segments): P1 net 8 % / mid 11 % / back 81 %, P2 17 / 31 / 52, P3 19 / 27 / 53, P4 19 / 29 / 52.
That is low for padel, but it is what the footage shows: P1 plays almost entirely from the back and
the others spend about a third of play around the service line.

### Top speed: raw 0.4 s displacements, not a percentile of smoothed speed

The first version reported the 95th percentile of the speed after a 3-sample moving average:
1.5–2.3 m/s on court7_2026-12-16, low for padel. Checked on the real tracks (5 Hz):

* **Smoothing was not the main cause.** Raw 0.2 s, raw 0.4 s and smoothed speeds differ by only
  5–10 % at any percentile (p95 P2: 2.50 / 2.41 / 2.33 m/s). The tracks are not over-smoothed: the
  median |2nd difference| is 0.05–0.06 m, close to the measured raw jitter (0.069 m when still).
* **The statistic was.** Players stand or walk most of the time, so the p95 of all play is a
  "brisk movement" speed. The fastest moments are real: the top events are smooth 1–1.4 m per 0.2 s
  ramps (runs to the net for a drop shot), not jumps.
* **Noise floor.** Jitter of σ ≈ 0.04 m per axis adds ~0.3 m/s to a 0.2 s step but ~0.15 m/s to a
  0.4 s window, so the 0.4 s window (lag 2) is used. A median-of-3 filter per axis removes one-sample
  spikes without flattening a ramp (a moving average does); a step faster than both neighbours by
  more than 3 m/s (`jumpDelta`: an identity switch or a box jump that persists) splits the run, as
  do gaps and steps above `tracks.maxSpeed`.
* **Method.** Peak 0.4 s speed per rally; top speed = the median of the 5 highest peaks, so up to
  two glitches cannot set it (needs ≥ 10 rallies with speeds). Result: P1 4.7, P2 5.7, P3 3.9,
  P4 4.2 m/s (old: 1.9 / 2.3 / 1.5 / 1.9).
* **Sprints** are now ≥ 3 m/s for ≥ 0.6 s on the 0.4 s speed (was ≥ 2.5 m/s on the smoothed
  speed): 27 / 92 / 14 / 26 per player.
* **Distance** still sums raw 0.2 s steps; jitter inflates it by about 5–10 % (summing the
  median-filtered 0.4 s displacements gives 1774 m vs 1937 m for P1).

### Partner coordination on court7_2026-12-16

The partners' sideways movement is uncorrelated (`corrX` −0.17 to −0.01) and the up/back
correlation is weak (0.03–0.13): each player mostly covers their own side. `depthSync` separates
the pairings: P1+P2 20 %, P3+P4 20 %, P2+P3 17 %, P1+P4 12 %. The middle gap (≥ 6 m) is open 5–14 %
of play. Winners against with a known landing point are few (29 over the four pairings once the
ball tracker's bounces are fused; only 5 of them through the middle lane), so "winners through the
middle" fires only for a pairing with ≥ 10 located winners (P1+P2: 1/11).

### Uncertainty of a rate (`analyses/uncertainty.js`)

Every rate row of the comparison (`fmt: "pct"` with a `BASIS` entry in `comparison.js`) carries
`row.unc = { players: {P1: u}, teams: {colId: u} }`, `u = { n, counted, ci, small, low, basis }`:

* `n` = the denominator; `counted` when num / den are whole counts. Only then `ci` = the **90% Wilson
  interval** (`wilson90`, z = 1.645) and `small` = n < 10 (`SMALL_N`; the views grey it). Time shares
  (zones, formations) have seconds, not independent events: no interval, the tooltip says so.
* `low` = the share of the data behind the rate that is low-confidence, by `basis`: `shots` / `serves`
  (the player's points-only shots: confidence < 0.6 or `prov.phantom_score` ≥ 0.5), `points` (points
  they played with an unsure winner, `isTentative`), `bounces` (landed shots whose bounce event has
  confidence < 0.6), `tracks` (play time without a tracked position). It is per player (or pair) and
  basis, not per cell: it says how trustworthy that kind of data is for that person.
* Stats draws a 0–100 % range bar under each rate (interval band, value tick; dotted when ≥ 25 % is
  low-confidence), greys N < 10, and the hover lists N, the interval and the low share
  (`views/kit/uncertainty.js withUncertainty`, `uncLines`, `uncBar`). The Player card does the same on its key stats.

## Catalogue: views

| id | View |
|---|---|
| `insights` | The match report (first tab after the Viewer): score by set with the pairs of each set ("?" note when the score is low confidence, "incomplete (rallies deleted?)" for a set without a valid result), points won per pair, points (and how many rallies were not points), duration, rallies, the longest rally (▶), a data-confidence note, the key takeaways, a card per player (top 3 strengths, top 3 things to work on, "With your partner" for pair findings), match observations (patterns for everyone, descriptive figures), a method line (comparisons tested, kept, false discovery rate) and every finding ranked, filterable by player, type and category. Each finding has a ▶ that plays its clips. Findings come from the insights engine (below). |
| `stats` | Download CSV (player stats, rallies, shots). Partnerships (or Teams) table: points won per pairing with a won/lost bar, on serve, on return, unsure count. Comparison table (▲ best / ▼ worst only on a rate with a direction, when the player's sample is ≥ 15 and a Fisher test against the other three pooled gives p < 0.05, `comparison.js MARK`; team marks only within one line-up; counts and time shares are never marked; filterable by group, rows with no data hidden; team columns per partnership under a line-up header when partners rotate; "–" = not applicable, "n/a" = not in the data), a shot-mix table (player × shot type), and small multiples (one bar chart per metric). Every underlined number plays its clips. |
| `serves` | Filters: server, box, 1st / 2nd serves, faults. **▶ Play all** plays the filtered serves in time order. **Serve gallery**: a card per filtered serve (48 at a time) with a frame grabbed from the proxy at the contact, cropped around the server (`views/framegrab.js`: one hidden video + canvas, a queue, newest first, cached in memory; lazily as cards scroll into view; the gallery redraws when the proxy finishes loading), or a mini court without video; click plays it. All serves on one court, rotated so the server is at the near end (contact → bounce, × for faults), filterable by server and box, with 1σ ellipses and T/body/wide guides. Also a bounce-density map per server, a consistency table (in, T/body/wide, deep, spread) and a serve summary. Click a serve to play it. |
| `heatmaps` | Position heatmap per player on a shared scale. Layouts: mirrored to one end (with the average position), split by end, or as filmed. Players can be toggled. Each map shows the zone-time split. |
| `rallies` | Download CSV (rallies, shots). Summary tiles (points; non-points counted separately), length histograms (shots and seconds) with who won each length bucket (one strip per line-up, with its pairs), and a sortable, filterable table of every rally (non-points dimmed and marked "not a point"; winner as the pair's names when partners rotate, "?" for unsure winners and low-confidence scores, ✓ for results checked by hand; filter "Result: Unsure / Checked by you"). Click a row to play it. The rally currently playing is highlighted. |
| `momentum` | Step chart of the point differential over match time or point number, with team-coloured point markers (hollow = unsure result), set dividers (with the new partners when they rotate), a crosshair tooltip, click-to-play, and a playhead that follows the video. The differential restarts at each line-up change (one segment per line-up, tiles per segment named by pair). Tiles show points, biggest leads, the longest run and lead changes. |
| `highlights` | A card per reel (longest rallies, most hits, best points, comebacks; then winners per player): count and duration, "▶ Play reel" (the whole reel as a condensed playlist: rallies padded by the pre/post-roll, gaps skipped, in match order), "Copy link" (`?playlist=<id>`), and the list of rallies with their note (click to play one). The rally on screen is highlighted. |
| `playercard` | One player (chips): avatar (initials on the player colour), pairings with points won, 16 key stats against the average of the four players (a bar of the difference, green / red where a direction is better, clickable values), strengths and things to work on from the insights engine (▶ plays the clips; when nothing personal passed the tests, a labelled "Descriptive" list of their rates furthest from the match average, n ≥ 15, `insights/descriptive.js`), and three thumbnails: position heatmap (mirrored, with the average spot), serve map (contacts from the near end, bounce lines where known, hollow = fault) and **error map** (contact point of each point-ending error by kind, mirrored to the near end; click to play). "Print" prints only the card (print CSS in `views.css`). |

## Insights engine

`web/js/insights/engine.js` turns analysis results into plain-English findings. A rule (in
`web/js/insights/rules/*.js`, listed in `rules/index.js`) is
`{ id, category, needs: [analysis ids], evaluate(results, match, cfg) -> Candidate[] }`, where `cfg` is
the rule's entry in `web/js/insights/settings.js` (`minN` and the rule's own constants; override any of
them with `export const INSIGHTS = { engine: {...}, rules: { id: {...} } }` in `config.js`).
A candidate is `{ headline, detail, magnitude (0..1), confidence (0..1), clips, players,
polarity: "strength" | "weakness" | "info", n, evidence, key?, dataNote? }`, or `{ note }` for a
data note (shown, never ranked). `players` with one id is personal, with two a pair ("With your
partner"), empty the match.

Every comparative candidate is a **comparison with a test**, never a fixed threshold:
`evidence: {a: {k, n}, b: {k, n}}` (two-sided Fisher exact test: the player against the other three
pooled, a pair against the other pairs or the opponents), `{a, p0}` (exact binomial test, for a rate
with a real reference such as "a third of the lanes"), or `{p, test}` (a p-value the rule computed:
`analyses/common/stats.js signFlipTest` for paired per-rally differences, `permutationTest` for per-rally
values of two groups; rates over time are per second of play, not per point). `{descriptive: true}`
marks a labelled observation that is not tested (shown under "Match observations" only).

`generate(match, { run })` (memoised as `report(match)`, cleared on `invalidate`; computed in the
analysis worker as the key `"insights"`) runs every rule and:

* drops a candidate below `max(cfg.minN, engine.floorN)` on any side (`small`);
* computes every comparative candidate's p-value (`tested`), and keeps those that pass
  **Benjamini–Hochberg at `engine.q` = 0.1 over all tested candidates of the match** (`rejected` =
  the rest; rules never pre-filter on significance, so the counts are real and the page states them);
* turns one rule's same-direction personal findings that cover every player into one match
  observation (`mergedFrom`): a pattern of the match, not four personal weaknesses;
* scores `magnitude × confidence × n / (n + 10)`, dedupes by `key`, and returns `{ findings (ranked),
  top, observations, players: {P1: {strengths, weaknesses, partner}}, notes, errors, tested,
  rejected, small, q }`.

Put data quality in `confidence` (e.g. `clipsConfidence(match, clips)` = mean winner confidence of
the rallies) and say why in `dataNote`; the view marks findings below `engine.lowConfidence` = 0.6
with ⚠. `insights/util.js` has the rule helpers: `vsOthers`, `versus(a, b)` (`n` and the Fisher
`evidence`), `bothBig(a, b, minN)`, `winnerNote(c)` / `typeNote(c)` (the data notes, below
`WINNER_NOTE_BELOW` = 0.5 and `TYPE_NOTE_BELOW` = 0.7: separate from the 0.6 warning) and
`CLIP_BLEND` / `blendConfidence`. Padel-rule questions (would this point win the game, is the set
over) go through `score.js` (`winsGameOn`, `gameWonAt`, `setFinished`, `validSetScore`). Headlines carry
the numbers (`"P2 won 9/12 points (75%) when ..., vs 4/15 (27%) when ..."`). Clips are what the
player should watch, usually the points that make the case against them.

```js
// web/js/insights/rules/smash.js  (then add `...smash` to rules/index.js, and its minN to settings.js)
import { nameOrId, frac, pct, vsOthers, versus } from "../util.js";
export default [{ id: "smash-finish", category: "Shots", needs: ["chains"],
  evaluate({ chains }, match, cfg) {
    // vsOthers: per player, a = their {k, n}, b = the other three pooled.
    const stats = Object.fromEntries(Object.entries(chains.players).map(([pid, p]) => [pid, p.types.smash?.winner]));
    return vsOthers(stats).filter(({ a }) => a.n >= cfg.minN).map(({ pid, a, b, st }) => ({
      polarity: a.k / a.n > b.k / b.n ? "strength" : "weakness", players: [pid], ...versus(a, b),
      magnitude: Math.abs(a.k / a.n - b.k / b.n), confidence: 0.7, clips: st.clips,
      headline: `${nameOrId(match, pid)} finished ${frac(a.k, a.n)} smashes with a winner, vs ${pct(b.k / b.n)} for the others.` }));
  } }];
```

Tests: `node tests/analyses/insights.mjs` (the tests and BH in `analyses/common/stats.js`, the engine's counting and
merging, synthetic, degraded and the real match: every finding respects its rule's minimum N and
passed the false-discovery control; no rule states the same finding for every player).

Rules on return of serve (`rules/returns.js`): `return-depth` (share of deep / short returns
against the other returners), `return-side` (points won and errors, deuce against ad, per
player), `return-depth-payoff` (points won after a deep against a short return). On partner
coordination (`rules/coordination.js`): `pair-sync` (depth sync against the other pairs; the
sample is `depthSync.moves`, not the overlapping 1 s steps), `middle-gap` (rallies with a gap
≥ 6 m), `gap-points` (points won with the gap open against closed at the last shot),
`middle-winners` (winners against through the middle lane against a third; a data note while
fewer than 10 landing points are known). On reaction (`rules/reaction.js`, each player against
the other three pooled): `reaction-delay` (permutation test of the per-hit delays, minN 40),
`first-step` (Fisher, minN 30), `recovery` (Fisher, minN 30; the detail says that no-man's land
counts as out of position, which favours a back-court style). Tests: `node tests/analyses/reaction.mjs`.

