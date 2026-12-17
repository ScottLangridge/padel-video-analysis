// Partnership rules: which partner a player won more with (when partners rotate), and how
// each pair does in short against long rallies.
import { rallyLength } from "../../analyses/rallies.js";
import { rallyLineup, pairId, setsLabel } from "../../analyses/lineups.js";
import { rallyClip } from "../../analyses/util.js";
import { name, pairName, frac, kn, separated, clipsConfidence, WINNER_NOTE } from "../util.js";

const partnerCompare = {
  id: "partner-compare", category: "Partnership", needs: ["partnerships"], minN: 15,
  title: "Best partner",
  evaluate({ partnerships: P }, match) {
    if (!P.rotates) return [];
    const out = [];
    for (const pid of P.players) {
      const mine = P.pairs.filter((x) => x.players.includes(pid) && x.winPct.den >= this.minN);
      if (mine.length < 2) continue;
      mine.sort((a, b) => b.winPct.v - a.winPct.v);
      const best = mine[0], worst = mine[mine.length - 1];
      if (!separated(kn(best.winPct), kn(worst.winPct))) continue;
      const partner = (x) => x.players.find((q) => q !== pid);
      const c = clipsConfidence(match, [...best.played.clips, ...worst.played.clips]);
      out.push({
        polarity: "strength", players: [pid, partner(best)], key: `partner-compare|${pid}`,
        headline: `${name(match, pid)} won ${frac(best.winPct.num, best.winPct.den)} points with ${name(match, partner(best))} (${setsLabel(best.sets).toLowerCase()}), but ${frac(worst.winPct.num, worst.winPct.den)} with ${name(match, partner(worst))} (${setsLabel(worst.sets).toLowerCase()}).`,
        detail: "Different opponents too, so part of the gap is the opposition. Clips: the points won with the better partner.",
        magnitude: best.winPct.v - worst.winPct.v, confidence: c, n: Math.min(best.winPct.den, worst.winPct.den),
        evidence: { a: kn(best.winPct), b: kn(worst.winPct) }, clips: best.won.clips, dataNote: c < 0.5 ? WINNER_NOTE : undefined,
      });
    }
    return out;
  },
};

const SHORT = 4, LONG = 9;
const rallyLengthRule = {
  id: "rally-length", category: "Partnership", needs: ["rallies"], minN: 12,
  title: "Short against long rallies",
  evaluate(_res, match) {
    const acc = new Map();
    for (const r of match?.rallies ?? []) {
      if (r.winner_team !== "A" && r.winner_team !== "B") continue;
      const len = rallyLength(r);
      if (len == null || (len > SHORT && len < LONG)) continue;
      const lu = rallyLineup(match, r);
      for (const t of ["A", "B"]) {
        const id = pairId(lu[t]);
        if (!acc.has(id)) acc.set(id, { players: lu[t], short: { k: 0, n: 0, won: [], all: [] }, long: { k: 0, n: 0, won: [], all: [] } });
        const b = acc.get(id)[len <= SHORT ? "short" : "long"];
        const c = rallyClip(r);
        b.n++; if (c) b.all.push(c);
        if (r.winner_team === t) { b.k++; if (c) b.won.push(c); }
      }
    }
    const out = [];
    for (const p of acc.values()) {
      const { short, long } = p;
      if (!(short.n >= this.minN && long.n >= this.minN) || !separated(short, long)) continue;
      const longBetter = long.k / long.n > short.k / short.n;
      const c = clipsConfidence(match, [...short.all, ...long.all]);
      out.push({
        polarity: longBetter ? "strength" : "weakness", players: p.players,
        headline: `${pairName(match, p.players)} won ${frac(long.k, long.n)} of the long rallies (${LONG}+ shots), but ${frac(short.k, short.n)} of the short ones (${SHORT} or fewer).`,
        detail: longBetter ? "They win the patient points; the quick points (serve, return, first volley) are where they leak." : "They win the quick points but lose the long ones: patience and consistency in the rally. Clips: the long rallies lost.",
        magnitude: Math.abs(long.k / long.n - short.k / short.n), confidence: c, n: Math.min(short.n, long.n),
        evidence: { a: short, b: long }, clips: longBetter ? short.all.filter((x) => !short.won.includes(x)) : long.all.filter((x) => !long.won.includes(x)),
        dataNote: c < 0.5 ? WINNER_NOTE : undefined,
      });
    }
    return out;
  },
};

export default [partnerCompare, rallyLengthRule];
