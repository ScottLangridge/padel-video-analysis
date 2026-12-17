// The ball in image space, as the Viewer's overlay draws it (pure): the trail of the last second
// of image-track samples, and the marker at the playhead. ballpath.js is the court-space side
// ("when a ball is drawn at all": ballWindow).
import { trackSamples } from "./model.js";
import { isConfident, ballWindow } from "./ballpath.js";

// Keep gaps explicit. sampleTrack fills a missing endpoint from its neighbour,
// which would freeze the ball or interpolate between unrelated trajectories.
export function ballTrail(match, t, start) {
  const step = 1 / match.tracks?.ball?.rate_hz;
  const pts = [];
  if (!Number.isFinite(step)) return pts;
  const eps = 1e-7;
  let prev;
  for (const s of trackSamples(match, "ball", "ball", Math.max(t - 1, start) - eps, t + step + eps)) {
    if (!Number.isFinite(s.u) || !Number.isFinite(s.v)) { prev = null; continue; }
    const run = s.image_run ?? s.flight;
    const join = !!prev && s.t - prev.t <= step + eps && run === prev.run;
    const pt = { t: s.t, u: s.u, v: s.v, conf: s.image_conf ?? s.conf, run, join };
    if (s.t > t + eps) {
      if (join && prev.t < t - eps) {
        const w = (t - prev.t) / (s.t - prev.t);
        pts.push({ ...pt, t, u: prev.u + (s.u - prev.u) * w, v: prev.v + (s.v - prev.v) * w,
                   conf: Math.min(prev.conf ?? 1, pt.conf ?? 1) });
      }
      break;
    }
    pts.push(pt);
    prev = pt;
  }
  return pts;
}

/** Is a trail point a sighting (conf >= 0.5, ballpath.js)? Below that it is an estimate. */
export const trailSeen = (s) => isConfident({ conf: Number.isFinite(s.conf) ? s.conf : null });

/** The marker for trail points `pts` at time t: the last point when it lies at t, else null. */
export function trailMarker(pts, t) {
  const cur = pts[pts.length - 1];
  return cur && Math.abs(t - cur.t) < 1e-7 ? cur : null;
}

/**
 * Where the overlay draws the ball at t: { u, v, t, conf, run, join, seen } (source px), or null
 * (outside play, no sample, or a gap at t). The overlay's trail layer uses the same rule.
 */
export function ballMarker(match, t) {
  const win = ballWindow(match, t);
  if (!win) return null;
  const cur = trailMarker(ballTrail(match, t, win.t0), t);
  return cur ? { ...cur, seen: trailSeen(cur) } : null;
}
