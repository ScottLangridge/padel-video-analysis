// Reaction rules (analyses/reaction.js): each player against the other three pooled.
//   reaction-delay  time to get moving after an opponent's hit (permutation test of the delays)
//   first-step      first steps towards where the ball went (Fisher)
//   recovery        in a good position when the opponents hit back after one's own shot (Fisher)
import { name, pct, frac, vsOthers, uniqClips } from "../util.js";
import { permutationTest, seedOf } from "../../analyses/common/stats.js";

const TRACK_NOTE = "From 5 Hz player tracks: movement onsets are interpolated to about ±0.1 s, and the delay includes the time to accelerate to 1.2 m/s.";
const mean = (a) => a.reduce((x, y) => x + y, 0) / a.length;
const med = (a) => { const v = [...a].sort((x, y) => x - y); const m = v.length >> 1; return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2; };

const reactionDelay = {
  id: "reaction-delay", category: "Movement & stamina", needs: ["reaction"],
  title: "Getting moving after the opponents' hit",
  evaluate({ reaction: R }, match, cfg) {
    if (!R.available) return [{ note: "Reaction: no player tracks, so reaction findings are skipped." }];
    const ids = Object.keys(R.players);
    const out = [];
    for (const pid of ids) {
      const mine = R.players[pid].delays ?? [];
      const others = ids.filter((q) => q !== pid).flatMap((q) => R.players[q].delays ?? []);
      if (!(mine.length >= cfg.minN && others.length >= cfg.minN)) continue;
      const test = permutationTest(others, mine, { iters: cfg.permutations, seed: seedOf(`reaction|${pid}`) });
      const faster = mean(mine) < mean(others);
      // Clips: their slowest starts (weakness) or their quickest (strength).
      const order = (R.players[pid].delayClips ?? []).map((c, i) => [mine[i], c]).sort((a, b) => (faster ? a[0] - b[0] : b[0] - a[0]));
      out.push({
        polarity: faster ? "strength" : "weakness", players: [pid], key: `reaction-delay|${pid}`,
        headline: `${name(match, pid)} got moving ${med(mine).toFixed(2)} s after the opponents' hit (median of ${mine.length}), vs ${med(others).toFixed(2)} s for the other players.`,
        detail: `${faster ? "A quick start buys time for the next shot." : "A late start means arriving late at the ball: watch the split step as the opponent hits."} Mean ${mean(mine).toFixed(2)} s vs ${mean(others).toFixed(2)} s. Clips: their ${faster ? "quickest" : "slowest"} starts.`,
        magnitude: Math.min(1, Math.abs(mean(mine) - mean(others)) * 3), confidence: 0.6, n: Math.min(mine.length, others.length),
        evidence: { p: test.p, test: "permutation over opponent hits" }, clips: uniqClips(order.slice(0, 12).map((x) => x[1])), dataNote: TRACK_NOTE,
      });
    }
    return out;
  },
};

/** A Fisher rule over one pct stat of reaction.players. */
function rateRule({ id, title, key, good, describe, detail }) {
  return {
    id, category: "Movement & stamina", needs: ["reaction"], title,
    evaluate({ reaction: R }, match, cfg) {
      if (!R.available) return [];
      const stats = Object.fromEntries(Object.entries(R.players).map(([p, x]) => [p, x[key]]));
      return vsOthers(stats).filter((x) => x.a.n >= cfg.minN && x.b.n >= cfg.minN).map((x) => {
        const higher = x.a.k / x.a.n > x.b.k / x.b.n;
        return {
          polarity: higher === good ? "strength" : "weakness", players: [x.pid], key: `${id}|${x.pid}`,
          headline: `${name(match, x.pid)} ${describe} ${frac(x.a.k, x.a.n)}, vs ${pct(x.b.k / x.b.n)} for the other players.`,
          detail, magnitude: Math.min(1, Math.abs(x.a.k / x.a.n - x.b.k / x.b.n) * 2), confidence: 0.6, n: Math.min(x.a.n, x.b.n),
          evidence: { a: x.a, b: x.b }, clips: x.st?.clips ?? [], dataNote: TRACK_NOTE,
        };
      });
    },
  };
}

const firstStep = rateRule({
  id: "first-step", title: "First step towards the ball", key: "firstStep", good: true,
  describe: "moved towards where the ball went (its bounce, else the next contact) with the first step in",
  detail: "Direction of the first 0.4 s of movement after the opponents' hit, against the line to where the ball went next. Clips: the steps that went the wrong way.",
});

const recovery = rateRule({
  id: "recovery", title: "Recovery after one's own shot", key: "recovered", good: true,
  describe: "was back in a good position (not in no-man's land, near the centre of their side) when the opponents hit back in",
  detail: "Position when the opponents played the ball back after this player's shot. No-man's land (4.5–7 m from the net) counts as out of position, so a player who stays at the back scores well here and one who plays around the service line does not. Clips: the times they were caught out of position.",
});

export default [reactionDelay, firstStep, recovery];
