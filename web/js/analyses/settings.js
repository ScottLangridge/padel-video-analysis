// Tunable thresholds for the analysis plugins.
//
// Defaults live here. To change them without touching this file, export an
// `ANALYSIS` object from web/js/config.js (it is deep-merged over these), or
// pass `opts` as the second argument of any `compute(match, opts)`.
// Zone boundaries and court geometry are NOT duplicated here: they come from
// config.js (`ZONES`, `COURT`) so there is one place to change them.

import * as CFG from "../config.js";

export const DEFAULTS = {
  // Tracks: only samples inside `play` segments count (rallies, not dead time).
  tracks: {
    group: "players",
    maxSpeed: 8.0,          // m/s; a step faster than this is a tracking jump, not running
    maxGap: 1.0,            // s; never join two valid samples further apart than this
    minConf: 0,             // ignore samples with conf below this (if a conf column exists)
  },
  heatmap: { cell: 0.5 },   // metres per heatmap bin
  // Serve direction, by the bounce's distance from the centre line |x| (box is 0..5 m wide).
  serve: {
    tMax: 1.67,             // |x| < tMax            -> "T"
    wideMin: 3.33,          // |x| >= wideMin         -> "wide", otherwise "body"
    deepFrac: 0.5,          // bounce deeper than this fraction of the box length (from the net) -> "deep"
  },
  // Unforced-error proxy: a rally-ending error whose incoming ball was not an
  // attacking shot and arrived after at least `minTime` seconds.
  unforced: {
    attackingTypes: ["smash", "vibora", "bandeja"],
    minTime: 1.0,
  },
  rally: {
    shotBins: [[0, 2], [3, 4], [5, 6], [7, 9], [10, Infinity]],      // inclusive shot-count buckets (a double fault is 0 shots)
    secondBins: [[0, 5], [5, 10], [10, 15], [15, 20], [20, Infinity]], // [lo, hi) seconds
    longestN: 10,
  },
  // Pair formations: samples in the first `settle` s after the serve are left out of the
  // formation shares (server and returner pass through no-man's land on every point).
  formation: { settle: 1.5 },
  clip: { pre: 1.5, post: 1.0 },   // seconds of video around a shot when it is played as a clip
  // Movement intensity (movement.js). Speeds come from raw 5 Hz positions: a median-of-3 filter
  // per axis, runs split at gaps, tracking jumps (> jumpDelta m in one step) and isolated jump
  // steps, then the displacement over `lag` samples (0.4 s at 5 Hz). Top speed is the median of
  // the player's `topN` fastest per-rally peaks (at least `minRallies` rallies); a sprint is
  // >= sprintSpeed m/s for >= sprintMin s. docs/ANALYSES.md "Top speed".
  movement: { lag: 2, topN: 5, minRallies: 10, jumpDelta: 3.0, sprintSpeed: 3.0, sprintMin: 0.6 },
  // Net-gaining after lobs (netgain.js). window: seconds after the lob; advance: metres the
  // lobber must move toward the net to count as following the lob in (the lobbers' median start
  // is ~8 m from the net, so "reaching the net zone" in 2.5 s almost never happens and would not
  // separate players); a rally shot whose ball rises above lobHeight m within flightMax s is a lob.
  netGain: { window: 2.5, step: 0.2, advance: 2.0, lobHeight: 4.0, flightMax: 1.6, excludeTypes: ["serve", "smash"] },
  // Reaction and recovery (reaction.js).
  reaction: {
    speed: 1.2,          // m/s: "moving"
    window: 1.5,         // s after the hit at most (or until the next hit)
    minWindow: 0.6,      // s: shorter windows (a volley exchange) cannot be judged
    firstStep: 0.4,      // s of movement judged for direction
    minStep: 0.2,        // m: smaller first steps have no direction
    minTarget: 1.0,      // m: a target closer than this gives no direction
    sideX: 2.5,          // m: centre of a side (court half-width / 2)
    lateralTol: 1.5,     // m from the side centre
    clipPre: 1.5, clipPost: 2.0,
  },
  // Partner coordination (coordination.js): middle gap >= gapMin m (runs >= minRun s), movement
  // over `lag` samples, a move up/back >= moveMin m followed by the partner >= followMin m.
  coordination: { gapMin: 6.0, lag: 5, minRun: 1.0, moveMin: 1.0, followMin: 0.5 },
};

function deepMerge(a, b) {
  if (!b || typeof b !== "object" || Array.isArray(b)) return b ?? a;
  const out = { ...a };
  for (const [k, v] of Object.entries(b)) {
    out[k] = v && typeof v === "object" && !Array.isArray(v) ? deepMerge(a?.[k] ?? {}, v) : v;
  }
  return out;
}

/** Effective settings: DEFAULTS <- config.js ANALYSIS <- opts. Includes ZONES and COURT. */
export function settings(opts = {}) {
  const s = deepMerge(deepMerge(DEFAULTS, CFG.ANALYSIS ?? {}), opts ?? {});
  s.zones = opts?.zones ?? CFG.ZONES;
  s.court = CFG.COURT;
  return s;
}
