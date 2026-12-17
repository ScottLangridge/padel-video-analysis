// Stamina trends: running and error rate in the first set against the last set.
import { setOf, rotates } from "../../analyses/lineups.js";
import { name, pct, num1, frac, separated, clipsConfidence } from "../util.js";

/** First and last set keys present in a {set: ...} map, or null. */
function firstLast(bySet) {
  const keys = Object.keys(bySet ?? {}).map(Number).filter(Number.isFinite).sort((a, b) => a - b);
  return keys.length >= 2 ? [keys[0], keys[keys.length - 1]] : null;
}

const staminaMovement = {
  id: "stamina-movement", category: "Movement & stamina", needs: ["movement"], minN: 20,
  title: "Running: first set against last set",
  evaluate({ movement: M }, match) {
    if (!M.available) return [{ note: "Movement: no player tracks, so stamina findings are skipped." }];
    const out = [];
    for (const [pid, p] of Object.entries(M.players)) {
      const fl = firstLast(p.bySet);
      if (!fl) continue;
      const [f, l] = fl.map((k) => p.bySet[k]);
      const n = Math.min(f.rallies.v, l.rallies.v);
      if (!(n >= this.minN) || !(f.perRally.v > 0) || !(l.perRally.v > 0)) continue;
      const rel = (l.perRally.v - f.perRally.v) / f.perRally.v;
      if (Math.abs(rel) < 0.15) continue;
      const sp = f.topSpeed.v && l.topSpeed.v ? ` Top speed (median of the 5 fastest rally peaks) ${num1(f.topSpeed.v)} → ${num1(l.topSpeed.v)} m/s; sprints per point ${num1(f.sprintsPerRally.v)} → ${num1(l.sprintsPerRally.v)}.` : "";
      const rot = rotates(match) ? " Partners and roles changed between sets, which explains part of it." : "";
      out.push({
        polarity: rel < 0 ? "weakness" : "strength", players: [pid],
        headline: `${name(match, pid)} ran ${num1(l.perRally.v)} m per point in set ${fl[1]}, ${rel < 0 ? "down" : "up"} from ${num1(f.perRally.v)} m in set ${fl[0]} (${rel < 0 ? "−" : "+"}${pct(Math.abs(rel))}).`,
        detail: `Distance per point from the player tracks.${sp}${rot}`,
        magnitude: Math.min(1, Math.abs(rel) * 1.5), confidence: rotates(match) ? 0.6 : 0.8, n,
        clips: (rel < 0 ? f : l).sprints.clips ?? [],
      });
    }
    return out;
  },
};

const staminaErrors = {
  id: "stamina-errors", category: "Movement & stamina", needs: ["error-map"], minN: 30,
  title: "Error rate: first set against last set",
  evaluate({ "error-map": E }, match) {
    const rallySet = new Map((match?.rallies ?? []).map((r) => [r.id, setOf(r)]));
    const sets = [...new Set([...rallySet.values()].filter((s) => s != null))].sort((a, b) => a - b);
    if (sets.length < 2) return [];
    const [s0, s1] = [sets[0], sets[sets.length - 1]];
    const out = [];
    for (const pid of Object.keys(E.players)) {
      const shots = (s) => (match.shots ?? []).filter((x) => x.player === pid && x.type !== "serve" && rallySet.get(x.rally_id) === s).length;
      const errs = (s) => E.errors.filter((e) => e.player === pid && rallySet.get(e.rally_id) === s);
      const a = { k: errs(s0).length, n: shots(s0) }, b = { k: errs(s1).length, n: shots(s1) };
      if (!(a.n >= this.minN && b.n >= this.minN) || !separated(a, b)) continue;
      const worse = b.k / b.n > a.k / a.n;
      const clips = errs(worse ? s1 : s0).map((e) => e.clip).filter(Boolean);
      out.push({
        polarity: worse ? "weakness" : "strength", players: [pid],
        headline: `${name(match, pid)}'s error rate went ${worse ? "up" : "down"} from ${frac(a.k, a.n)} of shots in set ${s0} to ${frac(b.k, b.n)} in set ${s1}.`,
        detail: worse ? "Fatigue or focus late in the match: shorter points need fresher legs." : "They tightened up as the match went on.",
        magnitude: Math.min(1, Math.abs(b.k / b.n - a.k / a.n) * 3), confidence: 0.75 * clipsConfidence(match, clips) + 0.2,
        n: Math.min(a.n, b.n), evidence: { a, b }, clips,
      });
    }
    return out;
  },
};

export default [staminaMovement, staminaErrors];
