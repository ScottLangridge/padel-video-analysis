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
import reaction from "./reaction.js";
import { playerIds, isNum } from "./util.js";
import { fisher, pooled } from "./common/stats.js";
import { teamColumns } from "./lineups.js";
import { lowShare, cellUncertainty } from "./uncertainty.js";

/**
 * Row spec: [id, group, label, fmt, better, pick(result, who, isTeam) -> stat]
 * fmt: int | pct | m | s | s2 (seconds, 2 decimals) | m1 (metres, 1 decimal) | ratio ; better: "high" | "low" | null
 * `better` is set only on rates of countable events (pct with num/den): those are the only
 * rows where a best value is marked, and only when it passes a test (MARK below). Raw counts
 * (winners, errors, faults) are driven by volume and are never marked; time shares come from
 * autocorrelated samples, so no simple test applies and they are not marked either.
 */
const P = (t) => (t ? "teams" : "players");
const ROWS = [
  ["hits", "Hitting", "Hits (incl. serves)", "int", null, (r, w, t) => r.hits[P(t)][w]?.hits],
  ["hitShare", "Hitting", "Share of team's hits", "pct", null, (r, w, t) => (t ? null : r.hits.players[w]?.teamShare)],
  ["inPct", "Outcomes", "Rally shots in", "pct", "high", (r, w, t) => r.outcomes[P(t)][w]?.inPct],
  ["winners", "Outcomes", "Winners (rally shots)", "int", null, (r, w, t) => r.outcomes[P(t)][w]?.winners],
  ["winnerRate", "Outcomes", "Winners per rally shot", "pct", "high", (r, w, t) => r.outcomes[P(t)][w]?.winnerRate],
  ["errors", "Outcomes", "Errors (point-ending)", "int", null, (r, w, t) => r.outcomes[P(t)][w]?.errors],
  ["errorRate", "Outcomes", "Errors per rally shot", "pct", "low", (r, w, t) => r.outcomes[P(t)][w]?.errorRate],
  ["unforced", "Outcomes", "Unforced errors (your verdict, else estimated)", "int", null, (r, w, t) => r.outcomes[P(t)][w]?.unforced],
  ["unforcedRate", "Outcomes", "Unforced errors per rally shot (your verdict, else estimated)", "pct", "low", (r, w, t) => r.outcomes[P(t)][w]?.unforcedRate],
  ["wer", "Outcomes", "Winner / error ratio", "ratio", null, (r, w, t) => r.outcomes[P(t)][w]?.winnerErrorRatio],
  ["outLeft", "Outcomes", "Out left", "int", null, (r, w, t) => r.outcomes[P(t)][w]?.outLeft],
  ["outRight", "Outcomes", "Out right", "int", null, (r, w, t) => r.outcomes[P(t)][w]?.outRight],
  ["outBack", "Outcomes", "Out back", "int", null, (r, w, t) => r.outcomes[P(t)][w]?.outBack],
  ["net", "Outcomes", "Into the net", "int", null, (r, w, t) => r.outcomes[P(t)][w]?.net],
  ["serves", "Serve", "Serves", "int", null, (r, w, t) => r.serves[P(t)][w]?.serves],
  ["firstIn", "Serve", "1st serve in", "pct", "high", (r, w, t) => r.serves[P(t)][w]?.firstIn],
  ["secondIn", "Serve", "2nd serve in", "pct", "high", (r, w, t) => r.serves[P(t)][w]?.secondIn],
  ["faults", "Serve", "Faults", "int", null, (r, w, t) => r.serves[P(t)][w]?.faults],
  ["faultRate", "Serve", "Faults per serve", "pct", "low", (r, w, t) => r.serves[P(t)][w]?.faultRate],
  ["doubleFaults", "Serve", "Double faults", "int", null, (r, w, t) => r.serves[P(t)][w]?.doubleFaults],
  ["aces", "Serve", "Serve winners", "int", null, (r, w, t) => r.serves[P(t)][w]?.aces],
  ["servePts", "Serve", "Points won on serve", "pct", "high", (r, w, t) => r.serves[P(t)][w]?.pointsWon],
  ["returns", "Return", "Returns", "int", null, (r, w, t) => r.returns[P(t)][w]?.returns],
  ["returnIn", "Return", "Returns in", "pct", "high", (r, w, t) => r.returns[P(t)][w]?.inPct],
  ["returnPts", "Return", "Points won after their return", "pct", "high", (r, w, t) => (t ? null : r.returns.players[w]?.pointsWon)],
  ["returnPtsPair", "Return", "Points won on return (every point received)", "pct", "high", (r, w, t) => (t ? r.returns.teams[w]?.pointsWon : null)],
  ["returnErr", "Return", "Return errors", "pct", "low", (r, w, t) => r.returns[P(t)][w]?.errors],
  ["returnDeep", "Return", "Returns deep", "pct", "high", (r, w, t) => r.returns[P(t)][w]?.depthZones?.back],
  ["returnDepth", "Return", "Average return depth", "m1", null, (r, w, t) => r.returns[P(t)][w]?.depth],
  ["zoneNet", "Position", "Time at the net", "pct", null, (r, w, t) => r.zones[P(t)][w]?.share?.net],
  ["zoneMid", "Position", "Time in no-man's land", "pct", null, (r, w, t) => r.zones[P(t)][w]?.share?.mid],
  ["zoneBack", "Position", "Time at the back", "pct", null, (r, w, t) => r.zones[P(t)][w]?.share?.back],
  ["depth", "Position", "Average distance from net", "m1", null, (r, w, t) => (t ? null : r.movement.players[w]?.depth)],
  ["lateral", "Position", "Average lateral position (+ = own right)", "m1", null, (r, w, t) => (t ? null : r.movement.players[w]?.lateral)],
  ["distance", "Movement", "Distance covered (pair: per player)", "m", null, (r, w, t) => r.movement[P(t)][w]?.distance],
  ["distRally", "Movement", "Distance per rally (pair: per player)", "m1", null, (r, w, t) => r.movement[P(t)][w]?.perRally],
  ["distMin", "Movement", "Distance per minute of play (pair: per player)", "m", null, (r, w, t) => r.movement[P(t)][w]?.perMinute],
  ["topSpeed", "Movement", "Top speed (m/s)", "num1", null, (r, w, t) => (t ? null : r.movement.players[w]?.topSpeed)],
  ["sprints", "Movement", "Sprints (≥ 3 m/s)", "int", null, (r, w, t) => (t ? null : r.movement.players[w]?.sprints)],
  ["reactDelay", "Movement", "Time to get moving after the opponents' hit (median)", "s2", null, (r, w, t) => r.reaction[P(t)][w]?.delay],
  ["anticipated", "Movement", "Already moving at the opponents' hit", "pct", null, (r, w, t) => r.reaction[P(t)][w]?.anticipated],
  ["firstStep", "Movement", "First step towards the ball", "pct", "high", (r, w, t) => r.reaction[P(t)][w]?.firstStep],
  ["recovered", "Movement", "In position when the opponents hit back", "pct", "high", (r, w, t) => r.reaction[P(t)][w]?.recovered],
  ["spacing", "Pair", "Partner spacing (mean)", "m1", null, (r, w, t) => (t ? r.partners.teams[w]?.spacing : null)],
  ["anyNet", "Pair", "At least one partner at the net", "pct", null, (r, w, t) => (t ? r.partners.teams[w]?.anyNet : null)],
  ["bothNet", "Pair", "Both partners at the net", "pct", null, (r, w, t) => (t ? r.partners.teams[w]?.formationShare?.bothNet : null)],
  ["bothBack", "Pair", "Both partners back", "pct", null, (r, w, t) => (t ? r.partners.teams[w]?.formationShare?.bothBack : null)],
  ["split", "Pair", "Split (one up, one back)", "pct", null, (r, w, t) => (t ? r.partners.teams[w]?.formationShare?.split : null)],
  ["transition", "Pair", "In transition (someone in no-man's land)", "pct", null, (r, w, t) => (t ? r.partners.teams[w]?.formationShare?.other : null)],
  ["hitNet", "Hitting zones", "Rally shots hit at the net", "pct", null, (r, w, t) => r.contact[P(t)][w]?.zones?.net],
  ["hitBack", "Hitting zones", "Rally shots hit from the back", "pct", null, (r, w, t) => r.contact[P(t)][w]?.zones?.back],
  ["deep", "Placement", "Rally shots landing deep (back zone)", "pct", "high", (r, w, t) => r.placement[P(t)][w]?.zones?.back],
];

/**
 * What each rate is built from, for its low-confidence share (uncertainty.js lowShare). Rows not
 * listed here are not rates (counts, metres, seconds) and get no uncertainty record.
 */
export const BASIS = {
  hitShare: "shots", inPct: "shots", winnerRate: "shots", errorRate: "shots", unforcedRate: "shots",
  firstIn: "serves", secondIn: "serves", faultRate: "serves",
  servePts: "points", returnPts: "points", returnPtsPair: "points",
  returnIn: "shots", returnErr: "shots", returnDeep: "shots",
  zoneNet: "tracks", zoneMid: "tracks", zoneBack: "tracks",
  anyNet: "tracks", bothNet: "tracks", bothBack: "tracks", split: "tracks", transition: "tracks",
  anticipated: "tracks", firstStep: "tracks", recovered: "tracks",
  hitNet: "shots", hitBack: "shots", deep: "bounces",
};

/** When a best (or worst) value is marked: sample of at least minN, Fisher exact p < alpha. */
export const MARK = { minN: 15, alpha: 0.05 };

export const DEPENDS = [hits, outcomes, serves, returns, zones, movement, partners, contact, placement, reaction];

/**
 * The column whose rate is best (or worst) and differs from the others pooled with Fisher's
 * exact test (p < MARK.alpha), each side with at least MARK.minN. Only rows with a direction
 * and a num/den. Returns [] or [id].
 */
export function marked(values, better, which = "best") {
  if (!better) return [];
  const vals = Object.entries(values).filter(([, st]) => isNum(st?.v) && isNum(st?.num) && isNum(st?.den) && st.den >= MARK.minN);
  if (vals.length < 2) return [];
  const sign = (better === "high") === (which === "best") ? 1 : -1;
  vals.sort((a, b) => sign * (b[1].v - a[1].v));
  const [id, top] = vals[0];
  if (Math.abs(vals[1][1].v - top.v) < 1e-9) return [];
  const rest = pooled(vals.slice(1).map(([, st]) => ({ k: st.num, n: st.den })));
  if (rest.n < MARK.minN) return [];
  return fisher({ k: Math.round(top.num), n: Math.round(top.den) }, { k: Math.round(rest.k), n: Math.round(rest.n) }) < MARK.alpha ? [id] : [];
}

/** Team marks: only between the two pairs of one line-up (same rallies), never across line-ups. */
function markedTeams(teams, cols, better, which) {
  const out = [];
  const groups = new Map();
  for (const c of cols) { const k = c.lineup?.key ?? "all"; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(c.id); }
  for (const ids of groups.values()) out.push(...marked(Object.fromEntries(ids.map((id) => [id, teams[id]])), better, which));
  return out;
}

export default {
  id: "comparison",
  title: "Player comparison",
  description: "All headline metrics side by side for the four players and each team; when partners rotate, one column per partnership and line-up instead of per team letter. A best value is marked only on rates, with a minimum sample and a significant difference (Fisher exact).",
  needs: DEPENDS.map((a) => a.id),
  compute(match, opts, ctx) {
    // Results of the dependencies for the match or a line-up slice: memoised by run() (ctx),
    // computed directly when called without it. On the match, a dependency that failed in
    // run() is computed again here (its error then fails the comparison); on a slice it is
    // left out (its rows are n/a).
    const resultsFor = (m) => {
      if (!ctx?.depsOf) return Object.fromEntries(DEPENDS.map((a) => [a.id, a.compute(m, opts)]));
      if (m === match) return Object.fromEntries(DEPENDS.map((a) => [a.id, ctx.deps[a.id] ?? a.compute(m, opts)]));
      return ctx.depsOf(m);
    };
    const r = resultsFor(match);
    const ids = playerIds(match);
    const cols = teamColumns(match);
    const colResults = new Map(cols.map((c) => [c.id, c.slice === match ? r : resultsFor(c.slice)]));
    const safe = (fn) => { try { return fn() ?? null; } catch { return null; } };
    // Low-confidence shares per player / team column and basis, computed once.
    const lowMemo = new Map();
    const low = (m, pids, basis) => {
      const k = `${pids.join("+")}|${basis}|${m === match ? "" : m?.lineup?.key}`;
      if (!lowMemo.has(k)) lowMemo.set(k, safe(() => lowShare(m, pids, basis)));
      return lowMemo.get(k);
    };
    const rows = ROWS.map(([id, group, label, fmt, better, pick]) => {
      const players = Object.fromEntries(ids.map((p) => [p, safe(() => pick(r, p, false))]));
      const teams = Object.fromEntries(cols.map((c) => [c.id, safe(() => pick(colResults.get(c.id), c.team, true))]));
      const basis = fmt === "pct" ? BASIS[id] : null;
      const unc = basis ? {
        players: Object.fromEntries(ids.map((p) => [p, cellUncertainty(players[p], low(match, [p], basis))])),
        teams: Object.fromEntries(cols.map((c) => [c.id, cellUncertainty(teams[c.id], low(c.slice, c.players, basis))])),
      } : null;
      return { id, group, label, fmt, better, players, teams, basis, unc,
        best: marked(players, better, "best"), worst: marked(players, better, "worst"), bestTeam: markedTeams(teams, cols, better, "best") };
    });
    // Drop rows where nothing at all is known (e.g. position rows without tracks) only if asked.
    const out = opts?.hideEmpty ? rows.filter((x) => [...Object.values(x.players), ...Object.values(x.teams)].some((s) => isNum(s?.v))) : rows;
    const teamCols = cols.map(({ slice, lineup, ...c }) => ({ ...c, sets: lineup?.sets ?? [] }));
    return { players: ids, teamCols, groups: [...new Set(out.map((x) => x.group))], rows: out };
  },
};
