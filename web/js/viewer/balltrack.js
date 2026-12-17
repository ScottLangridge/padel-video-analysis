// Does a rally have ball tracking? Ball data may cover only part of a match (the tracker
// runs on rally windows), so overlays and panels ask per rally and say so when it is missing.
import { trackSamples } from "../model.js";

const cache = new WeakMap();   // rally -> boolean

/** True when the ball track has at least a few detections inside the rally window. */
export function hasBallTrack(match, rally, minSamples = 3) {
  if (!rally) return false;
  if (cache.has(rally)) return cache.get(rally);
  let n = 0;
  const g = match?.tracks?.ball;
  if (g?.spans?.some((sp) => sp.t1 >= rally.start_t && sp.t0 <= rally.end_t)) {
    for (const s of trackSamples(match, "ball", "ball", rally.start_t, rally.end_t)) {
      if (Number.isFinite(s.u) || Number.isFinite(s.x)) { if (++n >= minSamples) break; }
    }
  }
  const ok = n >= minSamples;
  cache.set(rally, ok);
  return ok;
}

/** Share of rallies with a ball track (for a summary line), 0..1, or null without rallies. */
export function ballCoverage(match) {
  const rs = match?.rallies ?? [];
  return rs.length ? rs.filter((r) => hasBallTrack(match, r)).length / rs.length : null;
}
