// Return-of-serve rules: return depth against the other returners, deuce against ad side,
// and whether a deep return pays off.
import { name, pct, frac, kn, separated, clipsConfidence, WINNER_NOTE } from "../util.js";

const DEPTH_NOTE = "Return depth is mostly measured from where the serving pair hit the next shot (the ball tracker rarely has the bounce).";

/** Each player's {k, n} against the other players' pooled {k, n}. */
function vsOthers(stats) {
  const ids = Object.keys(stats);
  return ids.map((pid) => {
    const a = kn(stats[pid]);
    const b = ids.filter((q) => q !== pid).reduce((acc, q) => ({ k: acc.k + kn(stats[q]).k, n: acc.n + kn(stats[q]).n }), { k: 0, n: 0 });
    return { pid, a, b, st: stats[pid] };
  });
}

const returnDepth = {
  id: "return-depth", category: "Serve & return", needs: ["returns"], minN: 15,
  title: "Return depth",
  evaluate({ returns: R }, match) {
    const out = [];
    for (const [zone, good, what] of [["back", true, "deep (the serving pair had to play from behind the service line)"], ["net", false, "short (the serving pair played the next shot inside 4.5 m of the net)"]]) {
      const stats = Object.fromEntries(Object.entries(R.players).map(([p, x]) => [p, x.depthZones[zone]]));
      for (const x of vsOthers(stats)) {
        if (!(x.a.n >= this.minN && x.b.n >= this.minN) || !separated(x.a, x.b)) continue;
        const more = x.a.k / x.a.n > x.b.k / x.b.n;
        out.push({
          polarity: more === good ? "strength" : "weakness", players: [x.pid], key: `return-depth|${x.pid}|${more === good ? "s" : "w"}`,
          headline: `${frac(x.a.k, x.a.n)} of ${name(match, x.pid)}'s returns were ${what}, vs ${pct(x.b.k / x.b.n)} for the other returners.`,
          detail: more === good ? "Deep returns keep the servers back and buy time to take the net." : "Short returns let the serving pair attack from the net. Try a lob over the net player, or keep the return low at the incoming server's feet.",
          magnitude: Math.min(1, Math.abs(x.a.k / x.a.n - x.b.k / x.b.n) * 1.5), confidence: 0.6, n: Math.min(x.a.n, x.b.n),
          evidence: { a: x.a, b: x.b }, clips: x.st.clips ?? [], dataNote: DEPTH_NOTE,
        });
      }
    }
    return out;
  },
};

const returnSide = {
  id: "return-side", category: "Serve & return", needs: ["returns"], minN: 12,
  title: "Return: deuce against ad side",
  evaluate({ returns: R }, match) {
    const out = [];
    for (const [pid, p] of Object.entries(R.players)) {
      const d = p.sides?.deuce, ad = p.sides?.ad;
      if (!d || !ad) continue;
      for (const [key, what, goodHigh] of [["pointsWon", "won", true], ["errors", "missed", false]]) {
        const a = kn(d[key]), b = kn(ad[key]);
        if (!(a.n >= this.minN && b.n >= this.minN) || !separated(a, b)) continue;
        const deuceHigher = a.k / a.n > b.k / b.n;
        const better = deuceHigher === goodHigh ? "deuce" : "ad", worse = better === "deuce" ? "ad" : "deuce";
        const st = (worse === "deuce" ? d : ad)[key], c = key === "pointsWon" ? clipsConfidence(match, st.clips) : 0.7;
        out.push({
          polarity: "weakness", players: [pid], key: `return-side|${key}|${pid}`,
          headline: `Returning on the deuce side ${name(match, pid)} ${what} ${frac(a.k, a.n)}${key === "pointsWon" ? " points" : " returns"}; on the ad side ${frac(b.k, b.n)}.`,
          detail: `The ${worse} side is the weaker return. Watch those returns: position, the serve they faced, where they went.`,
          magnitude: Math.min(1, Math.abs(a.k / a.n - b.k / b.n) * 1.5), confidence: c, n: Math.min(a.n, b.n),
          evidence: { a, b }, clips: key === "pointsWon" ? (worse === "deuce" ? d : ad).pointsLost.clips : st.clips,
          dataNote: key === "pointsWon" && c < 0.5 ? WINNER_NOTE : undefined,
        });
      }
    }
    return out;
  },
};

const returnPayoff = {
  id: "return-depth-payoff", category: "Serve & return", needs: ["returns"], minN: 10,
  title: "Does a deep return pay off?",
  evaluate({ returns: R }, match) {
    const out = [];
    for (const [pid, p] of Object.entries(R.players)) {
      const a = kn(p.wonByDepth?.back), b = kn(p.wonByDepth?.net);
      if (!(a.n >= this.minN && b.n >= this.minN) || !separated(a, b)) continue;
      const deepBetter = a.k / a.n > b.k / b.n, c = clipsConfidence(match, p.wonByDepth.net.clips);
      out.push({
        polarity: "info", players: [pid],
        headline: `${name(match, pid)}'s pair won ${frac(a.k, a.n)} points after a deep return, but ${frac(b.k, b.n)} after a short one.`,
        detail: deepBetter ? "Depth on the return is worth points for this player: prioritise it over pace." : "Short returns worked better here: likely low returns at the server's feet.",
        magnitude: Math.min(1, Math.abs(a.k / a.n - b.k / b.n)), confidence: Math.min(c, 0.6), n: Math.min(a.n, b.n),
        evidence: { a, b }, clips: (deepBetter ? p.wonByDepth.net : p.wonByDepth.back).clips, dataNote: DEPTH_NOTE,
      });
    }
    return out;
  },
};

export default [returnDepth, returnSide, returnPayoff];
