// Momentum: running point differential (team A minus team B) over the match. When partners
// rotate, "team A" is a different pair in each line-up, so the differential restarts at every
// line-up change and every number is reported per line-up segment, under the pair's names.
import { rallies, rallyClip, isNum, TEAMS, decided } from "./util.js";
import { rallyLineup, lineupKey, setOf } from "./lineups.js";

function tally(pts) {
  let diff = 0, leader = 0, leadChanges = 0;
  const won = { A: 0, B: 0 }, maxLead = { A: 0, B: 0 };
  let run = { team: null, n: 0, from: null }, best = { team: null, n: 0, from: null, to: null };
  for (const p of pts) {
    const t = p.winner;
    won[t]++;
    diff += t === "A" ? 1 : -1;
    p.diff = diff;
    maxLead.A = Math.max(maxLead.A, diff); maxLead.B = Math.max(maxLead.B, -diff);
    const sign = Math.sign(diff);
    if (sign !== 0 && leader !== 0 && sign !== leader) leadChanges++;
    if (sign !== 0) leader = sign;
    if (run.team === t) run.n++; else run = { team: t, n: 1, from: p.rally_id };
    if (run.n > best.n) best = { ...run, to: p.rally_id };
  }
  return {
    pointsWon: { A: { v: won.A }, B: { v: won.B } },
    maxLead: { A: { v: maxLead.A }, B: { v: maxLead.B } },
    longestRun: best.team ? best : null,
    leadChanges: { v: leadChanges },
    final: { v: pts.length ? diff : null },
  };
}

export default {
  id: "momentum",
  title: "Momentum",
  description: "Running point differential (team A minus team B) after every decided point, with biggest leads, longest scoring run and lead changes; restarted and reported per line-up when partners rotate.",
  compute(match) {
    const segments = [];
    for (const r of rallies(match)) {
      if (!decided(r) || !isNum(r.end_t)) continue;
      const lu = rallyLineup(match, r), key = lineupKey(lu);
      let seg = segments[segments.length - 1];
      if (!seg || seg.key !== key) segments.push((seg = { key, teams: lu, sets: [], t0: r.start_t ?? r.end_t, points: [] }));
      const s = setOf(r);
      if (s != null && !seg.sets.includes(s)) seg.sets.push(s);
      seg.points.push({ t: r.end_t, rally_id: r.id, index: r.index ?? null, winner: r.winner_team, end_reason: r.end_reason ?? null,
                        diff: 0, segment: segments.length - 1, clip: rallyClip(r) });
    }
    for (const seg of segments) Object.assign(seg, tally(seg.points));
    // The series restarts at 0 at the start of every segment.
    const series = segments.flatMap((seg, i) => [{ t: seg.t0, diff: 0, start: true, segment: i }, ...seg.points]);
    const points = segments.flatMap((seg) => seg.points);
    const one = segments.length <= 1 ? segments[0] ?? tally([]) : null;
    return {
      series, points, segments, rotates: segments.length > 1,
      // Whole-match totals by team letter only when the letters mean one pair throughout.
      pointsWon: one?.pointsWon ?? null, maxLead: one?.maxLead ?? null, longestRun: one ? one.longestRun : null,
      leadChanges: one?.leadChanges ?? null, final: one?.final ?? null,
    };
  },
};
