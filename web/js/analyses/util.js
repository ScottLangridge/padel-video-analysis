// Shared helpers for analysis plugins. Pure functions, no DOM.
//
// A "stat" is the common cell type every analysis returns for a number that a
// view may show and make clickable:
//   { v: number|null, num?: number, den?: number, clips?: Clip[] }
// v === null means "n/a" (not computable from the data we have).
// A Clip is a playable time window: { t0, t1, rally_id, label? } (source-video seconds).

import { trackSamples, sideOf, isServeFault as shotIsFault } from "../model.js";

export const isNum = (x) => typeof x === "number" && Number.isFinite(x);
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
/** Count stat whose value is the number of clips. */
export function countStat(clips) { return { v: clips.length, clips }; }
/** Percentage stat (0..1) from a numerator and denominator, with optional clips (the numerator's). */
export function pctStat(n, d, clips) { return { v: ratio(n, d), num: n, den: d, ...(clips ? { clips } : {}) }; }

export const TEAMS = ["A", "B"];

/** The player ids of the match, in order. Falls back to P1..P4. */
export function playerIds(match) {
  const ids = (match?.players ?? []).map((p) => p?.id).filter(Boolean);
  return ids.length ? ids : ["P1", "P2", "P3", "P4"];
}
export function teamOf(match, pid) {
  const p = match?.index?.players?.get?.(pid) ?? (match?.players ?? []).find((q) => q.id === pid);
  return p?.team ?? null;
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

export const rallies = (match) => (match?.rallies ?? []).filter(Boolean);
export const shots = (match) => (match?.shots ?? []).filter(Boolean);
export const rallyById = (match, id) => match?.index?.rallies?.get?.(id) ?? rallies(match).find((r) => r.id === id) ?? null;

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
  const segs = (match?.segments ?? []).filter((s) => s?.kind === "play" && isNum(s.t0) && isNum(s.t1));
  if (segs.length) return segs.map((s) => ({ t0: s.t0, t1: s.t1, rally_id: s.rally_id ?? null }));
  return rallies(match).filter((r) => isNum(r.start_t) && isNum(r.end_t))
    .map((r) => ({ t0: r.start_t, t1: r.end_t, rally_id: r.id }));
}

export function hasTracks(match, group = "players") {
  const g = match?.tracks?.[group];
  return !!(g && Array.isArray(g.spans) && g.spans.length && isNum(g.rate_hz) && g.rate_hz > 0);
}

/**
 * Valid court samples of one player during play, per window. Cached per match object, so
 * callers must not mutate the result.
 * Returns { rate, windows: [{ rally_id, samples: [{t, x, y}] }] } or null without tracks.
 */
const sampleCache = new WeakMap();   // match -> Map(key -> result); zones, movement, partners, heatmap share it

export function playerPlaySamples(match, pid, s) {
  if (!match || typeof match !== "object") return null;
  const key = `${pid}|${s?.tracks?.group ?? "players"}|${s?.tracks?.minConf ?? 0}`;
  let cache = sampleCache.get(match);
  if (!cache) sampleCache.set(match, (cache = new Map()));
  if (!cache.has(key)) cache.set(key, computePlaySamples(match, pid, s));
  return cache.get(key);
}

function computePlaySamples(match, pid, s) {
  const group = s?.tracks?.group ?? "players";
  if (!hasTracks(match, group)) return null;
  const g = match.tracks[group];
  if (!g.entities?.includes?.(pid) && !g.spans.some((sp) => sp.data?.[pid])) return { rate: g.rate_hz, windows: [] };
  const minConf = s?.tracks?.minConf ?? 0;
  const windows = [];
  for (const w of playWindows(match)) {
    const out = [];
    for (const smp of trackSamples(match, group, pid, w.t0, w.t1)) {
      if (!isNum(smp.x) || !isNum(smp.y)) continue;
      if (minConf > 0 && isNum(smp.conf) && smp.conf < minConf) continue;
      out.push({ t: smp.t, x: smp.x, y: smp.y });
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

export const OUT_OUTCOMES = ["out_left", "out_right", "out_back"];
export const ERROR_END_REASONS = ["error", "out_left", "out_right", "out_back", "net"];

/** Is this serve a fault? (outcome "fault", or a legacy net/out outcome on a serve). A let is not. */
export function isServeFault(match, shot) {
  return shotIsFault(shot);
}

/** Is this serve a service let (replayed with the same attempt number)? */
export const isServeLet = (shot) => shot?.type === "serve" && shot.outcome === "let";

/** Add stats of the same shape (counts) together, for team aggregates. */
export function addCounts(a, b) {
  const out = {};
  for (const k of new Set([...Object.keys(a ?? {}), ...Object.keys(b ?? {})])) {
    const x = a?.[k], y = b?.[k];
    if (isNum(x) || isNum(y)) out[k] = (num(x) ?? 0) + (num(y) ?? 0);
  }
  return out;
}

/** Concatenate clip lists of several stats into one count stat. */
export function mergeCount(...stats) {
  const all = stats.flatMap((st) => st?.clips ?? []);
  return { v: stats.some((st) => isNum(st?.v)) ? sum(stats.map((st) => st?.v)) : null, clips: all };
}

/** Distance between two points. */
export const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
