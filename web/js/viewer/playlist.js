// Pure playlist logic: which time ranges get played.
//
// A playlist is a sorted list of non-overlapping clips: [{t0, t1, rallyIds: [...]}].
// Three sources build one:
//   condensed mode  -> the play windows of the rallies that pass the filters, padded
//   raw mode        -> null (play everything, no skipping)
//   a view          -> ctx.player.playlist(rallyIds | segments) (custom, overrides both)

import { PLAYBACK } from "../config.js";
import { isTentative, isCorrected } from "../confidence.js";

/** Does a rally pass the filter bar? filters: {winner, server, endReason, minShots, confidence}
 *  confidence: "all" | "unsure" (winner uncertain, confidence.js isTentative) | "checked" (corrected by hand) */
export function rallyPasses(rally, f) {
  if (!f) return true;
  if (f.winner && f.winner !== "all") {
    if (f.winner === "none" ? rally.winner_team != null : rally.winner_team !== f.winner) return false;
  }
  if (f.server && f.server !== "all" && rally.server !== f.server) return false;
  if (f.endReason && f.endReason !== "all" && rally.end_reason !== f.endReason) return false;
  if (f.minShots && rallyLength(rally) < f.minShots) return false;
  if (f.confidence === "unsure" && !isTentative(rally)) return false;
  if (f.confidence === "checked" && !isCorrected(rally)) return false;
  return true;
}

/** Rally length in shots as the Rallies view counts it: no faulted or let serves
 *  (model.js hydrates rally_length; n_shots counts every shot). */
export const rallyLength = (rally) => rally.rally_length ?? rally.n_shots ?? 0;

export function filtersActive(f) {
  return Boolean(f) && (f.winner !== "all" || f.server !== "all" || f.endReason !== "all" || f.minShots > 0 ||
    (f.confidence ?? "all") !== "all");
}

/**
 * Padded, merged clips for a set of rallies.
 * @param {object[]} rallies  rally records (any order)
 * @param {object} opts {padBefore, padAfter, mergeGapBelow, duration}
 */
export function clipsForRallies(rallies, opts = {}) {
  const { padBefore = PLAYBACK.padBefore, padAfter = PLAYBACK.padAfter,
          mergeGapBelow = PLAYBACK.mergeGapBelow, duration = Infinity } = opts;
  const raw = rallies
    .map((r) => ({ t0: Math.max(0, r.start_t - padBefore), t1: Math.min(duration, r.end_t + padAfter), rallyIds: [r.id] }))
    .sort((a, b) => a.t0 - b.t0);
  return mergeClips(raw, mergeGapBelow);
}

/** Clips from arbitrary segments [{t0, t1, rally_id?}] (e.g. "every serve by P1, ±2 s"). */
export function clipsForSegments(segments, { mergeGapBelow = 0, duration = Infinity } = {}) {
  const raw = segments
    .filter((s) => Number.isFinite(s.t0) && Number.isFinite(s.t1) && s.t1 > s.t0)
    .map((s) => ({ t0: Math.max(0, s.t0), t1: Math.min(duration, s.t1),
                   rallyIds: s.rally_id ? [s.rally_id] : s.rallyIds ?? [] }))
    .sort((a, b) => a.t0 - b.t0);
  return mergeClips(raw, mergeGapBelow);
}

function mergeClips(clips, gap) {
  const out = [];
  for (const c of clips) {
    const last = out[out.length - 1];
    if (last && c.t0 - last.t1 < gap) {
      last.t1 = Math.max(last.t1, c.t1);
      for (const id of c.rallyIds) if (!last.rallyIds.includes(id)) last.rallyIds.push(id);
    } else out.push({ ...c, rallyIds: [...c.rallyIds] });
  }
  return out;
}

/** Index of the clip containing t, or -1. */
export function clipIndexAt(clips, t) {
  let lo = 0, hi = clips.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (t < clips[mid].t0) hi = mid - 1;
    else if (t >= clips[mid].t1) lo = mid + 1;
    else return mid;
  }
  return -1;
}

/** First clip starting after t (or containing t if `inclusive`), or null. */
export function nextClip(clips, t) {
  for (const c of clips) if (c.t0 > t + 1e-3) return c;
  return null;
}

/** The clip before the one at t (or the start of the current one if > 1.5 s into it). */
export function prevClip(clips, t) {
  let prev = null;
  for (const c of clips) {
    if (c.t0 >= t - 1e-3) break;
    if (t < c.t1 && t - c.t0 > 1.5) return c;
    if (t < c.t1) return prev ?? c;
    prev = c;
  }
  return prev;
}

/** Total playable seconds. */
export const clipsDuration = (clips) => clips.reduce((s, c) => s + (c.t1 - c.t0), 0);
