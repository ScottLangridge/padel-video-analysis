// Shared helpers for analysis plugins. Pure functions, no DOM.
//
// A "stat" is the common cell type every analysis returns for a number that a
// view may show and make clickable:
//   { v: number|null, num?: number, den?: number, clips?: Clip[] }
// v === null means "n/a" (not computable from the data we have).
// A Clip is a playable time window: { t0, t1, rally_id, label? } (source-video seconds).

import { sideOf, isServeFault, isPoint } from "../model.js";
import { isNum } from "./common/num.js";

export { isPoint };

export { isNum };
export const num = (x) => (isNum(x) ? x : null);
export const ratio = (a, b) => (isNum(a) && isNum(b) && b > 0 ? a / b : null);
export const sum = (arr) => arr.reduce((a, b) => a + (isNum(b) ? b : 0), 0);
export const mean = (arr) => { const v = arr.filter(isNum); return v.length ? sum(v) / v.length : null; };
export function median(arr) {
  const v = arr.filter(isNum).sort((a, b) => a - b);
  if (!v.length) return null;
  const m = v.length >> 1;
  return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
}

/** Build a stat cell. */
export function stat(v, extra = {}) { return { v: num(v), ...extra }; }
/**
 * Count stat whose value is the number of clips. `known = false` (the source collection does
 * not exist, e.g. no shots in the match) gives v = null ("n/a"), never a misleading 0.
 */
export function countStat(clips, known = true) { return { v: known ? clips.length : null, clips }; }
/** Percentage stat (0..1) from a numerator and denominator, with optional clips (the numerator's). */
export function pctStat(n, d, clips) { return { v: ratio(n, d), num: n, den: d, ...(clips ? { clips } : {}) }; }

export const TEAMS = ["A", "B"];

/** The player ids of the match, in order. Falls back to P1..P4. */
export function playerIds(match) {
  const ids = (match?.players ?? []).map((p) => p?.id).filter(Boolean);
  return ids.length ? ids : ["P1", "P2", "P3", "P4"];
}
/** The player record of an id (match.index, else players[]), or undefined. */
export const playerById = (match, id) => match?.index?.players?.get?.(id) ?? (match?.players ?? []).find((p) => p.id === id);
/**
 * A player's display name (match.index, else players[]), or undefined: each caller picks its
 * own fallback (the id, or "?").
 */
export const playerName = (match, id) => match?.index?.players?.get?.(id)?.name ?? (match?.players ?? []).find((p) => p.id === id)?.name;
export function teamOf(match, pid) {
  return playerById(match, pid)?.team ?? null;
}
export function teamPlayers(match) {
  const out = { A: [], B: [] };
  for (const id of playerIds(match)) { const t = teamOf(match, id); if (out[t]) out[t].push(id); }
  return out;
}
export const otherTeam = (t) => (t === "A" ? "B" : t === "B" ? "A" : null);

/** { P1: fn("P1"), ... } */
export function perPlayer(match, fn) {
  return Object.fromEntries(playerIds(match).map((id) => [id, fn(id)]));
}

/**
 * Rallies and shots for statistics: only rallies that count as a point (`isPoint`, model.js)
 * and their shots. Lets, adjudicated non-points and rallies the score path skipped are left
 * out of every analysis. `allRallies` / `allShots` keep them (timeline, Rallies table).
 */
export const allRallies = (match) => (match?.rallies ?? []).filter(Boolean);
export const allShots = (match) => (match?.shots ?? []).filter(Boolean);
export const rallies = (match) => allRallies(match).filter(isPoint);
export function shots(match) {
  const all = allShots(match);
  const out = new Set(allRallies(match).filter((r) => !isPoint(r)).map((r) => r.id));
  return out.size ? all.filter((x) => !out.has(x.rally_id)) : all;
}
export const rallyById = (match, id) => match?.index?.rallies?.get?.(id) ?? allRallies(match).find((r) => r.id === id) ?? null;

/** Is a rally decided (a winner A/B)? */
export const decided = (r) => r?.winner_team === "A" || r?.winner_team === "B";

/** Does the match have shot data at all (the Astra stages ran)? Without it, shot stats are n/a. */
export const hasShots = (match) => allShots(match).length > 0;

/** The rally's last shot with a time, or null. */
export function lastShot(r) {
  const list = (r?.shots ?? []).filter((x) => isNum(x?.t));
  return list.length ? list[list.length - 1] : null;
}

/**
 * The rally shot (never a serve) that ended the point, attributed to `last_hitter`: their
 * last shot. `last_hitter` is the last shot's hitter unless a person set it (model.js keeps a
 * manual value), so a hand-set last hitter picks their own last shot, never someone else's.
 * Null when the point ended on a serve (an ace or a fault belongs to the serve stats, not to
 * rally winners and errors), when there are no shots, or when the last hitter has none.
 */
export function endingShot(r) {
  const list = r?.shots ?? [];
  let last = null;
  if (r?.last_hitter) {
    for (let i = list.length - 1; i >= 0; i--) if (list[i]?.player === r.last_hitter) { last = list[i]; break; }
  } else last = list[list.length - 1] ?? null;
  return last && last.type !== "serve" ? last : null;
}

/** A person set the rally's last hitter (Review queue / corrections): it beats the last shot. */
export const manualLastHitter = (r) => r?.prov?.last_hitter?.source === "manual" && !!r.last_hitter;

/** The error type a person gave the point-ending error ("forced" | "unforced"), else null. */
export const errorTypeOf = (r) => (r?.error_type === "forced" || r?.error_type === "unforced" ? r.error_type : null);

/**
 * Who ended the point and with which rally shot: { player, shot, byHand }. Null when nobody
 * can be named, or the point ended on a serve without a hand-set last hitter (a serve stat).
 * With a hand-set last hitter whose shot is not in the data, shot is null: count the rally.
 */
export function pointEnder(r) {
  if (!r?.last_hitter) return null;
  const shot = endingShot(r), byHand = manualLastHitter(r);
  if (!shot && !byHand) return null;
  return { player: r.last_hitter, shot, byHand };
}

/** Clip covering a whole rally. */
export function rallyClip(r, label) {
  if (!r || !isNum(r.start_t) || !isNum(r.end_t)) return null;
  return { t0: r.start_t, t1: r.end_t, rally_id: r.id, label: label ?? `Rally ${r.index ?? r.id}` };
}

/** Clip around one shot: from just before the hit to just after the next hit (or the rally end). */
export function shotClip(match, shot, s = { pre: 1.5, post: 1.0 }, label) {
  if (!shot) return null;
  const r = rallyById(match, shot.rally_id);
  const t = num(shot.t);
  if (t === null) return rallyClip(r, label);
  const list = r?.shots ?? [];
  const next = list.find((x) => isNum(x?.index) && x.index > shot.index && isNum(x.t));
  let end = next ? next.t : num(r?.end_t) ?? t + 2;
  end = Math.min(end, t + 6);
  return { t0: Math.max(0, t - s.pre), t1: Math.max(t + 0.5, end + s.post), rally_id: shot.rally_id ?? null,
           label: label ?? `${shot.player ?? "?"} ${shot.type ?? "shot"} (rally ${r?.index ?? "?"})` };
}

export const clips = (items, fn) => items.map(fn).filter(Boolean);

/** Play windows: `play` segments, or rally spans if no segments exist. */
export function playWindows(match) {
  const notPoint = new Set(allRallies(match).filter((r) => !isPoint(r)).map((r) => r.id));
  const segs = (match?.segments ?? []).filter((s) => s?.kind === "play" && isNum(s.t0) && isNum(s.t1) && !notPoint.has(s.rally_id));
  if (segs.length) return segs.map((s) => ({ t0: s.t0, t1: s.t1, rally_id: s.rally_id ?? null }));
  return rallies(match).filter((r) => isNum(r.start_t) && isNum(r.end_t))
    .map((r) => ({ t0: r.start_t, t1: r.end_t, rally_id: r.id }));
}

export function hasTracks(match, group = "players") {
  const g = match?.tracks?.[group];
  return !!(g && Array.isArray(g.spans) && g.spans.length && isNum(g.rate_hz) && g.rate_hz > 0);
}

// Per-match caches of the analyses, with one way to forget them.
//
//   const cache = matchCache();   // module level
//   cache.of(match)                // Map for this match object, created on first use
//   forgetMatch(match)             // drop the entries of every matchCache for this match
//
// analyses/index.js invalidate(match) calls forgetMatch on the match and each of its line-up
// slices after the match changed in place (a corrected result). Exempt on purpose: lineups.js
// (the line-ups and slices of a match; a correction never changes rally.teams or the set of
// rallies, and keeping the slice objects keeps every slice key stable) and its per-rally line-up
// memo (checked against the rally's teams and the players on every read).
const registry = [];

/** A cache with one Map per match object (WeakMap: dropped with the match), cleared by forgetMatch. */
export function matchCache() {
  const byMatch = new WeakMap();
  const c = {
    of(match) {
      let m = byMatch.get(match);
      if (!m) byMatch.set(match, (m = new Map()));
      return m;
    },
    peek: (match) => byMatch.get(match),
    forget(match) { if (match && typeof match === "object") byMatch.delete(match); },
  };
  registry.push(c);
  return c;
}

/** Drop the entries of every matchCache for this match object. */
export function forgetMatch(match) {
  for (const c of registry) c.forget(match);
}

/**
 * Valid court samples of one player during play, per window. Cached per match object, so
 * callers must not mutate the result.
 * Returns { rate, windows: [{ rally_id, samples: [{t, x, y}] }] } or null without tracks.
 */
const sampleCache = matchCache();   // match -> Map(key -> result); zones, movement, partners, heatmap share it

export function playerPlaySamples(match, pid, s) {
  if (!match || typeof match !== "object") return null;
  const key = `${pid}|${s?.tracks?.group ?? "players"}|${s?.tracks?.minConf ?? 0}`;
  const cache = sampleCache.of(match);
  if (!cache.has(key)) {
    // A line-up slice (lineups.js sliceMatch) reuses its parent's samples: the same windows,
    // only those of its rallies. Saves re-reading the tracks per slice.
    const par = match.lineup && match.parent ? playerPlaySamples(match.parent, pid, s) : null;
    if (par) {
      const ids = new Set(allRallies(match).map((r) => r.id));
      cache.set(key, { rate: par.rate, windows: par.windows.filter((w) => ids.has(w.rally_id)) });
    } else cache.set(key, computePlaySamples(match, pid, s));
  }
  return cache.get(key);
}

function computePlaySamples(match, pid, s) {
  const group = s?.tracks?.group ?? "players";
  if (!hasTracks(match, group)) return null;
  const g = match.tracks[group];
  if (!g.entities?.includes?.(pid) && !g.spans.some((sp) => sp.data?.[pid])) return { rate: g.rate_hz, windows: [] };
  const minConf = s?.tracks?.minConf ?? 0;
  const windows = [];
  // Direct reads of the decoded Float32Array columns (model.js decodeTracks): the same samples
  // as model.js trackSamples, without an object per sample and column.
  const spans = g.spans.filter((sp) => sp.data?.[pid]);
  for (const w of playWindows(match)) {
    const out = [];
    for (const sp of spans) {
      if (sp.t1 < w.t0 || sp.t0 > w.t1) continue;
      const { x: X, y: Y, conf: C } = sp.data[pid];
      if (!X || !Y) continue;
      const i0 = Math.max(0, Math.ceil((w.t0 - sp.t0) * g.rate_hz));
      const i1 = Math.min(sp.n - 1, Math.floor((w.t1 - sp.t0) * g.rate_hz));
      for (let i = i0; i <= i1; i++) {
        const x = X[i], y = Y[i];
        if (!(x === x) || !(y === y)) continue;                       // NaN = missing
        if (minConf > 0 && C && C[i] === C[i] && C[i] < minConf) continue;
        out.push({ t: sp.t0 + i / g.rate_hz, x, y });
      }
    }
    windows.push({ rally_id: w.rally_id, t0: w.t0, t1: w.t1, samples: out });
  }
  return { rate: g.rate_hz, windows };
}

/** A player's end ("near"|"far") in a rally, or null. */
export function sideIn(match, rally, pid) {
  if (!rally || !pid) return null;
  try { return sideOf(match, rally, pid); } catch { return null; }
}

/** Is pt a court point [x, y] with both coordinates finite? */
export const isPt = (pt) => Array.isArray(pt) && isNum(pt[0]) && isNum(pt[1]);

/**
 * Shot types with a name worth coaching on, in display order (the video model's "other" and
 * "unknown" are too vague): the highlights' variety score and the insight rules use them.
 */
export const NAMED_SHOT_TYPES = ["forehand", "backhand", "volley", "smash", "bandeja", "vibora", "lob"];
/** Every shot type in display order (hits per type, shot chains). */
export const SHOT_TYPES = ["serve", ...NAMED_SHOT_TYPES, "other", "unknown"];

/** Rotate a court point so that `side` becomes the near end (far points are mirrored through the centre). */
export function toNear(pt, side) {
  if (!Array.isArray(pt) || !isNum(pt[0]) || !isNum(pt[1])) return null;
  return side === "far" ? [-pt[0], -pt[1]] : [pt[0], pt[1]];
}

/** The shot played just before this one in the same rally (or null). */
export function prevShot(match, shot) {
  const r = rallyById(match, shot?.rally_id);
  const list = (r?.shots ?? []).filter((x) => isNum(x?.index) && x.index < shot.index);
  return list.length ? list[list.length - 1] : null;
}

/** The next shot in the same rally (by index), or null. */
export function nextShot(match, shot) {
  const r = rallyById(match, shot?.rally_id);
  return (r?.shots ?? []).find((x) => isNum(x?.index) && x.index > shot.index) ?? null;
}

/** Confidence of a shot's type (prov.type, else the shot's own), or null. */
export function typeConfidence(shot) {
  const c = shot?.prov?.type?.confidence;
  if (shot?.prov?.type?.source === "manual") return 1;
  return isNum(c) ? c : isNum(shot?.confidence) ? shot.confidence : null;
}

export const OUT_OUTCOMES = ["out_left", "out_right", "out_back"];
export const ERROR_END_REASONS = ["error", "out_left", "out_right", "out_back", "net"];

/** Is this serve a fault? (model.js: outcome "fault", or a legacy net/out outcome on a serve). A let is not. */
export { isServeFault };

/** Is this serve a service let (replayed with the same attempt number)? */
export const isServeLet = (shot) => shot?.type === "serve" && shot.outcome === "let";

/** Concatenate clip lists of several stats into one count stat. */
export function mergeCount(...stats) {
  const all = stats.flatMap((st) => st?.clips ?? []);
  return { v: stats.some((st) => isNum(st?.v)) ? sum(stats.map((st) => st?.v)) : null, clips: all };
}

/** Distance between two points. */
export const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
