// Serve and return rules: points won on serve and on return against the other players,
// and the first serve.
import { name, pct, frac, kn, separated, clipsConfidence, WINNER_NOTE } from "../util.js";

/** Each player's pct stat against the other players' pooled stat. */
function vsOthers(stats) {
  const ids = Object.keys(stats);
  return ids.map((pid) => {
    const a = kn(stats[pid]);
    const b = ids.filter((q) => q !== pid).reduce((acc, q) => ({ k: acc.k + kn(stats[q]).k, n: acc.n + kn(stats[q]).n }), { k: 0, n: 0 });
    return { pid, a, b, st: stats[pid] };
  });
}

const servePoints = {
  id: "serve-points", category: "Serve & return", needs: ["serves"], minN: 15,
  title: "Points won on serve",
  evaluate({ serves: S }, match) {
    const stats = Object.fromEntries(Object.entries(S.players).map(([p, x]) => [p, x.pointsWon]));
    return vsOthers(stats).filter((x) => x.a.n >= this.minN && x.b.n >= this.minN && separated(x.a, x.b)).map((x) => {
      const good = x.a.k / x.a.n > x.b.k / x.b.n, c = clipsConfidence(match, x.st.clips);
      return {
        polarity: good ? "strength" : "weakness", players: [x.pid],
        headline: `${name(match, x.pid)} won ${frac(x.a.k, x.a.n)} points on their serve, vs ${pct(x.b.k / x.b.n)} for the other servers.`,
        detail: good ? "A reliable service game." : "Service games are where the pair should be strongest: look at what follows the serve.",
        magnitude: Math.abs(x.a.k / x.a.n - x.b.k / x.b.n), confidence: c, n: Math.min(x.a.n, x.b.n), evidence: { a: x.a, b: x.b },
        clips: x.st.clips, dataNote: c < 0.5 ? WINNER_NOTE : undefined,
      };
    });
  },
};

const returnPoints = {
  id: "return-points", category: "Serve & return", needs: ["returns"], minN: 15,
  title: "Points won when returning",
  evaluate({ returns: R }, match) {
    const out = [];
    const won = vsOthers(Object.fromEntries(Object.entries(R.players).map(([p, x]) => [p, x.pointsWon])));
    for (const x of won) {
      if (!(x.a.n >= this.minN && x.b.n >= this.minN && separated(x.a, x.b))) continue;
      const good = x.a.k / x.a.n > x.b.k / x.b.n, c = clipsConfidence(match, x.st.clips);
      out.push({
        polarity: good ? "strength" : "weakness", players: [x.pid], key: `return-points|${x.pid}`,
        headline: `When ${name(match, x.pid)} returned serve, their pair won ${frac(x.a.k, x.a.n)} points, vs ${pct(x.b.k / x.b.n)} when the others returned.`,
        detail: good ? "A return that neutralises the serve." : "Get the return deep and low, away from the net player.",
        magnitude: Math.abs(x.a.k / x.a.n - x.b.k / x.b.n), confidence: c, n: Math.min(x.a.n, x.b.n), evidence: { a: x.a, b: x.b },
        clips: x.st.clips, dataNote: c < 0.5 ? WINNER_NOTE : undefined,
      });
    }
    const inPct = vsOthers(Object.fromEntries(Object.entries(R.players).map(([p, x]) => [p, x.inPct])));
    for (const x of inPct) {
      if (!(x.a.n >= this.minN && x.b.n >= this.minN) || x.a.k / x.a.n >= x.b.k / x.b.n || !separated(x.a, x.b)) continue;
      out.push({
        polarity: "weakness", players: [x.pid], key: `return-in|${x.pid}`,
        headline: `${name(match, x.pid)} put ${frac(x.a.k, x.a.n)} returns in play, vs ${pct(x.b.k / x.b.n)} for the other players.`,
        detail: "A missed return is a free point for the servers: aim for margin.",
        magnitude: Math.min(1, (x.b.k / x.b.n - x.a.k / x.a.n) * 2), confidence: 0.7, n: Math.min(x.a.n, x.b.n), evidence: { a: x.a, b: x.b },
        clips: R.players[x.pid].returns.clips,
      });
    }
    return out;
  },
};

const firstServe = {
  id: "first-serve", category: "Serve & return", needs: ["serves"], minN: 15,
  title: "First serve",
  evaluate({ serves: S }, match) {
    const stats = Object.fromEntries(Object.entries(S.players).map(([p, x]) => [p, x.firstIn]));
    return vsOthers(stats).filter((x) => x.a.n >= this.minN && x.b.n >= this.minN && separated(x.a, x.b)).map((x) => {
      const good = x.a.k / x.a.n > x.b.k / x.b.n;
      const p = S.players[x.pid];
      return {
        polarity: good ? "strength" : "weakness", players: [x.pid],
        headline: `${name(match, x.pid)} landed ${frac(x.a.k, x.a.n)} first serves, vs ${pct(x.b.k / x.b.n)} for the other servers${p.doubleFaults.v ? ` (${p.doubleFaults.v} double fault${p.doubleFaults.v > 1 ? "s" : ""})` : ""}.`,
        detail: good ? "Consistent first serve." : "In padel the first serve is about placement, not pace: take a little off it.",
        magnitude: Math.min(1, Math.abs(x.a.k / x.a.n - x.b.k / x.b.n) * 2), confidence: 0.7, n: Math.min(x.a.n, x.b.n),
        evidence: { a: x.a, b: x.b }, clips: good ? x.st.clips : p.faults.clips,
      };
    });
  },
};

export default [servePoints, returnPoints, firstServe];
