// Match model loader for the browser (spec: docs/SCHEMA.md).
//
//   import { loadMatch, rallyAt, eventsBetween, sampleTrack } from "./model.js";
//   const match = await loadMatch("synthetic");
//
// loadMatch() does: fetch match.json -> fetch sidecars (tracks.json) -> fetch overrides.json
// (optional) -> apply the localStorage override layer -> hydrate derived fields -> decode
// tracks into typed arrays -> build indexes. buildModel() is the synchronous core and
// works in Node too (handy for tests and analysis scripts).

import { zoneOf, courtHalf, DATA_BASE, PLAYER_COLOURS, TEAM_NAMES } from "./config.js";

const COLLECTIONS = ["players", "rallies", "shots", "events", "segments"];
const LOCAL_KEY = (id) => `padel.overrides.${id}`;

// ---------------------------------------------------------------------------
// Loading
// ---------------------------------------------------------------------------

/**
 * @param {string} matchId  folder name under /data
 * @param {object} [opts]
 * @param {string} [opts.base]            data base URL (default DATA_BASE)
 * @param {boolean} [opts.overrides]      fetch overrides.json (default true)
 * @param {boolean} [opts.local]          apply the localStorage layer (default true)
 * @param {object[]} [opts.extraOverrides] more layers applied last
 */
export async function loadMatch(matchId, opts = {}) {
  const base = `${opts.base ?? DATA_BASE}/${matchId}`;
  const raw = await fetchJson(`${base}/match.json`);
  if (!raw) throw new Error(`match not found: ${base}/match.json`);

  if (!raw.tracks && raw.sidecars?.tracks) {
    const side = await fetchJson(`${base}/${raw.sidecars.tracks}`);
    raw.tracks = side?.groups ?? null;
  }
  const layers = [];
  if (opts.overrides !== false) {
    const ov = await fetchJson(`${base}/overrides.json`);
    if (ov) layers.push(ov);
  }
  if (opts.local !== false) {
    const lo = readLocalOverrides(matchId);
    if (lo) layers.push(lo);
  }
  layers.push(...(opts.extraOverrides ?? []));
  return buildModel(raw, { overrides: layers });
}

async function fetchJson(url) {
  const res = await fetch(url);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
  return res.json();
}

/** Synchronous core: raw match dict (tracks already inlined) -> hydrated, indexed model. */
export function buildModel(raw, { overrides = [] } = {}) {
  let m = structuredClone(raw);
  for (const layer of overrides) m = applyOverrides(m, layer);
  hydrate(m);
  m.tracks = decodeTracks(m.tracks);
  m.index = buildIndex(m);
  return m;
}

// ---------------------------------------------------------------------------
// localStorage override layer (UI edits such as player names)
// ---------------------------------------------------------------------------

export function readLocalOverrides(matchId) {
  try {
    const s = globalThis.localStorage?.getItem(LOCAL_KEY(matchId));
    return s ? JSON.parse(s) : null;
  } catch { return null; }
}

/** Merge a patch into the stored local layer, e.g. {players: {P1: {name: "Scott"}}}. */
export function saveLocalOverride(matchId, patch) {
  const cur = readLocalOverrides(matchId) ?? { schema: "padel-overrides/1", match_id: matchId };
  const next = mergePatch(cur, patch, { keepNulls: true });
  globalThis.localStorage?.setItem(LOCAL_KEY(matchId), JSON.stringify(next));
  return next;
}

export function clearLocalOverrides(matchId) {
  globalThis.localStorage?.removeItem(LOCAL_KEY(matchId));
}

// ---------------------------------------------------------------------------
// Overrides (same rules as pipeline/model.py apply_overrides; SCHEMA.md §12)
// ---------------------------------------------------------------------------

const segKey = (s) => String(Number(s.t0));   // segments are keyed by t0

/**
 * RFC 7386 merge patch. Keys starting with "_" are annotations (skipped).
 * keepNulls: keep null values (used when merging two override layers together,
 * so that a "delete" instruction survives).
 */
export function mergePatch(target, patch, { keepNulls = false } = {}) {
  if (patch === null || typeof patch !== "object" || Array.isArray(patch)) return structuredClone(patch);
  const out = target && typeof target === "object" && !Array.isArray(target) ? { ...target } : {};
  for (const [k, v] of Object.entries(patch)) {
    if (k.startsWith("_") && !keepNulls) continue;
    if (v === null && !keepNulls) delete out[k];
    else out[k] = v === null ? null : mergePatch(out[k], v, { keepNulls });
  }
  return out;
}

export function applyOverrides(match, ov) {
  if (!ov) return match;
  const m = structuredClone(match);
  const manual = { source: "manual", confidence: 1 };

  // Shot sugar: shots.<id>.player -> the shot's hit event.
  const shotPatches = { ...(ov.shots ?? {}) };
  const eventPatches = { ...(ov.events ?? {}) };
  for (const [sid, patch] of Object.entries(shotPatches)) {
    if (patch && typeof patch === "object" && "player" in patch) {
      const { player, ...rest } = patch;
      shotPatches[sid] = rest;
      const hit = (m.events ?? []).find((e) => e.shot_id === sid && e.type === "hit");
      if (hit) eventPatches[hit.id] = { ...(eventPatches[hit.id] ?? {}), player };
    }
  }
  const layers = { ...Object.fromEntries(COLLECTIONS.map((c) => [c, ov[c] ?? {}])),
                   shots: shotPatches, events: eventPatches };

  const deleted = { rallies: new Set(), shots: new Set() };
  for (const coll of COLLECTIONS) {
    const key = coll === "segments" ? segKey : (r) => r.id;
    const recs = new Map((m[coll] ?? []).map((r) => [key(r), r]));
    for (const [id, patch] of Object.entries(layers[coll])) {
      if (patch === null) {
        if (recs.delete(id) && deleted[coll]) deleted[coll].add(id);
        continue;
      }
      const base = recs.get(id) ?? (coll === "segments" ? {} : { id });
      const rec = mergePatch(base, patch);
      if (coll !== "segments") {
        rec.prov = { ...(rec.prov ?? {}) };
        for (const k of Object.keys(patch)) {
          if (!k.startsWith("_") && k !== "prov" && k !== "id") rec.prov[k] = { ...manual };
        }
      }
      recs.set(id, rec);
    }
    m[coll] = [...recs.values()];
  }
  if (deleted.rallies.size) {
    m.shots = m.shots.filter((s) => !deleted.rallies.has(s.rally_id));
    m.events = m.events.filter((e) => !deleted.rallies.has(e.rally_id));
    for (const seg of m.segments) {           // its play window becomes dead time
      if (deleted.rallies.has(seg.rally_id)) { seg.kind = "dead"; delete seg.rally_id; }
    }
  }
  if (deleted.shots.size) m.events = m.events.filter((e) => !deleted.shots.has(e.shot_id));

  m.rallies.sort((a, b) => a.start_t - b.start_t);
  m.events.sort((a, b) => a.t - b.t);
  m.segments.sort((a, b) => a.t0 - b.t0);

  return ov.match ? mergePatch(m, ov.match) : m;
}

// ---------------------------------------------------------------------------
// Hydration: fill derived fields (SCHEMA.md §6, §7, §9). Stored data is never lost.
// ---------------------------------------------------------------------------

function hydrate(m) {
  m.teams = { A: { name: TEAM_NAMES.A }, B: { name: TEAM_NAMES.B }, ...(m.teams ?? {}) };
  const players = new Map(m.players.map((p) => [p.id, p]));
  for (const p of m.players) p.colour ??= PLAYER_COLOURS[p.id];

  const rallies = new Map(m.rallies.map((r) => [r.id, r]));
  const shots = new Map(m.shots.map((s) => [s.id, s]));
  for (const r of m.rallies) r.shots = [];
  for (const s of m.shots) { s.events = []; rallies.get(s.rally_id)?.shots.push(s); }
  for (const e of m.events) {
    if (e.shot_id) shots.get(e.shot_id)?.events.push(e);
    if (e.court) e.zone = zoneOf(e.court);
    if (e.court) e.half = courtHalf(e.court[1]);
  }

  for (const s of m.shots) {
    s.events.sort((a, b) => a.t - b.t);
    const hit = s.events.find((e) => e.type === "hit");
    if (hit && s.type === "serve") hit.is_serve = true;
    s.hit = hit ?? null;
    s.t = hit?.t ?? null;
    s.player = hit?.player ?? null;
    s.team = players.get(s.player)?.team ?? null;
    s.contact_px = hit?.px ?? null;
    s.contact_court = hit?.court ?? null;
    const b = s.events.find((e) => e.type === "bounce");
    s.bounce = b ? { t: b.t, px: b.px, court: b.court, in: b.in ?? null, zone: b.zone ?? null,
                     half: b.half ?? null, event_id: b.id } : null;
    s.wall_contacts = s.events.filter((e) => e.type === "wall")
      .map((e) => ({ t: e.t, px: e.px, court: e.court, wall: e.wall, event_id: e.id }));
    s.net_event = s.events.find((e) => e.type === "net") ?? null;
  }

  for (const r of m.rallies) {
    r.shots.sort((a, b) => a.index - b.index);
    const serves = r.shots.filter((s) => s.type === "serve");
    const lastServe = serves[serves.length - 1];
    const last = r.shots[r.shots.length - 1];
    // Fill null summary fields from shots (stored values win).
    r.serve_t ??= lastServe?.t ?? null;
    r.server ??= lastServe?.player ?? null;
    r.serving_team ??= players.get(r.server)?.team ?? null;
    r.last_hitter ??= last?.player ?? null;
    r.duration = r.end_t - r.start_t;
    r.n_shots = r.shots.length;   // includes faulted first serves
  }
}

// ---------------------------------------------------------------------------
// Tracks: decode quantised spans into Float32Arrays (NaN = missing)
// ---------------------------------------------------------------------------

function decodeTracks(groups) {
  const out = {};
  for (const [gname, g] of Object.entries(groups ?? {})) {
    const spans = (g.spans ?? []).map((sp) => {
      const data = {};
      for (const [ent, cols] of Object.entries(sp.data)) {
        data[ent] = {};
        for (const [c, arr] of Object.entries(cols)) {
          const scale = g.columns[c]?.scale ?? 1;
          const f = new Float32Array(arr.length);
          for (let i = 0; i < arr.length; i++) f[i] = arr[i] == null ? NaN : arr[i] * scale;
          data[ent][c] = f;
        }
      }
      return { t0: sp.t0, n: sp.n, t1: sp.t0 + sp.n / g.rate_hz, data };
    }).sort((a, b) => a.t0 - b.t0);
    const entities = [...new Set(spans.flatMap((s) => Object.keys(s.data)))];
    out[gname] = { rate_hz: g.rate_hz, columns: g.columns, source: g.source, spans, entities };
  }
  return out;
}

/**
 * Sample a track at time t.
 * @returns {object|null} {col: value, ...} (NaN where missing) or null outside every span.
 * interpolate: linear interpolation between neighbouring samples (default true); a NaN
 * neighbour falls back to the nearest sample.
 */
export function sampleTrack(match, group, entity, t, { interpolate = true } = {}) {
  const g = match.tracks?.[group];
  if (!g) return null;
  const sp = g.spans[upperBound(g.spans, t, (s) => s.t0) - 1];
  if (!sp || t > sp.t1 || !sp.data[entity]) return null;
  const f = (t - sp.t0) * g.rate_hz;
  const i0 = Math.min(sp.n - 1, Math.max(0, Math.floor(f)));
  const i1 = Math.min(sp.n - 1, i0 + 1);
  const w = interpolate ? f - i0 : (f - i0 < 0.5 ? 0 : 1);
  const out = {};
  for (const [c, arr] of Object.entries(sp.data[entity])) {
    const a = arr[i0], b = arr[i1];
    out[c] = Number.isNaN(a) ? b : Number.isNaN(b) ? a : a + (b - a) * w;
  }
  return out;
}

/** Iterate samples of a track in [t0, t1]: yields {t, ...cols}. Good for heatmaps/trails. */
export function* trackSamples(match, group, entity, t0 = -Infinity, t1 = Infinity) {
  const g = match.tracks?.[group];
  if (!g) return;
  for (const sp of g.spans) {
    if (sp.t1 < t0 || sp.t0 > t1) continue;
    const cols = sp.data[entity];
    if (!cols) continue;
    const names = Object.keys(cols);
    const i0 = Math.max(0, Math.ceil((t0 - sp.t0) * g.rate_hz));
    const i1 = Math.min(sp.n - 1, Math.floor((t1 - sp.t0) * g.rate_hz));
    for (let i = i0; i <= i1; i++) {
      const s = { t: sp.t0 + i / g.rate_hz };
      for (const c of names) s[c] = cols[c][i];
      yield s;
    }
  }
}

// ---------------------------------------------------------------------------
// Indexes + time queries
// ---------------------------------------------------------------------------

function buildIndex(m) {
  const byId = (arr) => new Map(arr.map((x) => [x.id, x]));
  const shotsByPlayer = new Map(m.players.map((p) => [p.id, []]));
  for (const s of m.shots) if (s.player) (shotsByPlayer.get(s.player) ?? shotsByPlayer.set(s.player, []).get(s.player)).push(s);
  for (const list of shotsByPlayer.values()) list.sort((a, b) => a.t - b.t);

  // Timeline = stored events + derived rally_start / rally_end.
  const timeline = [...m.events];
  for (const r of m.rallies) {
    timeline.push({ id: `${r.id}-start`, type: "rally_start", t: r.start_t, rally_id: r.id, derived: true });
    timeline.push({ id: `${r.id}-end`, type: "rally_end", t: r.end_t, rally_id: r.id, derived: true });
  }
  timeline.sort((a, b) => a.t - b.t);
  const eventsByType = new Map();
  for (const e of timeline) (eventsByType.get(e.type) ?? eventsByType.set(e.type, []).get(e.type)).push(e);

  const rallies = [...m.rallies].sort((a, b) => a.start_t - b.start_t);
  return {
    players: byId(m.players),
    rallies: byId(m.rallies),
    shots: byId(m.shots),
    events: byId(m.events),
    shotsByPlayer,
    eventsByType,
    timeline,                                   // sorted by t, includes derived events
    timelineT: Float64Array.from(timeline, (e) => e.t),
    ralliesSorted: rallies,
    rallyStartT: Float64Array.from(rallies, (r) => r.start_t),
    segmentT0: Float64Array.from(m.segments, (s) => s.t0),
  };
}

/** Index of the first element with key(el) > t (array sorted by key). */
export function upperBound(arr, t, key = (x) => x) {
  let lo = 0, hi = arr.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (key(arr[mid]) <= t) lo = mid + 1; else hi = mid;
  }
  return lo;
}

/** All timeline events with t0 <= t <= t1 (optionally of given types). */
export function eventsBetween(match, t0, t1, types = null) {
  const { timeline, timelineT } = match.index;
  const out = [];
  for (let i = upperBound(timelineT, t0 - 1e-9); i < timeline.length && timelineT[i] <= t1; i++) {
    if (!types || types.includes(timeline[i].type)) out.push(timeline[i]);
  }
  return out;
}

/** Nearest event to t (optionally of given types, within maxDt seconds). */
export function nearestEvent(match, t, { types = null, maxDt = Infinity } = {}) {
  const cands = eventsBetween(match, t - Math.min(maxDt, 30), t + Math.min(maxDt, 30), types);
  let best = null;
  for (const e of cands) if (!best || Math.abs(e.t - t) < Math.abs(best.t - t)) best = e;
  return best && Math.abs(best.t - t) <= maxDt ? best : null;
}

/** The rally whose [start_t, end_t] contains t, or null. */
export function rallyAt(match, t) {
  const i = upperBound(match.index.rallyStartT, t) - 1;
  const r = match.index.ralliesSorted[i];
  return r && t <= r.end_t ? r : null;
}

/** Next rally starting after t (for "skip to next point"). */
export function nextRally(match, t) {
  return match.index.ralliesSorted[upperBound(match.index.rallyStartT, t + 1e-3)] ?? null;
}

/** Previous rally: the one containing t if we're > 1.5 s into it, else the one before. */
export function prevRally(match, t) {
  const i = upperBound(match.index.rallyStartT, t) - 1;
  const r = match.index.ralliesSorted[i];
  if (r && t - r.start_t > 1.5) return r;
  return match.index.ralliesSorted[i - 1] ?? r ?? null;
}

/** Segment containing t. */
export function segmentAt(match, t) {
  return match.segments[upperBound(match.index.segmentT0, t) - 1] ?? null;
}

/** The rally side ("near"|"far") of a player in a given rally. */
export function sideOf(match, rally, playerId) {
  const team = match.index.players.get(playerId)?.team;
  return team ? rally.sides?.[team] ?? null : null;
}

// ---------------------------------------------------------------------------
// Homography helpers (SCHEMA.md §3.2)
// ---------------------------------------------------------------------------

function applyH(H, x, y) {
  const w = H[2][0] * x + H[2][1] * y + H[2][2];
  return [(H[0][0] * x + H[0][1] * y + H[0][2]) / w, (H[1][0] * x + H[1][1] * y + H[1][2]) / w];
}

/** Image px [u, v] -> court [x, y]. imageSize: size of the image px refers to (if not calibration's). */
export function courtFromPx(match, [u, v], imageSize = null) {
  const c = match.calibration;
  if (!c) return null;
  if (imageSize) { u *= c.image_size[0] / imageSize[0]; v *= c.image_size[1] / imageSize[1]; }
  return applyH(c.H_px_to_court, u, v);
}

/** Court [x, y] -> image px [u, v] (in calibration space, or scaled to imageSize). */
export function pxFromCourt(match, [x, y], imageSize = null) {
  const c = match.calibration;
  if (!c) return null;
  const [u, v] = applyH(c.H_court_to_px, x, y);
  return imageSize ? [u * imageSize[0] / c.image_size[0], v * imageSize[1] / c.image_size[1]] : [u, v];
}

/** Source-video px -> displayed element px (for overlays on a scaled <video>). */
export function toDisplay(match, [u, v], displayW, displayH) {
  const s = match.video.source;
  return [u * displayW / s.width, v * displayH / s.height];
}
