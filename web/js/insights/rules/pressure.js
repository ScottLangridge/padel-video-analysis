// Pressure points (game points, break points, deuce) against the other points. Only points
// whose reconstructed score is confident enough count; the rest are skipped and reported.
import { name, frac, pct, kn, separated, clipsConfidence } from "../util.js";

const pressurePoints = {
  id: "pressure-points", category: "Pressure", needs: ["pressure"], minN: 10,
  title: "Pressure points",
  evaluate({ pressure: P }, match) {
    const out = [];
    if (P.withScore && P.skipped) {
      out.push({ note: `Pressure points: the score before ${P.skipped} of ${P.withScore} points is below ${pct(P.minConfidence)} confidence, so those points are skipped (${P.used} left).` });
    }
    if (!P.available) return out;
    let any = false;
    for (const [pid, p] of Object.entries(P.players)) {
      const a = kn(p.pressure), b = kn(p.normal);
      if (!(a.n >= this.minN && b.n >= this.minN)) continue;
      any = true;
      if (!separated(a, b)) continue;
      const good = a.k / a.n > b.k / b.n;
      out.push({
        polarity: good ? "strength" : "weakness", players: [pid],
        headline: `${name(match, pid)}'s pair won ${frac(a.k, a.n)} pressure points (game points, break points, deuce), vs ${pct(b.k / b.n)} of the other points.`,
        detail: good ? "They raise their level when it counts." : "Points slip away when it counts: keep the routine and play the percentage shot.",
        magnitude: Math.abs(a.k / a.n - b.k / b.n), confidence: 0.8 * clipsConfidence(match, p.pressure.allClips), n: Math.min(a.n, b.n),
        evidence: { a, b }, clips: p.pressure.allClips,
      });
    }
    if (!any) out.push({ note: `Pressure points: fewer than ${this.minN} reliable pressure points per player, so no finding is stated.` });
    return out;
  },
};

export default [pressurePoints];
