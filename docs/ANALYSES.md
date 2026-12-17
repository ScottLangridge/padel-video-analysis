# Analyses and views

Stats are computed in the browser from the loaded match model (`web/js/model.js`,
spec `docs/SCHEMA.md`). There are two layers:

* **Analysis plugins** (`web/js/analyses/*.js`) are pure functions with no DOM:
  `compute(match, opts?) -> result`. Node can run them (see `tests/analyses/run.mjs`).
* **Views** (`web/js/views/*.js`) are the tabs that draw results and play clips
  through the shell's player. They are registered in `web/js/views/registry.js`.

Run the tests with `node tests/analyses/run.mjs` (also `node tests/model/run.mjs` for the loader and
`node tests/geometry/run.mjs` for the projection).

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
| `serves` | Per server and team: serves, service lets, 1st/2nd serve in %, faults (a let is not a fault), double faults, serve winners, points won on serve (overall, on 1st, on 2nd: by the `attempt` of the deciding serve), and return points won (team). Attempts come from the shot's `attempt` (SCHEMA.md §6): a let keeps the attempt it replays, so a let on the second serve is still a second serve. Every serve has a fault reason (if a fault), a contact and a bounce, both raw and normalised (server at the near end), a box: the box it had to land in, from the server's half (deuce = receiver's right / ad), with `wrongBox` when it landed in the other one, a direction (T / body / wide by the bounce's distance from the centre line) and a depth. Per server and box: % in, direction %, deep %, a 1σ ellipse and the RMS spread. |
| `returns` | Return of serve per player: count, % in, and points won when that player returned. |
| `rallies` | One row per rally (duration, length in shots without faulted or let serves (`rally.rally_length`; a double fault is 0), server, winner, end reason, score), histograms by shots and by seconds with win % per bucket for each team, the longest rallies, and a summary. |
| `momentum` | Running point differential (A − B) after each decided rally, points won, the biggest lead per team, the longest run and the number of lead changes. |
| `zones` | Seconds and share of tracked play time in each depth zone (net / no-man's land / back, from `ZONES`), per player and team. Boundaries: net < 4.5 m, no-man's land 4.5–7 m, back ≥ 7 m (behind the service line); see "Court-zone time" below. |
| `movement` | Distance run during play (total, per rally, per minute), average distance from the net, average lateral position in the player's own view, and the average position mirrored to the near end. |
| `partners` | Per team: partner spacing (mean, median, lateral, depth gap), plus the time and share spent in each formation: both at net, both back, split, other. Formation clips are the runs of ≥ 1 s. |
| `heatmap` | Seconds per `heatmap.cell` m cell for each player: as filmed, split by the end the team occupied, and mirrored to one end. Samples outside the floor count in the nearest edge cell, so totals match `zones`. |
| `contact` | Where rally shots were hit from (the zone of the contact point), per player and team. |
| `placement` | The landing point of every shot: the first bounce, or for a direct out the first wall/fence contact. Each point has outcome, type, raw and hitter-normalised coordinates, zone and lane. Per player: depth and lane distribution of rally shots that landed in. |
| `comparison` | About 35 headline metrics side by side for P1–P4 and the team columns (`teamCols`, from `teamColumns`: both teams, or each partnership per line-up when partners rotate), grouped, each with a format and a "better" direction. `rows[].teams` is keyed by column id. The best player (and team column) is marked; ties of more than half the players are not marked. A cell that is `null` (not a stat) means the metric does not apply to that column. |
| `partnerships` | Per pairing (merged over line-ups): rallies played, won, lost, unknown, lets, points won %, points won on serve and on return, opponents, sets, and how many decided results are unsure (`confidence.js isTentative`). |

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

## Catalogue: views

| id | View |
|---|---|
| `stats` | Partnerships (or Teams) table: points won per pairing with a won/lost bar, on serve, on return, unsure count. Comparison table (best value marked ▲, filterable by group, rows with no data hidden; team columns per partnership under a line-up header when partners rotate; "–" = not applicable, "n/a" = not in the data), a shot-mix table (player × shot type), and small multiples (one bar chart per metric). Every underlined number plays its clips. |
| `serves` | All serves on one court, rotated so the server is at the near end (contact → bounce, × for faults), filterable by server and box, with 1σ ellipses and T/body/wide guides. Also a bounce-density map per server, a consistency table (in, T/body/wide, deep, spread) and a serve summary. Click a serve to play it. |
| `heatmaps` | Position heatmap per player on a shared scale. Layouts: mirrored to one end (with the average position), split by end, or as filmed. Players can be toggled. Each map shows the zone-time split. |
| `shots` | Shot placement map with markers coloured and shaped by outcome. Filters: hitter, shot type, outcome, serves. Optional contact → landing paths. Panels show outcome counts, depth and lane distributions, and a per-hitter depth table. Click a marker or use "Play these N shots". |
| `rallies` | Summary tiles, length histograms (shots and seconds) with who won each length bucket, and a sortable, filterable table of every rally (winner as the pair's names when partners rotate, "?" for unsure winners and low-confidence scores, ✓ for results checked by hand; filter "Result: Unsure / Checked by you"). Click a row to play it. The rally currently playing is highlighted. |
| `momentum` | Step chart of the point differential over match time or point number, with team-coloured point markers (hollow = unsure result), set dividers (with the new partners when they rotate), a crosshair tooltip, click-to-play, and a playhead that follows the video. Tiles show points, biggest leads, the longest run and lead changes. |
