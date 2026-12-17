// Momentum: running point differential (team A minus team B) over the match.
import { rallies, rallyClip, isNum, TEAMS } from "./util.js";

export default {
  id: "momentum",
  title: "Momentum",
  description: "Running point differential (Team A minus Team B) after every decided rally, with biggest leads, longest scoring run and lead changes.",
  compute(match) {
    const pts = [];
    let diff = 0, leader = 0, leadChanges = 0;
    const won = { A: 0, B: 0 }, maxLead = { A: 0, B: 0 };
    let run = { team: null, n: 0, from: null }, best = { team: null, n: 0, from: null, to: null };
    for (const r of rallies(match)) {
      if (!TEAMS.includes(r.winner_team) || !isNum(r.end_t)) continue;
      const t = r.winner_team;
      won[t]++;
      diff += t === "A" ? 1 : -1;
      maxLead.A = Math.max(maxLead.A, diff); maxLead.B = Math.max(maxLead.B, -diff);
      const sign = Math.sign(diff);
      if (sign !== 0 && leader !== 0 && sign !== leader) leadChanges++;
      if (sign !== 0) leader = sign;
      if (run.team === t) run.n++; else run = { team: t, n: 1, from: r.id };
      if (run.n > best.n) best = { ...run, to: r.id };
      pts.push({ t: r.end_t, rally_id: r.id, index: r.index ?? null, winner: t, end_reason: r.end_reason ?? null,
                 diff, clip: rallyClip(r) });
    }
    const series = pts.length ? [{ t: rallies(match).find((r) => isNum(r.start_t))?.start_t ?? pts[0].t, diff: 0, start: true }, ...pts] : [];
    return {
      series, points: pts,
      pointsWon: { A: { v: won.A }, B: { v: won.B } },
      maxLead: { A: { v: maxLead.A }, B: { v: maxLead.B } },
      longestRun: best.team ? best : null,
      leadChanges: { v: leadChanges },
      final: { v: pts.length ? diff : null },
    };
  },
};
