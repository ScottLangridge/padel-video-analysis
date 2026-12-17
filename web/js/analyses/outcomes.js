// Shot outcomes per player: % in, outs by direction, net, winners, errors and an
// unforced-error proxy. Rally-play shots only (serves have their own analysis).
import { settings } from "./settings.js";
import {
  perPlayer, shots, rallies, shotClip, rallyClip, countStat, pctStat, teamPlayers, mergeCount, TEAMS,
  OUT_OUTCOMES, ERROR_END_REASONS, prevShot, isNum, ratio,
} from "./util.js";

/** The shot that ended a rally, attributed to `last_hitter`. */
function endingShot(r) {
  const list = r?.shots ?? [];
  for (let i = list.length - 1; i >= 0; i--) if (!r.last_hitter || list[i].player === r.last_hitter) return list[i];
  return list[list.length - 1] ?? null;
}

export default {
  id: "outcomes",
  title: "Shot outcomes, winners and errors",
  description: "Rally shots (serves excluded): % in, outs left/right/back (hitter's view), net, winners, errors and an unforced-error proxy.",
  compute(match, opts) {
    const s = settings(opts);
    const clip = (x) => shotClip(match, x, s.clip);
    const play = shots(match).filter((x) => x.type !== "serve");
    const rs = rallies(match);

    const players = perPlayer(match, (pid) => {
      const mine = play.filter((x) => x.player === pid);
      const known = mine.filter((x) => x.outcome && x.outcome !== "unknown");
      const isIn = known.filter((x) => x.outcome === "in" || x.outcome === "winner");
      const by = (o) => countStat(mine.filter((x) => x.outcome === o).map(clip).filter(Boolean));

      // Winners: winner outcome on a shot, or a rally ended "winner" by this player.
      const winnerShots = new Map(mine.filter((x) => x.outcome === "winner").map((x) => [x.id, x]));
      const errorShots = [], unforced = [], forced = [], unclear = [];
      for (const r of rs) {
        if (r.last_hitter !== pid) continue;
        const last = endingShot(r);
        if (r.end_reason === "winner") { if (last) winnerShots.set(last.id, last); continue; }
        if (!ERROR_END_REASONS.includes(r.end_reason)) continue;
        const c = last ? clip(last) : rallyClip(r);
        if (!c) continue;
        errorShots.push(c);
        const prev = last ? prevShot(match, last) : null;
        if (!prev || !isNum(prev.t) || !isNum(last?.t)) { unclear.push(c); continue; }
        const attacking = s.unforced.attackingTypes.includes(prev.type);
        const dt = last.t - prev.t;
        (!attacking && dt >= s.unforced.minTime ? unforced : forced).push(c);
      }
      const doubleFaults = rs.filter((r) => r.end_reason === "double_fault" && r.server === pid).map((r) => rallyClip(r)).filter(Boolean);
      return {
        shots: countStat(mine.map(clip).filter(Boolean)),
        known: { v: known.length },
        inPct: pctStat(isIn.length, known.length, isIn.map(clip).filter(Boolean)),
        outLeft: by("out_left"), outRight: by("out_right"), outBack: by("out_back"), net: by("net"),
        outTotal: countStat(mine.filter((x) => OUT_OUTCOMES.includes(x.outcome)).map(clip).filter(Boolean)),
        winners: countStat([...winnerShots.values()].map(clip).filter(Boolean)),
        errors: countStat(errorShots),
        unforced: countStat(unforced),
        forced: countStat(forced),
        unclearErrors: countStat(unclear),
        doubleFaults: countStat(doubleFaults),
      };
    });

    const tp = teamPlayers(match);
    const keys = ["shots", "outLeft", "outRight", "outBack", "net", "outTotal", "winners", "errors", "unforced", "forced", "unclearErrors", "doubleFaults"];
    const teams = Object.fromEntries(TEAMS.map((t) => {
      const ps = tp[t].map((p) => players[p]);
      const agg = Object.fromEntries(keys.map((k) => [k, mergeCount(...ps.map((p) => p[k]))]));
      const n = ps.reduce((a, p) => a + (p.inPct.num ?? 0), 0), d = ps.reduce((a, p) => a + (p.inPct.den ?? 0), 0);
      agg.inPct = pctStat(n, d, ps.flatMap((p) => p.inPct.clips ?? []));
      agg.known = { v: d };
      return [t, agg];
    }));
    for (const x of [...Object.values(players), ...Object.values(teams)]) {
      x.winnerErrorRatio = { v: ratio(x.winners.v, x.errors.v), num: x.winners.v, den: x.errors.v };
    }
    return { players, teams, unattributed: play.filter((x) => !x.player || !players[x.player]).length };
  },
};
