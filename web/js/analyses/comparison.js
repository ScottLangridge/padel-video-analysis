// Player comparison: every headline metric side by side for the four players and
// both teams, with the best player value marked. Built from the other analyses.
import hits from "./hits.js";
import outcomes from "./outcomes.js";
import serves from "./serves.js";
import returns from "./returns.js";
import zones from "./zones.js";
import movement from "./movement.js";
import partners from "./partners.js";
import contact from "./contact.js";
import placement from "./placement.js";
import { playerIds, isNum } from "./util.js";
import { teamColumns } from "./lineups.js";

/**
 * Row spec: [id, group, label, fmt, better, pick(result, who, isTeam) -> stat]
 * fmt: int | pct | m | s | m1 (metres, 1 decimal) | ratio ; better: "high" | "low" | null
 */
const ROWS = [
  ["hits", "Hitting", "Hits (incl. serves)", "int", null, (r, w, team) => r.hits[team ? "teams" : "players"][w]?.hits],
  ["hitShare", "Hitting", "Share of team's hits", "pct", null, (r, w, team) => (team ? null : r.hits.players[w]?.teamShare)],
  ["inPct", "Outcomes", "Rally shots in", "pct", "high", (r, w, t) => r.outcomes[t ? "teams" : "players"][w]?.inPct],
  ["winners", "Outcomes", "Winners", "int", "high", (r, w, t) => r.outcomes[t ? "teams" : "players"][w]?.winners],
  ["errors", "Outcomes", "Errors (point-ending)", "int", "low", (r, w, t) => r.outcomes[t ? "teams" : "players"][w]?.errors],
  ["unforced", "Outcomes", "Unforced errors (proxy)", "int", "low", (r, w, t) => r.outcomes[t ? "teams" : "players"][w]?.unforced],
  ["wer", "Outcomes", "Winner / error ratio", "ratio", "high", (r, w, t) => r.outcomes[t ? "teams" : "players"][w]?.winnerErrorRatio],
  ["outLeft", "Outcomes", "Out left", "int", "low", (r, w, t) => r.outcomes[t ? "teams" : "players"][w]?.outLeft],
  ["outRight", "Outcomes", "Out right", "int", "low", (r, w, t) => r.outcomes[t ? "teams" : "players"][w]?.outRight],
  ["outBack", "Outcomes", "Out back", "int", "low", (r, w, t) => r.outcomes[t ? "teams" : "players"][w]?.outBack],
  ["net", "Outcomes", "Into the net", "int", "low", (r, w, t) => r.outcomes[t ? "teams" : "players"][w]?.net],
  ["serves", "Serve", "Serves", "int", null, (r, w, t) => r.serves[t ? "teams" : "players"][w]?.serves],
  ["firstIn", "Serve", "1st serve in", "pct", "high", (r, w, t) => r.serves[t ? "teams" : "players"][w]?.firstIn],
  ["secondIn", "Serve", "2nd serve in", "pct", "high", (r, w, t) => r.serves[t ? "teams" : "players"][w]?.secondIn],
  ["faults", "Serve", "Faults", "int", "low", (r, w, t) => r.serves[t ? "teams" : "players"][w]?.faults],
  ["doubleFaults", "Serve", "Double faults", "int", "low", (r, w, t) => r.serves[t ? "teams" : "players"][w]?.doubleFaults],
  ["aces", "Serve", "Serve winners", "int", "high", (r, w, t) => r.serves[t ? "teams" : "players"][w]?.aces],
  ["servePts", "Serve", "Points won on serve", "pct", "high", (r, w, t) => r.serves[t ? "teams" : "players"][w]?.pointsWon],
  ["returns", "Return", "Returns", "int", null, (r, w, t) => r.returns[t ? "teams" : "players"][w]?.returns],
  ["returnIn", "Return", "Returns in", "pct", "high", (r, w, t) => r.returns[t ? "teams" : "players"][w]?.inPct],
  ["returnPts", "Return", "Points won when returning", "pct", "high", (r, w, t) => r.returns[t ? "teams" : "players"][w]?.pointsWon],
  ["returnErr", "Return", "Return errors", "pct", "low", (r, w, t) => r.returns[t ? "teams" : "players"][w]?.errors],
  ["returnDeep", "Return", "Returns deep", "pct", "high", (r, w, t) => r.returns[t ? "teams" : "players"][w]?.depthZones?.back],
  ["returnDepth", "Return", "Average return depth", "m1", "high", (r, w, t) => r.returns[t ? "teams" : "players"][w]?.depth],
  ["zoneNet", "Position", "Time at the net", "pct", "high", (r, w, t) => r.zones[t ? "teams" : "players"][w]?.share?.net],
  ["zoneMid", "Position", "Time in no-man's land", "pct", "low", (r, w, t) => r.zones[t ? "teams" : "players"][w]?.share?.mid],
  ["zoneBack", "Position", "Time at the back", "pct", null, (r, w, t) => r.zones[t ? "teams" : "players"][w]?.share?.back],
  ["depth", "Position", "Average distance from net", "m1", null, (r, w, t) => (t ? null : r.movement.players[w]?.depth)],
  ["lateral", "Position", "Average lateral position (+ = own right)", "m1", null, (r, w, t) => (t ? null : r.movement.players[w]?.lateral)],
  ["distance", "Movement", "Distance covered", "m", null, (r, w, t) => r.movement[t ? "teams" : "players"][w]?.distance],
  ["distRally", "Movement", "Distance per rally", "m1", null, (r, w, t) => r.movement[t ? "teams" : "players"][w]?.perRally],
  ["distMin", "Movement", "Distance per minute of play", "m", null, (r, w, t) => r.movement[t ? "teams" : "players"][w]?.perMinute],
  ["topSpeed", "Movement", "Top speed (m/s)", "num1", null, (r, w, t) => (t ? null : r.movement.players[w]?.topSpeed)],
  ["sprints", "Movement", "Sprints (≥ 3 m/s)", "int", null, (r, w, t) => (t ? null : r.movement.players[w]?.sprints)],
  ["spacing", "Pair", "Partner spacing (mean)", "m1", null, (r, w, t) => (t ? r.partners.teams[w]?.spacing : null)],
  ["bothNet", "Pair", "Both partners at the net", "pct", "high", (r, w, t) => (t ? r.partners.teams[w]?.formationShare?.bothNet : null)],
  ["bothBack", "Pair", "Both partners back", "pct", null, (r, w, t) => (t ? r.partners.teams[w]?.formationShare?.bothBack : null)],
  ["split", "Pair", "Split (one up, one back)", "pct", "low", (r, w, t) => (t ? r.partners.teams[w]?.formationShare?.split : null)],
  ["hitNet", "Hitting zones", "Rally shots hit at the net", "pct", null, (r, w, t) => r.contact[t ? "teams" : "players"][w]?.zones?.net],
  ["hitBack", "Hitting zones", "Rally shots hit from the back", "pct", null, (r, w, t) => r.contact[t ? "teams" : "players"][w]?.zones?.back],
  ["deep", "Placement", "Rally shots landing deep (back zone)", "pct", "high", (r, w, t) => r.placement[t ? "teams" : "players"][w]?.zones?.back],
];

export const DEPENDS = [hits, outcomes, serves, returns, zones, movement, partners, contact, placement];

function best(values, better) {
  if (!better) return [];
  const vals = Object.entries(values).filter(([, s]) => isNum(s?.v));
  if (vals.length < 2) return [];
  const pick = better === "high" ? Math.max : Math.min;
  const target = pick(...vals.map(([, s]) => s.v));
  if (vals.every(([, s]) => s.v === target)) return [];
  const winners = vals.filter(([, s]) => Math.abs(s.v - target) < 1e-9).map(([k]) => k);
  return winners.length <= Math.max(1, Math.floor(vals.length / 2)) ? winners : [];   // a 3-way tie is no "best"
}

export default {
  id: "comparison",
  title: "Player comparison",
  description: "All headline metrics side by side for the four players and each team; when partners rotate, one column per partnership and line-up instead of per team letter. The best value is marked where higher or lower is clearly better.",
  compute(match, opts) {
    // Results of the dependencies for a (sliced) match: memoised by run() when it passes
    // resultsFor, computed directly otherwise.
    const resultsFor = (m) => {
      if (m === match && opts?.results) return Object.fromEntries(DEPENDS.map((a) => [a.id, opts.results[a.id] ?? a.compute(m, opts)]));
      if (opts?.resultsFor) return opts.resultsFor(m);
      return Object.fromEntries(DEPENDS.map((a) => [a.id, a.compute(m, opts)]));
    };
    const r = resultsFor(match);
    const ids = playerIds(match);
    const cols = teamColumns(match);
    const colResults = new Map(cols.map((c) => [c.id, c.slice === match ? r : resultsFor(c.slice)]));
    const safe = (fn) => { try { return fn() ?? null; } catch { return null; } };
    const rows = ROWS.map(([id, group, label, fmt, better, pick]) => {
      const players = Object.fromEntries(ids.map((p) => [p, safe(() => pick(r, p, false))]));
      const teams = Object.fromEntries(cols.map((c) => [c.id, safe(() => pick(colResults.get(c.id), c.team, true))]));
      return { id, group, label, fmt, better, players, teams, best: best(players, better), bestTeam: best(teams, better) };
    });
    // Drop rows where nothing at all is known (e.g. position rows without tracks) only if asked.
    const out = opts?.hideEmpty ? rows.filter((x) => [...Object.values(x.players), ...Object.values(x.teams)].some((s) => isNum(s?.v))) : rows;
    const teamCols = cols.map(({ slice, lineup, ...c }) => ({ ...c, sets: lineup?.sets ?? [] }));
    return { players: ids, teamCols, groups: [...new Set(out.map((x) => x.group))], rows: out };
  },
};
