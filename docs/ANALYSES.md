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
* **Per player and per team**: results are keyed `players: { P1.. }` and
  `teams: { A, B }`. Team values are re-aggregated from counts; they are not averages of percentages.
  Inside one analysis a team is `players[].team` (`teamPlayers`), the starting line-up.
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
* **Tunables** are in `web/js/analyses/settings.js` (`DEFAULTS`). To override them, export
  `ANALYSIS = { serve: { tMax: 1.5 } }` from `web/js/config.js`, or pass `opts` to `compute`.
  The depth zones (`ZONES`) and court geometry (`COURT`) always come from `config.js`.
* **Tracks** only count inside `play` segments. If there are no segments, the rally spans are used instead.
  Steps faster than `tracks.maxSpeed` and gaps longer than `tracks.maxGap` are not counted as running.
* Rally summaries (`server`, `last_hitter`, ...) are derived from the shots at load time (SCHEMA.md §5), so
  a corrected hitter moves serve and error stats with it. Analyses read `r.server` / `r.last_hitter`.
* `playerPlaySamples` is cached per match object (zones, movement, partners and heatmap share it).
* `run(match, id)` in `analyses/index.js` memoises results per match object and returns
  `{ error }` instead of throwing. Views use `run`.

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
import { h, playable, playerName, fmtStat } from "./common.js";
export default function lobsView() {
  let root;
  return { id: "lobs", title: "Lobs",
    mount(el, ctx) {
      const r = run(ctx.match, "lobs");
      root = h("div.pv-view", Object.entries(r.players ?? {}).map(([p, x]) =>
        playable(h("div", `${playerName(ctx.match, p)}: ${fmtStat(x.lobShare, "pct")}`), ctx, x.lobShare.clips, "Lobs")));
      el.append(root);
    },
    unmount() { root?.remove(); } };
}
```

Then add `lobsView()` to `views` in `web/js/views/registry.js`. `common.js` has the shared parts:
`h`/`s` (DOM/SVG), `court()` (top-down court in metres, near end at the bottom), `chips()` filters,
`tip()` tooltips, `playable()`/`play()`, outcome markers, and formatting. Styles go in
`web/css/views.css` (class prefix `pv-`, variables from the shell's `app.css` with fallbacks).
`registry.js` loads that stylesheet itself.

## Catalogue: analyses

| id | What it computes |
|---|---|
| `hits` | Hits per player (serves included) and team, a breakdown by shot type, and each player's share of the team's hits. |
| `outcomes` | Rally shots only (no serves): % in, out left/right/back (from the hitter's view), net, winners, point-ending errors, and an **unforced-error proxy**: the incoming ball was not a smash/víbora/bandeja and arrived ≥ `unforced.minTime` s after the previous hit. Also forced errors, errors that can't be classified, double faults, and the winner/error ratio. |
| `explorer` | Shot explorer: every shot's ball flight on one court, filterable by hitter, phase, contact zone, type and outcome; coloured by hitter, height or outcome (outcome = landing markers coloured and shaped by outcome, the old Shots tab; `?view=shots` opens it). Breakdown: outcome counts, depth and lane of rally shots that landed in, a per-hitter depth table. Hover for details, click to play, "Play all". See WEB.md. |
| `replay` | Rally replay: an animated 3D replay of the rally at the video's playhead (WEB.md). |
| `serves` | Per server and team: serves, service lets, 1st/2nd serve in %, faults (a let is not a fault), double faults, serve winners, points won on serve (overall, on 1st, on 2nd: by the `attempt` of the deciding serve), and return points won (team). Attempts come from the shot's `attempt` (SCHEMA.md §6): a let keeps the attempt it replays, so a let on the second serve is still a second serve. Every serve has a fault reason (if a fault), a contact and a bounce, both raw and normalised (server at the near end), a box: the box it had to land in, from the server's half (deuce = receiver's right / ad), with `wrongBox` when it landed in the other one, a direction (T / body / wide by the bounce's distance from the centre line) and a depth. Per server and box: % in, direction %, deep %, a 1σ ellipse and the RMS spread. |
| `returns` | Return of serve per player and team, overall and per serve side (`sides.deuce` / `sides.ad`, the box the serve had to land in: `serves.js servingBox`): returns, % in, errors (out / net, or the return ended the point as the returner's error), points won and lost when returning, **depth** in metres from the net (the return's bounce when the ball tracker has one, else where the serving pair hit the next shot, `depthFromBounce` counts the former), depth classes by `ZONES` (net = the next shot was played inside 4.5 m of the net: mostly where the incoming server stood, not proof of a volley; mid; back = deep) and points won by depth class (`wonByDepth`). `returns[]` lists every return. |
| `rallies` | One row per rally (duration, length in shots without faulted or let serves (`rally.rally_length`; a double fault is 0), server, winner, end reason, score), histograms by shots and by seconds with win % per bucket for each team, the longest rallies, and a summary. |
| `momentum` | Running point differential (A − B) after each decided rally, points won, the biggest lead per team, the longest run and the number of lead changes. |
| `zones` | Seconds and share of tracked play time in each depth zone (net / no-man's land / back, from `ZONES`), per player and team. Boundaries: net < 4.5 m, no-man's land 4.5–7 m, back ≥ 7 m (behind the service line); see "Court-zone time" below. |
| `movement` | Distance run during play (total, per rally, per minute), average distance from the net, average lateral position in the player's own view, the average position mirrored to the near end, **top speed** (median of the 5 fastest per-rally peaks of the 0.4 s speed from raw positions; clips = those 5 moments; see "Top speed" below), **sprints** (≥ 3 m/s for ≥ 0.6 s, as clips) and the same per set (`bySet`). Tunables: `ANALYSIS.movement` (`lag`, `topN`, `minRallies`, `jumpDelta`, `sprintSpeed`, `sprintMin`). |
| `partners` | Per team: partner spacing (mean, median, lateral, depth gap), plus the time and share spent in each formation: both at net, both back, split, other. Formation clips are the runs of ≥ 1 s. |
| `heatmap` | Seconds per `heatmap.cell` m cell for each player: as filmed, split by the end the team occupied, and mirrored to one end. Samples outside the floor count in the nearest edge cell, so totals match `zones`. |
| `contact` | Where rally shots were hit from (the zone of the contact point), per player and team. |
| `placement` | The landing point of every shot: the first bounce, or for a direct out the first wall/fence contact. Each point has outcome, type, raw and hitter-normalised coordinates, zone and lane. Per player: depth and lane distribution of rally shots that landed in. |
| `comparison` | About 35 headline metrics side by side for P1–P4 and the team columns (`teamCols`, from `teamColumns`: both teams, or each partnership per line-up when partners rotate), grouped, each with a format and a "better" direction. `rows[].teams` is keyed by column id. The best player (and team column) is marked; ties of more than half the players are not marked. A cell that is `null` (not a stat) means the metric does not apply to that column. |
| `partnerships` | Per pairing (merged over line-ups): rallies played, won, lost, unknown, lets, points won %, points won on serve and on return, opponents, sets, and how many decided results are unsure (`confidence.js isTentative`). |
| `formations` | Pair formation per tracked play sample with the partners of the moment (`rally.teams`), from the config `ZONES`: both at net, split, both back, other (someone in no-man's land). Time share per pair (`pairs`) and per line-up (`lineups`), runs ≥ 1 s as clips, and points won by the formation held when the last shot of the point was hit (`lastShot`, serves excluded; `allClips` = every such point). Per player over all their partners. |
| `net-gaining` | Every lob (shot type `lob`, or any rally shot whose ball track rises above `netGain.lobHeight` = 4 m): did the lobbing pair get both players into the net zone within `netGain.window` = 2.5 s (`netWon`, excluding lobs hit while already both at the net), how long it took, did the lobber follow the lob in (`followed`), and points won after it. Per lobber and per pair. |
| `chains` | Shot-outcome chains per player and shot type: points won by the hitter's pair, shots that ended the point (winner / error), and the opponents' reply (error, winner against, kept in play). `rally` = all non-serve shots. Faulted and let serves are skipped. |
| `pressure` | Points won on game points (serving), break points faced and on return, deuce (golden point: the deciding point counts as both), and tie-break set points, against the other points, per player and pair. Rallies whose `score_before` confidence is below `CONFIDENCE.score` are skipped and counted (`skipped`, `used`). |
| `error-map` | Every point-ending error (net, out, unknown kind) with the contact position (raw and mirrored to the near end), zone, lane, kind and shot type; per player by zone (with the error rate: errors / rally shots from that zone), kind, type and lane. |
| `coordination` | Partner coordination per pairing of the moment (`rally.teams`): lateral spacing (mean, median), **moving together**: correlation of the partners' sideways (`corrX`) and up/back (`corrY`) movement over 1 s steps, and `depthSync` = how often a move up or back by the pair (once per step, the partner who moved more: ≥ 1 m in 1 s) is matched by the other moving the same way (≥ 0.5 m; clips = moments they moved apart; `moves` = a conservative count of independent moves for statistics), **middle gap**: share of play with the partners ≥ `gapMin` = 6 m apart laterally (`gapShare`, runs ≥ 1 s as clips, `gapRallies` = rallies with such a run), points won with the gap open or closed when the point-ending shot was hit (`gapOpenWon`, `gapClosedWon`), and the opponents' winners that landed in the middle lane of the pair's half (`middleWinnersAgainst`, only where the landing point is known). Tunables: `ANALYSIS.coordination` (`gapMin`, `lag`, `minRun`, `moveMin`, `followMin`). |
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

## Catalogue: views

| id | View |
|---|---|
| `insights` | The match report (first tab after the Viewer): score by set with the pairs of each set ("?" note when the score is low confidence), points won per pair, duration, rallies, the longest rally (▶), a data-confidence note, the key takeaways, a card per player (top 3 strengths, top 3 things to work on) and every finding ranked, filterable by player, type and category. Each finding has a ▶ that plays its clips. Findings come from the insights engine (below). |
| `stats` | Download CSV (player stats, rallies, shots). Partnerships (or Teams) table: points won per pairing with a won/lost bar, on serve, on return, unsure count. Comparison table (best value marked ▲, filterable by group, rows with no data hidden; team columns per partnership under a line-up header when partners rotate; "–" = not applicable, "n/a" = not in the data), a shot-mix table (player × shot type), and small multiples (one bar chart per metric). Every underlined number plays its clips. |
| `serves` | All serves on one court, rotated so the server is at the near end (contact → bounce, × for faults), filterable by server and box, with 1σ ellipses and T/body/wide guides. Also a bounce-density map per server, a consistency table (in, T/body/wide, deep, spread) and a serve summary. Click a serve to play it. |
| `heatmaps` | Position heatmap per player on a shared scale. Layouts: mirrored to one end (with the average position), split by end, or as filmed. Players can be toggled. Each map shows the zone-time split. |
| `rallies` | Download CSV (rallies, shots). Summary tiles, length histograms (shots and seconds) with who won each length bucket, and a sortable, filterable table of every rally (winner as the pair's names when partners rotate, "?" for unsure winners and low-confidence scores, ✓ for results checked by hand; filter "Result: Unsure / Checked by you"). Click a row to play it. The rally currently playing is highlighted. |
| `momentum` | Step chart of the point differential over match time or point number, with team-coloured point markers (hollow = unsure result), set dividers (with the new partners when they rotate), a crosshair tooltip, click-to-play, and a playhead that follows the video. Tiles show points, biggest leads, the longest run and lead changes. |
| `highlights` | A card per reel (longest rallies, most hits, best points, comebacks; then winners per player): count and duration, "▶ Play reel" (the whole reel as a condensed playlist: rallies padded by the pre/post-roll, gaps skipped, in match order), "Copy link" (`?playlist=<id>`), and the list of rallies with their note (click to play one). The rally on screen is highlighted. |
| `playercard` | One player (chips): avatar (initials on the player colour), pairings with points won, 16 key stats against the average of the four players (a bar of the difference, green / red where a direction is better, clickable values), strengths and things to work on from the insights engine (▶ plays the clips), and three thumbnails: position heatmap (mirrored, with the average spot), serve map (contacts from the near end, bounce lines where known, hollow = fault) and **error map** (contact point of each point-ending error by kind, mirrored to the near end; click to play). "Print" prints only the card (print CSS in `views.css`). |

## Insights engine

`web/js/insights/engine.js` turns analysis results into plain-English findings. A rule (in
`web/js/insights/rules/*.js`, listed in `rules/index.js`) is
`{ id, category, needs: [analysis ids], minN?, evaluate(results, match) -> Finding[] }`.
A finding is `{ headline, detail, magnitude (0..1), confidence (0..1), clips, players,
polarity: "strength" | "weakness" | "info", n, evidence?, key?, dataNote? }`, or `{ note }` for a
data note (shown, never ranked). `generate(match, { run })` runs every rule and:

* drops a finding whose sample (`n`, `evidence.a.n`, `evidence.b.n`) is below
  `max(rule.minN ?? 10, 8)`, or whose evidence does not hold up: `evidence: {a: {k, n}, b: {k, n}}`
  needs non-overlapping 80% Wilson intervals, `evidence: {a, p0}` an interval that excludes `p0`
  (helpers in `insights/util.js`: `wilson`, `separated`, `excludes`, `frac`, `name`, `clipsConfidence`);
* scores `magnitude × confidence × n / (n + 10)`, dedupes by `key` (default rule + players +
  polarity), and returns `{ findings (ranked), top, players: {P1: {strengths, weaknesses}}, notes, errors }`.

Put data quality in `confidence` (e.g. `clipsConfidence(match, clips)` = mean winner confidence of
the rallies) and say why in `dataNote`; the view marks findings below 0.6 with ⚠. Headlines carry
the numbers (`"P2 won 9/12 points (75%) when ..., but 4/15 (27%) when ..."`). Clips are what the
player should watch, usually the points that make the case against them.

```js
// web/js/insights/rules/smash.js  (then add `...smash` to rules/index.js)
import { name, frac, pct, kn, excludes } from "../util.js";
export default [{ id: "smash-finish", category: "Shots", needs: ["chains"], minN: 12,
  evaluate({ chains }, match) {
    return Object.entries(chains.players).map(([pid, p]) => [pid, p.types.smash?.winner]).filter(([, st]) => st && st.den >= 12)
      .filter(([, st]) => excludes(kn(st), 0.3)).map(([pid, st]) => ({
        polarity: st.v > 0.3 ? "strength" : "weakness", players: [pid], n: st.den, evidence: { a: kn(st), p0: 0.3 },
        headline: `${name(match, pid)} finished ${frac(st.num, st.den)} smashes with a winner (typical: ${pct(0.3)}).`,
        magnitude: Math.abs(st.v - 0.3), confidence: 0.7, clips: st.clips }));
  } }];
```

Tests: `node tests/analyses/insights.mjs` (synthetic, degraded and the real match; every finding
respects its rule's minimum N).

Rules on return of serve (`rules/returns.js`): `return-depth` (share of deep / short returns
against the other returners), `return-side` (points won and errors, deuce against ad, per
player), `return-depth-payoff` (points won after a deep against a short return). On partner
coordination (`rules/coordination.js`): `pair-sync` (depth sync against the other pairs; the
sample is `depthSync.moves`, not the overlapping 1 s steps), `middle-gap` (rallies with a gap
≥ 6 m), `gap-points` (points won with the gap open against closed at the last shot),
`middle-winners` (winners against through the middle lane against a third; a data note while
fewer than 10 landing points are known).

