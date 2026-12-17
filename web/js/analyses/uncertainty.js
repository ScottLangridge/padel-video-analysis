// Uncertainty of a rate: its sample size, a 90% Wilson interval, and the share of the data behind
// it that is low-confidence. Pure, no DOM. comparison.js attaches one `unc` record per rate cell.
//
// "Low-confidence" depends on what the rate is built from (its basis):
//   shots    the player's rally shots (points only): shot confidence < 0.6, or the phantom score
//            (prov.phantom_score: P(no racket contact)) >= 0.5
//   serves   the player's serves, same rule
//   points   the points the player played: the winner is unsure (confidence.js isTentative)
//   bounces  the player's rally shots that bounced: the bounce event's confidence < 0.6
//   tracks   the player's play time without a tracked position (time shares have no N of
//            independent events, so no interval either)
import { shots as pointShots, rallies, playerPlaySamples, isNum } from "./util.js";
import { rallyLineup } from "./lineups.js";
import { isTentative } from "../confidence.js";
import { wilson } from "../insights/util.js";
import { settings } from "./settings.js";

/** z of a 90% two-sided interval. */
export const Z90 = 1.6449;
/** Below this N a rate is shown greyed: too few events to read anything into. */
export const SMALL_N = 10;
const LOW_SHOT_CONF = 0.6, PHANTOM = 0.5, LOW_BOUNCE_CONF = 0.6;

/** 90% Wilson interval of k in n: [lo, hi], or null when n is not a positive whole count. */
export function wilson90(k, n) {
  if (!(Number.isInteger(n) && n > 0 && Number.isInteger(k) && k >= 0 && k <= n)) return null;
  const w = wilson(k, n, Z90);
  return [w.lo, w.hi];
}

/** Is a shot low-confidence (unsure hit or a likely phantom)? */
export function lowShot(s) {
  const c = s?.confidence, ph = s?.prov?.phantom_score;
  return (isNum(c) && c < LOW_SHOT_CONF) || (isNum(ph) && ph >= PHANTOM);
}

function bounceConf(s) {
  const id = s?.bounce?.event_id;
  const e = id ? (s.events ?? []).find((x) => x.id === id) : null;
  return isNum(e?.confidence) ? e.confidence : isNum(s?.bounce?.confidence) ? s.bounce.confidence : null;
}

export const BASIS_LABELS = {
  shots: "of their shots have an unsure hit (confidence < 0.6 or a likely phantom)",
  serves: "of their serves have an unsure hit (confidence < 0.6 or a likely phantom)",
  points: "of the points they played have an unsure winner",
  bounces: "of their landed shots have an unsure bounce (confidence < 0.6)",
  tracks: "of their play time has no tracked position",
};

/**
 * Share of the data behind a rate that is low-confidence, for a set of players on a match (or a
 * line-up slice): { low (0..1 | null), n (items or seconds looked at), basis }.
 */
export function lowShare(match, pids, basis) {
  const who = new Set(pids);
  let n = 0, k = 0;
  if (basis === "shots" || basis === "serves" || basis === "bounces") {
    for (const s of pointShots(match)) {
      if (!who.has(s.player)) continue;
      if ((basis === "serves") !== (s.type === "serve")) continue;
      if (basis === "bounces") {
        if (!s.bounce) continue;
        const c = bounceConf(s);
        n++; if (c == null || c < LOW_BOUNCE_CONF) k++;
      } else { n++; if (lowShot(s)) k++; }
    }
  } else if (basis === "points") {
    for (const r of rallies(match)) {
      const lu = rallyLineup(match, r);
      if (![...lu.A, ...lu.B].some((p) => who.has(p))) continue;
      n++; if (isTentative(r)) k++;
    }
  } else if (basis === "tracks") {
    const s = settings();
    let have = 0, want = 0, secs = 0;
    for (const pid of who) {
      const d = playerPlaySamples(match, pid, s);
      if (!d) continue;
      for (const w of d.windows) {
        if (!isNum(w.t0) || !isNum(w.t1) || w.t1 <= w.t0) continue;
        want += (w.t1 - w.t0) * d.rate + 1;
        secs += w.t1 - w.t0;
        have += w.samples.length;
      }
    }
    if (!(want > 0)) return { low: null, n: 0, basis };
    return { low: Math.max(0, Math.min(1, 1 - have / want)), n: secs, basis };
  } else return { low: null, n: 0, basis };
  return { low: n ? k / n : null, n, basis };
}

/**
 * The uncertainty record of one rate cell {v, num, den}: { n, ci: [lo, hi] | null, small, low,
 * basis }. `low` comes from lowShare (pass it in; it is per player / pair, not per cell).
 */
export function cellUncertainty(st, low) {
  if (!st || !isNum(st.v)) return null;
  const whole = Number.isInteger(st.num) && Number.isInteger(st.den);
  const n = isNum(st.den) ? st.den : null;
  return {
    n, counted: whole,
    ci: whole ? wilson90(st.num, st.den) : null,
    small: whole && n < SMALL_N,
    low: low?.low ?? null, basis: low?.basis ?? null,
  };
}
