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
