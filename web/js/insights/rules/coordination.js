// Partner-coordination rules: moving up and back together, the middle gap, and points
// lost with the gap open.
import { pairName } from "../../analyses/lineups.js";
import { pct, frac, kn, separated, excludes, clipsConfidence, WINNER_NOTE } from "../util.js";

const pooled = (list) => list.reduce((acc, x) => ({ k: acc.k + x.k, n: acc.n + x.n }), { k: 0, n: 0 });

const pairSync = {
  id: "pair-sync", category: "Partnership", needs: ["coordination"], minN: 30,
  title: "Moving up and back together",
  evaluate({ coordination: C }, match) {
    if (!C.available) return [{ note: "Partner coordination: no player tracks, so moving together and the middle gap are skipped." }];
    const ids = Object.keys(C.pairs).filter((id) => C.pairs[id].depthSync?.den);
    // Conservative sample: overlapping 1 s steps of one move count once (depthSync.moves).
    const ev = (st) => ({ k: Math.round(st.v * st.moves), n: st.moves });
    const out = [];
    for (const id of ids) {
      const P = C.pairs[id], a = ev(P.depthSync);
      const b = pooled(ids.filter((q) => q !== id).map((q) => ev(C.pairs[q].depthSync)));
      if (!(a.n >= this.minN && b.n >= this.minN) || !separated(a, b)) continue;
      const good = a.k / a.n > b.k / b.n;
      out.push({
        polarity: good ? "strength" : "weakness", players: P.players,
        headline: `When one of ${pairName(match, P.players)} moved up or back (1 m or more in a second), the partner went the same way ${pct(a.k / a.n)} of the time, vs ${pct(b.k / b.n)} for the other pairs.`,
        detail: good ? "They move as a unit: up together after a good shot, back together under a lob." : "Partners drifting apart in depth open the diagonal gap. Call 'up' / 'back' and move together.",
        magnitude: Math.min(1, Math.abs(a.k / a.n - b.k / b.n) * 2), confidence: 0.65, n: Math.min(a.n, b.n), evidence: { a, b },
        clips: good ? [] : P.depthSync.clips,
      });
    }
    return out;
  },
};

const middleGap = {
  id: "middle-gap", category: "Partnership", needs: ["coordination"], minN: 20,
  title: "Leaving the middle open",
  evaluate({ coordination: C }, match) {
    if (!C.available) return [];
    const ids = Object.keys(C.pairs).filter((id) => C.pairs[id].gapRallies?.den);
    const out = [];
    for (const id of ids) {
      const P = C.pairs[id], a = kn(P.gapRallies);
      const b = pooled(ids.filter((q) => q !== id).map((q) => kn(C.pairs[q].gapRallies)));
      if (!(a.n >= this.minN && b.n >= this.minN) || !separated(a, b)) continue;
      const more = a.k / a.n > b.k / b.n;
      out.push({
        polarity: more ? "weakness" : "strength", players: P.players,
        headline: `${pairName(match, P.players)} left a middle gap of ${C.gapMin} m or more for a second or longer in ${frac(a.k, a.n)} rallies, vs ${pct(b.k / b.n)} for the other pairs.`,
        detail: more ? "The middle is the highest-percentage target in padel. When your partner is pulled wide, shift across with them." : "They keep the middle closed.",
        magnitude: Math.min(1, Math.abs(a.k / a.n - b.k / b.n) * 1.5), confidence: 0.7, n: Math.min(a.n, b.n), evidence: { a, b },
        clips: more ? P.gapRuns.clips : [],
      });
    }
    return out;
  },
};

const gapPoints = {
  id: "gap-points", category: "Partnership", needs: ["coordination"], minN: 10,
  title: "Points with the middle open",
  evaluate({ coordination: C }, match) {
    if (!C.available) return [];
    const out = [];
    for (const P of Object.values(C.pairs)) {
      const a = kn(P.gapOpenWon), b = kn(P.gapClosedWon);
      if (!(a.n >= this.minN && b.n >= this.minN) || !separated(a, b)) continue;
      const worse = a.k / a.n < b.k / b.n, c = clipsConfidence(match, P.gapOpenWon.clips);
      out.push({
        polarity: worse ? "weakness" : "info", players: P.players,
        headline: `${pairName(match, P.players)} won ${frac(a.k, a.n)} points when the middle was open (${C.gapMin} m or more apart) at the last shot, vs ${frac(b.k, b.n)} when it was closed.`,
        detail: worse ? "The gap costs points: close the middle before the opponents' shot, not after." : "The open middle did not cost them points.",
        magnitude: Math.min(1, Math.abs(a.k / a.n - b.k / b.n)), confidence: c, n: Math.min(a.n, b.n), evidence: { a, b },
        clips: P.gapOpenWon.clips, dataNote: c < 0.5 ? WINNER_NOTE : undefined,
      });
    }
    return out;
  },
};

const middleWinners = {
  id: "middle-winners", category: "Partnership", needs: ["coordination"], minN: 10,
  title: "Winners through the middle",
  evaluate({ coordination: C }, match) {
    const out = [], located = Object.values(C.pairs).reduce((a, P) => a + (P.middleWinnersAgainst?.den ?? 0), 0);
    if (located < this.minN) return [{ note: `Shots through the middle: the landing point of only ${located} winner${located === 1 ? "" : "s"} against is known (ball tracker coverage), so winners through the middle are not assessed.` }];
    for (const P of Object.values(C.pairs)) {
      const a = kn(P.middleWinnersAgainst);
      if (!(a.n >= this.minN) || !excludes(a, 1 / 3)) continue;
      const more = a.k / a.n > 1 / 3;
      out.push({
        polarity: more ? "weakness" : "strength", players: P.players,
        headline: `${frac(a.k, a.n)} of the winners against ${pairName(match, P.players)} went through the middle lane (a third would be even).`,
        detail: more ? "Opponents find the middle: decide who takes the middle ball (usually the forehand, or the player who hit the last shot)." : "The middle is well covered.",
        magnitude: Math.min(1, Math.abs(a.k / a.n - 1 / 3) * 2), confidence: 0.6, n: a.n, evidence: { a, p0: 1 / 3 },
        clips: P.middleWinnersAgainst.clips,
      });
    }
    return out;
  },
};

export default [pairSync, middleGap, gapPoints, middleWinners];
