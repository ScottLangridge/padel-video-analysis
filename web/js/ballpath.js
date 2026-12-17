// Ball path helpers (pure; no DOM). Shared by the Rally Replay and Shot Explorer views.
//
// The ball track (SCHEMA §10, docs/BALL.md) is 25 Hz court x, y, z with a `conf` per sample and,
// from the v2 tracker, a `flight` index (one flight = one racket hit to the next). A sample with
// conf >= CONFIDENT is a detection or lies within a few frames of one; a lower conf is physics
// filling (a lob above the frame, an occlusion, the far end of a flight). Views draw the two
// kinds differently, so a reader can tell what was seen from what was inferred.

import { trackSamples, sampleTrack, upperBound } from "./model.js";

/** docs/BALL.md: "Use conf >= 0.5 for decisions". */
export const CONFIDENT = 0.5;

/** Seconds the ball stays on screen after a rally's end_t (the point's last bounce / roll). */
export const BALL_POST_ROLL = 1.0;

const fin = Number.isFinite;

/**
 * The one rule for when a ball is drawn (video overlay, minimap, rally replay): only inside a
 * rally's play window, [start_t, end_t + BALL_POST_ROLL]. Between rallies the track still has
 * the ball being fed or picked up, which is not play. Returns {rally, t0, t1} or null.
 */
export function ballWindow(match, t) {
  const rs = match?.index?.ralliesSorted;
  if (!rs?.length || !fin(t)) return null;
  // Rallies are ordered and do not overlap: only the last one starting at or before t can hold t.
  const r = rs[upperBound(match.index.rallyStartT, t) - 1];
  return r && t <= r.end_t + BALL_POST_ROLL ? { rally: r, t0: r.start_t, t1: r.end_t + BALL_POST_ROLL } : null;
}

/** ballWindow for a known rally: is t inside its ball window? */
export const inBallWindow = (rally, t) => !!rally && t >= rally.start_t && t <= rally.end_t + BALL_POST_ROLL;

/**
 * Ball samples with a court position in [t0, t1], oldest first:
 * [{t, x, y, z, conf, flight}] where z is null when the track has no height and flight is null
 * without a flight column. conf is null when unknown (treated as not confident).
 */
export function ballSamples(match, t0, t1) {
  const out = [];
  for (const s of trackSamples(match, "ball", "ball", t0, t1)) {
    if (!fin(s.x) || !fin(s.y)) continue;
    out.push({ t: s.t, x: s.x, y: s.y, z: fin(s.z) ? s.z : null, conf: fin(s.conf) ? s.conf : null,
               flight: fin(s.flight) ? s.flight : null });
  }
  return out;
}

/** Seen by the tracker? A sample without a conf (a detector-only track, no physics fill) counts
 *  as seen; views that can, say "confidence unknown" for it. */
export const isConfident = (s) => s != null && (s.conf == null || s.conf >= CONFIDENT);

/**
 * Split samples into continuous runs: a new run starts after a time gap (missing samples) or
 * where the flight index changes (the path of each flight is fitted on its own, so two flights
 * meet with a small jump at the hit).
 */
export function ballRuns(samples, { maxGap = 0.1 } = {}) {
  const runs = [];
  let cur = [];
  for (const s of samples) {
    const prev = cur[cur.length - 1];
    if (prev && (s.t - prev.t > maxGap || (s.flight !== prev.flight && s.flight != null && prev.flight != null))) {
      if (cur.length) runs.push(cur);
      cur = [];
    }
    cur.push(s);
  }
  if (cur.length) runs.push(cur);
  return runs;
}

/**
 * Split one run into pieces of the same confidence class: [{confident, pts}]. Neighbouring
 * pieces share their boundary sample so the drawn line has no holes.
 */
export function confidencePieces(run) {
  const out = [];
  for (let i = 0; i < run.length; i++) {
    const c = isConfident(run[i]);
    const last = out[out.length - 1];
    if (!last || last.confident !== c) {
      const piece = { confident: c, pts: last ? [last.pts[last.pts.length - 1]] : [] };
      out.push(piece);
    }
    out[out.length - 1].pts.push(run[i]);
  }
  return out.filter((p) => p.pts.length > 1 || out.length === 1);
}

/** The ball at time t, interpolated between the two 25 Hz samples around it, or null where the
 *  track has no position. */
export function ballAt(match, t) {
  const s = sampleTrack(match, "ball", "ball", t);
  if (!s || !fin(s.x) || !fin(s.y)) return null;
  return { x: s.x, y: s.y, z: fin(s.z) ? s.z : null, conf: fin(s.conf) ? s.conf : null };
}

/**
 * Where a path first crosses the net plane (y = 0): {t, x, z, conf} interpolated between the two
 * samples around the crossing, or null. conf is the lower of the two samples.
 */
export function netCrossing(samples) {
  for (let i = 1; i < samples.length; i++) {
    const a = samples[i - 1], b = samples[i];
    if ((a.y < 0) === (b.y < 0) || a.y === b.y) continue;
    const w = a.y / (a.y - b.y);
    const lerp = (p, q) => (p == null || q == null ? null : p + (q - p) * w);
    return { t: lerp(a.t, b.t), x: lerp(a.x, b.x), z: lerp(a.z, b.z),
             conf: a.conf == null || b.conf == null ? null : Math.min(a.conf, b.conf) };
  }
  return null;
}

/**
 * The flight of a shot: the ball samples from its hit to the next hit (`tEnd`). With a flight
 * column, only the flight that starts at this hit is kept (the tracker refines hit times, so a
 * window on the stored times would catch the tail of the previous flight). Returns [] without
 * a track.
 */
export function shotFlight(match, tHit, tEnd, samples = null) {
  if (!fin(tHit)) return [];
  const end = fin(tEnd) && tEnd > tHit ? tEnd : tHit + 3;
  // `samples`: ballSamples of a window covering this one (e.g. the whole rally), to avoid
  // re-reading the track for every shot.
  const win = samples ? samples.filter((s) => s.t >= tHit - 0.5 && s.t <= end + 0.5) : ballSamples(match, tHit - 0.5, end + 0.5);
  if (!win.length) return [];
  if (win.every((s) => s.flight == null)) return win.filter((s) => s.t >= tHit && s.t <= end);
  // The tracker refines hit times by up to ±0.5 s, so take the flight that starts nearest the
  // stored hit, among flights that go on at least 0.2 s past it (not the incoming ball).
  const span = new Map();
  for (const s of win) {
    if (s.flight == null) continue;
    const f = span.get(s.flight);
    if (!f) span.set(s.flight, { first: s.t, last: s.t }); else f.last = s.t;
  }
  let flight = null, best = Infinity;
  for (const [id, f] of span) {
    if (f.last < tHit + 0.2) continue;
    const d = Math.abs(f.first - tHit);
    if (d < best) { best = d; flight = id; }
  }
  if (flight == null || best > 0.6) return win.filter((s) => s.t >= tHit && s.t <= end);
  return win.filter((s) => s.flight === flight);
}
