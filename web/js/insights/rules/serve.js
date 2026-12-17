// Serve and return rules: points won on serve and on return, the first serve and returns in
// play, each player against the other players pooled (Fisher exact test in the engine).
import { name, pct, frac, vsOthers, clipsConfidence, WINNER_NOTE } from "../util.js";
import { rate } from "../../analyses/common/stats.js";

const big = (x, minN) => x.a.n >= minN && x.b.n >= minN;

const servePoints = {
  id: "serve-points", category: "Serve & return", needs: ["serves"],
  title: "Points won on serve",
  evaluate({ serves: S }, match, cfg) {
    const stats = Object.fromEntries(Object.entries(S.players).map(([p, x]) => [p, x.pointsWon]));
    return vsOthers(stats).filter((x) => big(x, cfg.minN)).map((x) => {
      const good = rate(x.a) > rate(x.b), c = clipsConfidence(match, x.st.clips);
      return {
        polarity: good ? "strength" : "weakness", players: [x.pid],
        headline: `${name(match, x.pid)} won ${frac(x.a.k, x.a.n)} points on their serve, vs ${pct(rate(x.b))} for the other servers.`,
        detail: good ? "A reliable service game. Clips: the points won on serve." : "Service games are where the pair should be strongest: look at what follows the serve. Clips: the points lost on serve.",
        magnitude: Math.abs(rate(x.a) - rate(x.b)), confidence: c, n: Math.min(x.a.n, x.b.n), evidence: { a: x.a, b: x.b },
        clips: good ? x.st.clips : S.players[x.pid].pointsLost.clips, dataNote: c < 0.5 ? WINNER_NOTE : undefined,
      };
    });
  },
};

const returnPoints = {
  id: "return-points", category: "Serve & return", needs: ["returns"],
  title: "Points won after the return",
  evaluate({ returns: R }, match, cfg) {
    const out = [];
    for (const x of vsOthers(Object.fromEntries(Object.entries(R.players).map(([p, v]) => [p, v.pointsWon])))) {
      if (!big(x, cfg.minN)) continue;
      const good = rate(x.a) > rate(x.b), c = clipsConfidence(match, x.st.clips);
      out.push({
        polarity: good ? "strength" : "weakness", players: [x.pid], key: `return-points|${x.pid}`,
        headline: `When ${name(match, x.pid)} hit the return, their pair won ${frac(x.a.k, x.a.n)} points, vs ${pct(rate(x.b))} when the others returned.`,
        detail: good ? "A return that neutralises the serve. Clips: those points won." : "Get the return deep and low, away from the net player. Clips: the points lost after this player's return.",
        magnitude: Math.abs(rate(x.a) - rate(x.b)), confidence: c, n: Math.min(x.a.n, x.b.n), evidence: { a: x.a, b: x.b },
        clips: good ? x.st.clips : R.players[x.pid].pointsLost.clips, dataNote: c < 0.5 ? WINNER_NOTE : undefined,
      });
    }
    for (const x of vsOthers(Object.fromEntries(Object.entries(R.players).map(([p, v]) => [p, v.inPct])))) {
      if (!big(x, cfg.minN)) continue;
      const good = rate(x.a) > rate(x.b);
      out.push({
        polarity: good ? "strength" : "weakness", players: [x.pid], key: `return-in|${x.pid}`,
        headline: `${name(match, x.pid)} put ${frac(x.a.k, x.a.n)} returns in play, vs ${pct(rate(x.b))} for the other players.`,
        detail: good ? "A dependable return." : "A missed return is a free point for the servers: aim for margin.",
        magnitude: Math.min(1, Math.abs(rate(x.b) - rate(x.a)) * 2), confidence: 0.7, n: Math.min(x.a.n, x.b.n), evidence: { a: x.a, b: x.b },
        clips: good ? x.st.clips : R.players[x.pid].errors.clips,
      });
    }
    return out;
  },
};

const firstServe = {
  id: "first-serve", category: "Serve & return", needs: ["serves"],
  title: "First serve",
  evaluate({ serves: S }, match, cfg) {
    const stats = Object.fromEntries(Object.entries(S.players).map(([p, x]) => [p, x.firstIn]));
    return vsOthers(stats).filter((x) => big(x, cfg.minN)).map((x) => {
      const good = rate(x.a) > rate(x.b);
      const p = S.players[x.pid];
      return {
        polarity: good ? "strength" : "weakness", players: [x.pid],
        headline: `${name(match, x.pid)} landed ${frac(x.a.k, x.a.n)} first serves, vs ${pct(rate(x.b))} for the other servers${p.doubleFaults.v ? ` (${p.doubleFaults.v} double fault${p.doubleFaults.v > 1 ? "s" : ""})` : ""}.`,
        detail: good ? "Consistent first serve. Clips: first serves in." : "In padel the first serve is about placement, not pace: take a little off it. Clips: the faults.",
        magnitude: Math.min(1, Math.abs(rate(x.a) - rate(x.b)) * 2), confidence: 0.7, n: Math.min(x.a.n, x.b.n),
        evidence: { a: x.a, b: x.b }, clips: good ? x.st.clips : p.faults.clips,
      };
    });
  },
};

export default [servePoints, returnPoints, firstServe];
