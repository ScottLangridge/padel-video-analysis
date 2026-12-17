// Shot outcomes per player: % in, outs by direction, net, winners, errors and an
// unforced-error estimate (a person's forced / unforced verdict, rally.error_type, wins where
// given; a hand-set rally.last_hitter wins over the last shot's hitter). Rally shots only: serves (aces, faults) have their own analysis.
// Only points count (util.js rallies / shots: isPoint).
import { settings } from "./settings.js";
import {
  perPlayer, shots, rallies, shotClip, rallyClip, countStat, pctStat, mergeCount,
  isNum, ratio, pointEnder, errorTypeOf, hasShots,
} from "./util.js";
import { prevShot } from "./common/shots.js";
import { OUT_OUTCOMES, ERROR_END_REASONS } from "./common/vocab.js";
import { perTeam } from "./common/teams.js";

const COUNT_KEYS = ["errorsChecked", "shots", "outLeft", "outRight", "outBack", "net", "outTotal", "winners", "errors", "unforced", "forced", "unclearErrors", "doubleFaults"];

/** Rates per rally shot, so players with different volumes compare (Stats marks only these). */
function addRates(x) {
  const n = x.shots.v;
  const rate = (st) => (isNum(st?.v) && isNum(n) ? pctStat(st.v, n, st.clips) : { v: null });
  x.winnerRate = rate(x.winners);
  x.errorRate = rate(x.errors);
  x.unforcedRate = rate(x.unforced);
  x.winnerErrorRatio = { v: ratio(x.winners.v, x.errors.v), num: x.winners.v, den: x.errors.v };
}

export default {
  id: "outcomes",
  title: "Shot outcomes, winners and errors",
  description: "Rally shots (serves excluded): % in, outs left/right/back (hitter's view), net, winners, errors, and forced / unforced errors (a person's verdict from the Review queue where given, else an estimate), as counts and per rally shot.",
  compute(match, opts) {
    const s = settings(opts);
    const clip = (x) => shotClip(match, x, s.clip);
    const play = shots(match).filter((x) => x.type !== "serve");
    const rs = rallies(match);
    const anyShots = hasShots(match);

    const players = perPlayer(match, (pid) => {
      const mine = play.filter((x) => x.player === pid);
      const known = mine.filter((x) => x.outcome && x.outcome !== "unknown");
      const isIn = known.filter((x) => x.outcome === "in" || x.outcome === "winner");
      // A player with no rally shots at all has no outcome stats (n/a), not zeros.
      const has = mine.length > 0;
      const by = (o) => countStat(mine.filter((x) => x.outcome === o).map(clip).filter(Boolean), has);

      // Winners: a rally shot with outcome "winner", or the rally shot that ended a point
      // "winner" by this player. Errors: the rally shot that ended a point with an error.
      // A point that ended on a serve (ace, fault) is neither (endingShot skips serves).
      const winnerShots = new Map(mine.filter((x) => x.outcome === "winner").map((x) => [x.id, x]));
      const errorShots = [], unforced = [], forced = [], unclear = [], extraWinners = [];
      const checked = [];   // errors whose forced / unforced type a person gave
      for (const r of rs) {
        const end = pointEnder(r);   // a hand-set last hitter beats the last shot's hitter
        if (!end || end.player !== pid) continue;
        const last = end.shot;
        if (r.end_reason === "winner") { if (last) winnerShots.set(last.id, last); else extraWinners.push(rallyClip(r)); continue; }
        if (!ERROR_END_REASONS.includes(r.end_reason)) continue;
        const c = last ? clip(last) : rallyClip(r);
        if (!c) continue;
        errorShots.push(c);
        // Forced / unforced: a person's verdict (Review queue) when given, else the estimate.
        const given = errorTypeOf(r);
        if (given) { (given === "unforced" ? unforced : forced).push(c); checked.push(c); continue; }
        const prev = last ? prevShot(match, last) : null;
        if (!prev || !isNum(prev.t) || !isNum(last.t)) { unclear.push(c); continue; }
        const attacking = s.unforced.attackingTypes.includes(prev.type);
        const dt = last.t - prev.t;
        (!attacking && dt >= s.unforced.minTime ? unforced : forced).push(c);
      }
      const doubleFaults = rs.filter((r) => r.end_reason === "double_fault" && r.server === pid).map((r) => rallyClip(r)).filter(Boolean);
      const x = {
        shots: countStat(mine.map(clip).filter(Boolean), has),
        known: { v: has ? known.length : null },
        inPct: pctStat(isIn.length, known.length, isIn.map(clip).filter(Boolean)),
        outLeft: by("out_left"), outRight: by("out_right"), outBack: by("out_back"), net: by("net"),
        outTotal: countStat(mine.filter((q) => OUT_OUTCOMES.includes(q.outcome)).map(clip).filter(Boolean), has),
        winners: countStat([...[...winnerShots.values()].map(clip), ...extraWinners].filter(Boolean), has || extraWinners.length > 0),
        errors: countStat(errorShots, has || errorShots.length > 0),
        errorsChecked: countStat(checked, has || checked.length > 0),
        unforced: countStat(unforced, has),
        forced: countStat(forced, has),
        unclearErrors: countStat(unclear, has),
        doubleFaults: countStat(doubleFaults, anyShots),
      };
      addRates(x);
      return x;
    });

    const teams = perTeam(match, (t, pl) => {
      const ps = pl.map((p) => players[p]);
      const agg = Object.fromEntries(COUNT_KEYS.map((k) => [k, mergeCount(...ps.map((p) => p[k]))]));
      const n = ps.reduce((a, p) => a + (p.inPct.num ?? 0), 0), d = ps.reduce((a, p) => a + (p.inPct.den ?? 0), 0);
      agg.inPct = pctStat(n, d, ps.flatMap((p) => p.inPct.clips ?? []));
      agg.known = { v: ps.some((p) => isNum(p.known.v)) ? d : null };
      addRates(agg);
      return agg;
    });
    return { players, teams, unattributed: play.filter((x) => !x.player || !players[x.player]).length };
  },
};
