// Stamina trends between the first and the last set.
//   stamina-movement: running speed (metres per second of rally play, so shorter rallies do
//     not read as tiredness) relative to the other players in the same rally (so a slower set
//     for everyone does not either): a permutation test of that ratio, first set against last.
//   stamina-errors: point-ending errors per rally shot, first set against last (Fisher),
//     worded descriptively and with the partner change when partners rotated.
import { setOf, rotates, rallyLineup } from "../../analyses/lineups.js";
import { rallies, shots } from "../../analyses/util.js";
import { nameOrId, pct, num1, frac, clipsConfidence, CLIP_BLEND, blendConfidence, bothBig, versus } from "../util.js";
import { rate, permutationTest, seedOf } from "../../analyses/common/stats.js";

/** First and last set numbers among the points, or null. */
function firstLast(match) {
  const sets = [...new Set(rallies(match).map(setOf).filter((s) => s != null))].sort((a, b) => a - b);
  return sets.length >= 2 ? [sets[0], sets[sets.length - 1]] : null;
}

/** The partner of pid in the rallies of set s ([] if none / mixed). */
function partnersIn(match, pid, s) {
  const out = new Set();
  for (const r of rallies(match)) {
    if (setOf(r) !== s) continue;
    const lu = rallyLineup(match, r);
    for (const t of ["A", "B"]) if (lu[t].includes(pid)) for (const q of lu[t]) if (q !== pid) out.add(q);
  }
  return [...out];
}

const staminaMovement = {
  id: "stamina-movement", category: "Movement & stamina", needs: ["movement"],
  title: "Running: first set against last set",
  evaluate({ movement: M }, match, cfg) {
    if (!M.available) return [{ note: "Movement: no player tracks, so stamina findings are skipped." }];
    const fl = firstLast(match);
    if (!fl) return [];
    const setOfRally = new Map(rallies(match).map((r) => [r.id, setOf(r)]));
    // Speed per rally and player: metres per second of tracked play in that rally.
    const speed = new Map();   // rally_id -> Map(pid -> m/s)
    for (const [pid, p] of Object.entries(M.players)) {
      for (const x of p.rallies ?? []) {
        if (!(x.secs >= 2)) continue;
        if (!speed.has(x.rally_id)) speed.set(x.rally_id, new Map());
        speed.get(x.rally_id).set(pid, x.distance / x.secs);
      }
    }
    const out = [];
    for (const pid of Object.keys(M.players)) {
      const rel = { [fl[0]]: [], [fl[1]]: [] }, own = { [fl[0]]: [], [fl[1]]: [] }, oth = { [fl[0]]: [], [fl[1]]: [] };
      for (const [rid, m] of speed) {
        const s = setOfRally.get(rid);
        if (!(s in rel) || !m.has(pid)) continue;
        const others = [...m].filter(([q]) => q !== pid).map(([, v]) => v);
        if (!others.length) continue;
        const o = others.reduce((a, b) => a + b, 0) / others.length;
        if (!(o > 0)) continue;
        rel[s].push(m.get(pid) / o); own[s].push(m.get(pid)); oth[s].push(o);
      }
      const n = Math.min(rel[fl[0]].length, rel[fl[1]].length);
      if (!(n >= cfg.minN)) continue;
      const avg = (a) => a.reduce((x, y) => x + y, 0) / a.length;
      const test = permutationTest(rel[fl[0]], rel[fl[1]], { iters: cfg.permutations, seed: seedOf(`stamina|${pid}`) });
      const r0 = avg(rel[fl[0]]), r1 = avg(rel[fl[1]]);
      const down = r1 < r0;
      const change = (a, b) => `${num1(avg(a))} → ${num1(avg(b))} m/s`;
      const p0 = partnersIn(match, pid, fl[0]), p1 = partnersIn(match, pid, fl[1]);
      const changed = rotates(match) && p0.join() !== p1.join();
      const rot = changed ? ` Their partner changed (${p0.map((q) => nameOrId(match, q)).join(", ") || "?"} → ${p1.map((q) => nameOrId(match, q)).join(", ") || "?"}), and with it their side and role, which explains part of it.` : "";
      const sp = M.players[pid].bySet ?? {};
      const top = sp[fl[0]]?.topSpeed?.v && sp[fl[1]]?.topSpeed?.v ? ` Top speed (median of the 5 fastest rally peaks) ${num1(sp[fl[0]].topSpeed.v)} → ${num1(sp[fl[1]].topSpeed.v)} m/s.` : "";
      out.push({
        polarity: changed ? "info" : down ? "weakness" : "strength", players: [pid],
        headline: `${nameOrId(match, pid)} covered ${pct(r1)} of the other players' running pace in set ${fl[1]}, ${down ? "down" : "up"} from ${pct(r0)} in set ${fl[0]}.`,
        detail: `Metres per second of rally play, compared with the other players in the same rallies (${n}+ rallies per set): ${nameOrId(match, pid)} ${change(own[fl[0]], own[fl[1]])}, the others ${change(oth[fl[0]], oth[fl[1]])}.${top}${rot}`,
        magnitude: Math.min(1, Math.abs(r1 - r0) * 1.5), confidence: changed ? 0.6 : 0.8, n,
        evidence: { p: test.p, test: "permutation over rallies" },
        clips: ((down ? sp[fl[0]] : sp[fl[1]])?.sprints?.clips ?? []),
      });
    }
    return out;
  },
};

const staminaErrors = {
  id: "stamina-errors", category: "Movement & stamina", needs: ["error-map"],
  title: "Error rate: first set against last set",
  evaluate({ "error-map": E }, match, cfg) {
    const fl = firstLast(match);
    if (!fl) return [];
    const [s0, s1] = fl;
    const rallySet = new Map(rallies(match).map((r) => [r.id, setOf(r)]));
    const out = [];
    for (const pid of Object.keys(E.players)) {
      const nShots = (s) => shots(match).filter((x) => x.player === pid && x.type !== "serve" && rallySet.get(x.rally_id) === s).length;
      const errs = (s) => E.errors.filter((e) => e.player === pid && rallySet.get(e.rally_id) === s);
      const a = { k: errs(s0).length, n: nShots(s0) }, b = { k: errs(s1).length, n: nShots(s1) };
      if (!bothBig(a, b, cfg.minN)) continue;
      const worse = rate(b) > rate(a);
      const clips = errs(worse ? s1 : s0).map((e) => e.clip).filter(Boolean);
      const p0 = partnersIn(match, pid, s0), p1 = partnersIn(match, pid, s1);
      const changed = rotates(match) && p0.join() !== p1.join();
      out.push({
        polarity: changed ? "info" : worse ? "weakness" : "strength", players: [pid],
        headline: `${nameOrId(match, pid)}'s point-ending errors: ${frac(a.k, a.n)} of rally shots in set ${s0}, ${frac(b.k, b.n)} in set ${s1}.`,
        detail: `${changed ? `The partner changed between those sets (${p0.map((q) => nameOrId(match, q)).join(", ")} → ${p1.map((q) => nameOrId(match, q)).join(", ")}), and with it the side and the opponents, so this is not only fatigue or focus. ` : ""}Clips: the errors in set ${worse ? s1 : s0}.`,
        magnitude: Math.min(1, Math.abs(rate(b) - rate(a)) * 3), confidence: blendConfidence(CLIP_BLEND.errors, clipsConfidence(match, clips)),
        ...versus(a, b), clips,
      });
    }
    return out;
  },
};

export default [staminaMovement, staminaErrors];
