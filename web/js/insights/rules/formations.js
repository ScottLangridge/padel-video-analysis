// Formation rules: points won by the formation held at the last shot, net presence
// against the opponents, and time with a player stranded in no-man's land.
import { lineups, pairId, setsLabel } from "../../analyses/lineups.js";
import { ZONES } from "../../config.js";
import { kn, frac, pct, pairName, separated, clipsConfidence, uniqClips, WINNER_NOTE } from "../util.js";

const NET_MAX = ZONES.find((z) => z.id === "net")?.max ?? 4.5;

const LABEL = {
  bothNet: "both at the net", split: "split (one up, one back)", bothBack: "both back",
  other: "caught with a player in no-man's land",
};
const midMax = ZONES.find((z) => z.id === "mid")?.max ?? 7;

const formationPoints = {
  id: "formation-points", category: "Formation", needs: ["formations"], minN: 10,
  title: "Points won by formation",
  evaluate({ formations: F }, match) {
    if (!F.available) return [{ note: "Formations: no player tracks, so formation findings are skipped." }];
    const out = [];
    for (const p of Object.values(F.pairs)) {
      const cands = Object.entries(p.lastShot).filter(([, st]) => st.den >= this.minN && st.v !== null);
      if (cands.length < 2) continue;
      cands.sort((a, b) => b[1].v - a[1].v);
      const [bf, best] = cands[0], [wf, worst] = cands[cands.length - 1];
      if (!separated(kn(best), kn(worst))) continue;
      const pair = pairName(match, p.players);
      const conf = clipsConfidence(match, [...best.allClips, ...worst.allClips]);
      out.push({
        polarity: "weakness", players: p.players,
        headline: `${pair} won ${frac(best.num, best.den)} points when ${LABEL[bf]}, but ${frac(worst.num, worst.den)} when ${LABEL[wf]}.`,
        detail: `Formation at the moment the last shot of the point was hit. Watch the ${worst.den} points that ended while ${LABEL[wf]}.`,
        magnitude: best.v - worst.v, confidence: 0.9 * conf, n: Math.min(best.den, worst.den),
        evidence: { a: kn(best), b: kn(worst) }, clips: worst.allClips, dataNote: conf < 0.5 ? WINNER_NOTE : undefined,
      });
    }
    return out;
  },
};

const netPresence = {
  id: "net-presence", category: "Formation", needs: ["formations"], minN: 20,
  title: "Net presence against the opponents",
  evaluate({ formations: F }, match) {
    if (!F.available) return [];
    const out = [];
    const lus = lineups(match);
    for (const lu of F.lineups) {
      const rallies = lus.find((l) => l.key === lu.key)?.rallyIds ?? [];
      const up = (t) => (lu.share[t].bothNet.v ?? 0) + (lu.share[t].split.v ?? 0);
      if (lu.share.A.bothNet.v === null || lu.share.B.bothNet.v === null) continue;
      const [lo, hi] = up("A") <= up("B") ? ["A", "B"] : ["B", "A"];
      const diff = up(hi) - up(lo);
      if (diff < 0.08) continue;
      const pLo = F.pairs[pairId(lu.teams[lo])], when = lus.length > 1 ? ` in ${(setsLabel(lu.sets) || "their sets").toLowerCase()}` : "";
      const ids = new Set(rallies);
      out.push({
        polarity: "weakness", players: lu.teams[lo], key: `net-presence|${lu.key}`,
        headline: `${pairName(match, lu.teams[lo])} had a player at the net only ${pct(up(lo))} of the time${when}, vs ${pct(up(hi))} for ${pairName(match, lu.teams[hi])}.`,
        detail: `Share of tracked play with at least one partner within ${NET_MAX} m of the net. The pair that holds the net usually wins the point. Clips: stretches where both stayed back.`,
        magnitude: Math.min(1, diff * 1.5), confidence: 0.85, n: rallies.length,
        clips: uniqClips((pLo?.share.bothBack.clips ?? []).filter((c) => ids.has(c.rally_id))),
      });
    }
    return out;
  },
};

const noMansLand = {
  id: "no-mans-land", category: "Formation", needs: ["formations", "partnerships"], minN: 20,
  title: "Stranded in no-man's land",
  evaluate({ formations: F, partnerships: P }, match) {
    if (!F.available) return [];
    const out = [];
    for (const p of Object.values(F.pairs)) {
      const share = p.share.other.v;
      const played = P.pairs.find((x) => x.id === p.id)?.played.v ?? 0;
      if (share === null || share < 0.3) continue;
      out.push({
        polarity: "weakness", players: p.players,
        headline: `${pairName(match, p.players)} had a player stranded in no-man's land ${pct(share)} of the time.`,
        detail: `No-man's land here is ${NET_MAX}–${midMax} m from the net: too deep to volley, too close to defend off the glass. Move up together or back together.`,
        magnitude: Math.min(1, (share - 0.2) * 1.2), confidence: 0.8, n: played,
        clips: uniqClips(p.share.other.clips ?? []),
      });
    }
    return out;
  },
};

export default [formationPoints, netPresence, noMansLand];
