// Formation rules: points by the formation held one shot before the end, net presence and
// time in transition against the opponents of the same line-up (paired permutation tests over
// rallies: the shares come from autocorrelated 5 Hz samples, so the rally is the unit).
import { lineups, setsLabel } from "../../analyses/lineups.js";
import { ZONES } from "../../config.js";
import { FORMATION_IDS } from "../../analyses/common/formation.js";
import { frac, pct, pairName, clipsConfidence, uniqClips, WINNER_NOTE } from "../util.js";
import { kn, rate, pooled, signFlipTest, seedOf } from "../../analyses/common/stats.js";

const NET_MAX = ZONES.find((z) => z.id === "net")?.max ?? 4.5;
const MID_MAX = ZONES.find((z) => z.id === "mid")?.max ?? 7;

const LABEL = {
  bothNet: "both at the net", split: "split (one up, one back)", bothBack: "both back",
  other: "in transition (a player in no-man's land)",
};

const formationPoints = {
  id: "formation-points", category: "Formation", needs: ["formations"],
  title: "Points by formation before the end",
  evaluate({ formations: F }, match, cfg) {
    if (!F.available) return [{ note: "Formations: no player tracks, so formation findings are skipped." }];
    const out = [];
    for (const p of Object.values(F.pairs)) {
      for (const f of FORMATION_IDS) {
        const st = p.beforeEnd[f];
        const a = kn(st), b = pooled(FORMATION_IDS.filter((g) => g !== f).map((g) => kn(p.beforeEnd[g])));
        if (!(a.n >= cfg.minN && b.n >= cfg.minN)) continue;
        const conf = clipsConfidence(match, st.allClips);
        out.push({
          polarity: "info", players: p.players, key: `formation-points|${p.id}|${f}`,
          headline: `Points where ${pairName(match, p.players)} were ${LABEL[f]} one shot before the end: won ${frac(a.k, a.n)}, vs ${frac(b.k, b.n)} in their other formations.`,
          detail: "The formation when the second-to-last shot of the point was hit (points of 3 shots or more), so it is not just the result of the final shot. It describes where the points were won and lost; it does not show that the formation caused it. Clips: those points.",
          magnitude: Math.abs(rate(a) - rate(b)), confidence: 0.9 * conf, n: Math.min(a.n, b.n),
          evidence: { a, b }, clips: st.allClips, dataNote: conf < 0.5 ? WINNER_NOTE : undefined,
        });
      }
    }
    return out;
  },
};

/** Per line-up, a share (key / total, per rally) for each pair, with a paired test of A against B. */
function pairedShares(F, key, cfg) {
  const out = [];
  for (const lu of F.lineups) {
    const rows = lu.rallies.filter((x) => x.A.total > 0 && x.B.total > 0);
    if (rows.length < cfg.minN) continue;
    const diffs = rows.map((x) => x.A[key] / x.A.total - x.B[key] / x.B.total);
    const test = signFlipTest(diffs, { iters: cfg.permutations, seed: seedOf(`${lu.key}|${key}`) });
    out.push({ lu, n: rows.length, p: test.p, share: { A: lu.share.A[key]?.v ?? lu.share.A[key], B: lu.share.B[key]?.v ?? lu.share.B[key] } });
  }
  return out;
}

const netPresence = {
  id: "net-presence", category: "Formation", needs: ["formations"],
  title: "Net presence against the opponents",
  evaluate({ formations: F }, match, cfg) {
    if (!F.available) return [];
    const many = lineups(match).length > 1;
    return pairedShares(F, "anyNet", cfg).map(({ lu, n, p, share }) => {
      const [lo, hi] = share.A <= share.B ? ["A", "B"] : ["B", "A"];
      const pid = (t) => lu.teams[t].join("+");
      const when = many ? ` in ${(setsLabel(lu.sets) || "their sets").toLowerCase()}` : "";
      const P = F.pairs[pid(lo)];
      const ids = new Set(lu.rallies.map((x) => x.rally_id));
      return {
        polarity: "weakness", players: lu.teams[lo], key: `net-presence|${lu.key}`,
        headline: `${pairName(match, lu.teams[lo])} had at least one player at the net ${pct(share[lo])} of the time${when}, vs ${pct(share[hi])} for ${pairName(match, lu.teams[hi])}.`,
        detail: `Share of tracked rally play (from ${F.settle} s after the serve) with at least one partner within ${NET_MAX} m of the net, compared rally by rally with the opponents (${n} rallies). Clips: stretches where both stayed back.`,
        magnitude: Math.min(1, Math.abs(share.A - share.B) * 1.5), confidence: 0.85, n, evidence: { p, test: "sign-flip permutation over rallies" },
        clips: uniqClips((P?.share.bothBack.clips ?? []).filter((c) => ids.has(c.rally_id))),
      };
    });
  },
};

const noMansLand = {
  id: "no-mans-land", category: "Formation", needs: ["formations"],
  title: "Time in transition",
  evaluate({ formations: F }, match, cfg) {
    if (!F.available) return [];
    const many = lineups(match).length > 1;
    return pairedShares(F, "other", cfg).map(({ lu, n, p, share }) => {
      const [hi, lo] = share.A >= share.B ? ["A", "B"] : ["B", "A"];
      const when = many ? ` in ${(setsLabel(lu.sets) || "their sets").toLowerCase()}` : "";
      const P = F.pairs[lu.teams[hi].join("+")];
      const ids = new Set(lu.rallies.map((x) => x.rally_id));
      return {
        polarity: "weakness", players: lu.teams[hi], key: `no-mans-land|${lu.key}`,
        headline: `${pairName(match, lu.teams[hi])} had a player in transition (${NET_MAX}–${MID_MAX} m from the net) ${pct(share[hi])} of the time${when}, vs ${pct(share[lo])} for ${pairName(match, lu.teams[lo])}.`,
        detail: `Tracked rally play from ${F.settle} s after the serve, compared rally by rally with the opponents (${n} rallies). Between the service line and the net zone a player is too deep to volley well and too close to defend off the glass. Clips: those stretches.`,
        magnitude: Math.min(1, Math.abs(share.A - share.B) * 1.5), confidence: 0.8, n, evidence: { p, test: "sign-flip permutation over rallies" },
        clips: uniqClips((P?.share.other.clips ?? []).filter((c) => ids.has(c.rally_id))),
      };
    });
  },
};

export default [formationPoints, netPresence, noMansLand];
