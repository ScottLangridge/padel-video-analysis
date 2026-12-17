// Match model loader for the browser (spec: docs/SCHEMA.md).
//
//   import { loadMatch, rallyAt, eventsBetween, sampleTrack } from "./model.js";
//   const match = await loadMatch("synthetic");
//
// loadMatch() does: fetch match.json -> fetch sidecars (tracks.json) -> fetch overrides.json
// (optional) -> apply the localStorage override layer -> hydrate derived fields -> decode
// tracks into typed arrays -> build indexes. buildModel() is the synchronous core and
// works in Node too (handy for tests and analysis scripts). The app loads through the analysis
// worker (analyses/client.js), which uses the same steps split in two: fetchMatch + prepareModel
// in the worker, finishModel on the page.

import { zoneOf, courtHalf, DATA_BASE, PLAYER_COLOURS, TEAM_NAMES } from "./config.js";
import * as geo from "./geometry.js";
import { pipelineSnapshot, rescore, isScored } from "./score.js";

export const SCHEMA = "padel-match/3";
const COLLECTIONS = ["players", "rallies", "shots", "events", "segments"];
// A patch for an id that matches no record creates one only if it has these keys.
const REQUIRED_TO_CREATE = {
  players: ["team"], rallies: ["start_t", "end_t"], shots: ["rally_id"],
  events: ["type", "t"], segments: ["t0", "t1", "kind"],
};
const ERROR_OUTCOMES = ["out_left", "out_right", "out_back", "net"];
const isObj = (x) => x !== null && typeof x === "object" && !Array.isArray(x);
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
 * @param {object|null} [opts.localLayer] that layer as an object instead of reading localStorage
 *                                        (the analysis worker has no localStorage; client.js passes it)
 * @param {object[]} [opts.extraOverrides] more layers applied last
 */
export async function loadMatch(matchId, opts = {}) {
  const { raw, layers, warnings } = await fetchMatch(matchId, opts);
  return buildModel(raw, { overrides: layers, warnings });
}

/**
 * The fetching half of loadMatch (same options): resolves to { raw (tracks inlined), layers
 * (the override layers to apply, in order), warnings }. The analysis worker uses it with
 * prepareModel / finishModel to hand the match to the main thread in parts.
 * opts.fetchJson(url, init): JSON or null on a 404 (default: fetch); the worker's reads bytes
 * the page fetched (analyses/client.js).
 */
export async function fetchMatch(matchId, opts = {}) {
  const get = opts.fetchJson ?? fetchJson;
  const urls = matchUrls(matchId, opts.base);
  const base = `${opts.base ?? DATA_BASE}/${matchId}`;
  // All three files in parallel: the usual sidecar name is fetched before match.json says
  // so (and dropped if it names another file); overrides.json does not depend on either.
  const guess = TRACKS_GUESS;
  const tracksP = get(urls.tracks).catch((e) => ({ error: e }));
  const overridesP = opts.overrides === false ? Promise.resolve(null)
    : get(urls.overrides, { cache: "no-store" }).catch((e) => ({ error: e }));
  const raw = await get(urls.match);
  if (!raw) throw new Error(`match not found: ${base}/match.json`);

  if (!raw.tracks && raw.sidecars?.tracks) {
    let side = raw.sidecars.tracks === guess ? await tracksP : null;
    if (side?.error) throw side.error;
    if (raw.sidecars.tracks !== guess) side = await get(`${base}/${raw.sidecars.tracks}`);
    raw.tracks = side?.groups ?? null;
  }
  // Override layers never make the load fail: a broken layer is skipped with a warning.
  const warnings = [];
  const layers = [];
  const ov = await overridesP;
  if (ov?.error) warnings.push(`overrides.json could not be read (${ov.error.message}); ignored`);
  else if (ov) layers.push(ov);
  if (opts.local !== false) {
    const lo = "localLayer" in opts ? opts.localLayer : readLocalOverrides(matchId, warnings);
    if (lo) {
      // Removals the server has not confirmed yet (corrections.js): drop those keys from the
      // server layer, so an unsaved revert does not come back on reload.
      for (const [id, keys] of Object.entries(lo._pending_remove ?? {})) {
        const rec = layers[0]?.rallies?.[id];
        if (rec) for (const k of keys) delete rec[k];
      }
      layers.push(lo);
    }
  }
  layers.push(...(opts.extraOverrides ?? []));
  return { raw, layers, warnings };
}

const TRACKS_GUESS = "tracks.json";
/** The files loadMatch fetches at once: match.json, the usual tracks sidecar, overrides.json (no-store). */
export function matchUrls(matchId, base = DATA_BASE) {
  const dir = `${base ?? DATA_BASE}/${matchId}`;
  return { match: `${dir}/match.json`, tracks: `${dir}/${TRACKS_GUESS}`, overrides: `${dir}/overrides.json` };
}

/** GET a JSON file: the parsed body, or null on a 404. */
export async function fetchJson(url, init) {
  const res = await fetch(url, init);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
  return res.json();
}

/**
 * Synchronous core: raw match dict (tracks already inlined) -> hydrated, indexed model.
 * The raw dict is not modified. Track arrays are never copied (overrides do not touch them).
 * Problems with override layers end up in `match.warnings` (strings).
 */
export function buildModel(raw, opts = {}) {
  return finishModel(prepareModel(raw, opts));
}

/**
 * First half of buildModel: overrides applied, normalised, re-scored, tracks decoded, but the
 * records not linked yet (no rally.shots, shot.events, index): plain data without cycles, which
 * the analysis worker posts to the main thread one collection at a time. finishModel completes it.
 */
export function prepareModel(raw, { overrides = [], warnings = [] } = {}) {
  const { tracks, ...rest } = raw;
  let m = upgrade(structuredClone(rest));
  // The pipeline's rally results before any correction, so the UI can revert one.
  const pipelineResults = new Map((m.rallies ?? []).map((r) => [r.id, {
    winner_team: r.winner_team ?? null, end_reason: r.end_reason ?? null,
    prov: { winner_team: r.prov?.winner_team ?? null, end_reason: r.prov?.end_reason ?? null } }]));
  // ...and its score inputs, so corrected winners can be re-tallied (score.js).
  const pipelineScore = pipelineSnapshot(m);
  for (const layer of overrides) {
    try { m = applyOverrides(m, layer, warnings); }
    catch (e) { warnings.push(`an override layer failed (${e.message}); ignored`); }
  }
  normalise(m);
  rescore(m, pipelineScore);   // corrected winners -> score_before (no-op without manual winners)
  m.tracks = decodeTracks(tracks);
  m.warnings = warnings;
  m.pipelineResults = pipelineResults;
  m.pipelineScore = pipelineScore;   // rescore(match, match.pipelineScore) after an in-place correction
  return m;
}

/** Second half of buildModel, in place: derived fields (hydrate) and indexes. */
export function finishModel(m) {
  hydrate(m);
  m.index = buildIndex(m);
  return m;
}

/** Convert an older match dict to the current schema in place (same as model.py upgrade). */
export function upgrade(m) {
  if (m.schema === "padel-match/1") {
    if (m.calibration) m.calibration.camera ??= null;
    m.schema = "padel-match/2";
  }
  // v3 adds session phases (`phases`, `rally.phase`); a v2 file has none: every rally is the match.
  if (m.schema === "padel-match/2") m.schema = SCHEMA;
  return m;
}

// ---------------------------------------------------------------------------
// localStorage override layer (UI edits such as player names)
// ---------------------------------------------------------------------------

export function readLocalOverrides(matchId, warnings = null) {
  try {
    const s = globalThis.localStorage?.getItem(LOCAL_KEY(matchId));
    return s ? JSON.parse(s) : null;
  } catch (e) {
    warnings?.push(`local edits could not be read (${e.message}); ignored`);
    return null;
  }
}

/** Merge a patch into the stored local layer, e.g. {players: {P1: {name: "Scott"}}}. */
export function saveLocalOverride(matchId, patch) {
  const cur = readLocalOverrides(matchId) ?? { schema: "padel-overrides/1", match_id: matchId };
  const next = mergePatch(cur, patch, { keepNulls: true });
  globalThis.localStorage?.setItem(LOCAL_KEY(matchId), JSON.stringify(next));
  return next;
}

/** Replace the stored local layer (null or an empty layer removes it). */
export function writeLocalOverrides(matchId, layer) {
  const empty = !layer || COLLECTIONS.every((c) => !layer[c] || !Object.keys(layer[c]).length) && !layer.match;
  if (empty) globalThis.localStorage?.removeItem(LOCAL_KEY(matchId));
  else globalThis.localStorage?.setItem(LOCAL_KEY(matchId), JSON.stringify(layer));
}

export function clearLocalOverrides(matchId) {
  globalThis.localStorage?.removeItem(LOCAL_KEY(matchId));
}

// ---------------------------------------------------------------------------
// Overrides (same rules as pipeline/model.py apply_overrides; SCHEMA.md §12)
// ---------------------------------------------------------------------------

/** A time as an override key: shortest round-trip decimal (same as model.py num_key). */
export const numKey = (t) => String(Number(t));
/** Override key of a segment: its rally_id for play segments, else its t0. */
export const segmentKey = (s) => s.rally_id || numKey(s.t0);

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

/**
 * Apply one override layer (SCHEMA.md §12; same steps as model.py apply_overrides).
 * Returns a new match; the input is not modified (tracks are shared, not copied).
 * Never throws on bad data: offending parts are skipped and described in `warnings`.
 */
export function applyOverrides(match, ov, warnings = []) {
  const { tracks, ...rest } = match;
  const m = structuredClone(rest);
  m.tracks = tracks;
  if (!ov) return m;
  if (!isObj(ov)) { warnings.push("overrides: layer is not a JSON object; ignored"); return m; }
  const manual = { source: "manual", confidence: 1 };

  const patchesOf = (coll) => {
    const p = ov[coll];
    if (p == null) return {};
    if (!isObj(p)) { warnings.push(`overrides: ${coll} must be an object keyed by id; ignored`); return {}; }
    const out = {};
    for (const [k, v] of Object.entries(p)) {
      if (v !== null && !isObj(v)) { warnings.push(`overrides: ${coll}.${k} must be an object or null; ignored`); continue; }
      out[k] = v;
    }
    return out;
  };
  const layers = Object.fromEntries(COLLECTIONS.map((c) => [c, patchesOf(c)]));

  // Shot sugar: shots.<id>.player -> the shot's hit event.
  for (const [sid, patch] of Object.entries(layers.shots)) {
    if (patch && "player" in patch) {
      const { player, ...restPatch } = patch;
      layers.shots[sid] = restPatch;
      const hit = (m.events ?? []).find((e) => e.shot_id === sid && e.type === "hit");
      if (hit) layers.events[hit.id] = { ...(layers.events[hit.id] ?? {}), player };
      else warnings.push(`overrides: shots.${sid}.player: the shot has no hit event; ignored`);
    }
  }

  const deleted = { rallies: new Set(), shots: new Set() };
  for (const coll of COLLECTIONS) {
    const key = coll === "segments" ? segmentKey : (r) => r.id;
    const recs = new Map((m[coll] ?? []).map((r) => [key(r), r]));
    for (const [id, patch] of Object.entries(layers[coll])) {
      if (patch === null) {
        if (recs.delete(id)) deleted[coll]?.add(id);
        else warnings.push(`overrides: ${coll}.${id} (delete) matches no record`);
        continue;
      }
      let rec;
      if (recs.has(id)) rec = mergePatch(recs.get(id), patch);
      else {
        const missing = REQUIRED_TO_CREATE[coll].filter((k) => patch[k] == null);
        if (missing.length) {
          warnings.push(`overrides: ${coll}.${id} matches no record and lacks ${missing.join(", ")} to create one; skipped`);
          continue;
        }
        rec = mergePatch(coll === "segments" ? {} : { id }, patch);
      }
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
    const gone = new Set(m.shots.filter((s) => deleted.rallies.has(s.rally_id)).map((s) => s.id));
    for (const id of gone) deleted.shots.add(id);
    m.shots = m.shots.filter((s) => !gone.has(s.id));
    m.events = m.events.filter((e) => !deleted.rallies.has(e.rally_id));
    for (const seg of m.segments) {           // its play window becomes dead time
      if (deleted.rallies.has(seg.rally_id)) { seg.kind = "dead"; delete seg.rally_id; }
    }
  }
  if (deleted.shots.size) m.events = m.events.filter((e) => !deleted.shots.has(e.shot_id));

  // Chronological order (stable; records without a time go last).
  const by = (k) => (a, b) => (a[k] ?? Infinity) - (b[k] ?? Infinity) || 0;
  m.rallies.sort(by("start_t"));
  m.events.sort(by("t"));
  m.segments.sort(by("t0"));

  if (ov.match != null) {
    if (!isObj(ov.match)) warnings.push("overrides: match must be an object; ignored");
    else {
      const top = Object.fromEntries(Object.entries(ov.match).filter(([k]) => !COLLECTIONS.includes(k) && k !== "tracks"));
      return mergePatch(m, top);
    }
  }
  return m;
}

// ---------------------------------------------------------------------------
// Normalise: stored-shape derived fields, same rules as model.py normalise()
// ---------------------------------------------------------------------------

export const isServeFault = (s) => s?.type === "serve" && (s.outcome === "fault" || ERROR_OUTCOMES.includes(s.outcome));

/** Session phases (SCHEMA.md §3.3). A rally without `phase` belongs to the match. */
export const PHASE_KINDS = ["warmup", "match", "practice"];
export const phaseOf = (r) => r?.phase ?? "match";
/** Rallies played outside the scored match (practice, warm-up): kept for playback, never points. */
export const isPractice = (r) => !isScored(r);
export { isScored };

/**
 * Does this rally count as a point (in the score and in every stat)? Never outside the match
 * phase (`rally.phase` practice / warm-up, whatever its winner). A person's verdict
 * `rally.not_a_point === true` (review queue) says no. Else a manual winner_team decides
 * (A/B = a point, null = not a point). Otherwise it is not a point when it is a let,
 * the pipeline adjudicated it not a point (`ext.flags`), or the pipeline's score path skipped
 * it (`ext.score.map_not_a_point`, the rule score.js pipelineAct uses). A rally whose result
 * is merely unknown (no score model, e.g. a --no-astra run) still counts. SCHEMA.md §5.
 */
export function isPoint(r) {
  if (!r || r.not_a_point === true || !isScored(r)) return false;
  if (r.prov?.winner_team?.source === "manual") return r.winner_team === "A" || r.winner_team === "B";
  if (r.end_reason === "let" && r.winner_team !== "A" && r.winner_team !== "B") return false;
  if ((r.ext?.flags ?? []).includes?.("adjudicated_not_a_point")) return false;
  const sc = r.ext?.score;
  if (sc && typeof sc === "object" && sc.map_not_a_point) return false;
  return true;
}

/**
 * In place: event.rally_id from its shot; serve `attempt` where missing; rally summary fields.
 * Summary priority per field: manual override (prov[f].source === "manual") > derived from
 * the shots > the stored pipeline value.
 */
export function normalise(m) {
  const shots = new Map((m.shots ?? []).map((s) => [s.id, s]));
  for (const e of m.events ?? []) {
    const s = shots.get(e.shot_id);
    if (s) e.rally_id = s.rally_id ?? null;
  }
  const hits = new Map();
  for (const e of m.events ?? []) {
    if (e.type === "hit" && shots.has(e.shot_id) && !hits.has(e.shot_id)) hits.set(e.shot_id, e);
  }
  const teams = new Map((m.players ?? []).map((p) => [p.id, p.team]));
  const byRally = new Map();
  for (const s of m.shots ?? []) (byRally.get(s.rally_id) ?? byRally.set(s.rally_id, []).get(s.rally_id)).push(s);
  for (const r of m.rallies ?? []) {
    const ss = [...(byRally.get(r.id) ?? [])].sort((a, b) => (a.index || 0) - (b.index || 0));
    let attempt = 1;
    for (const s of ss) {
      if (s.type !== "serve") continue;
      s.attempt ??= attempt;
      if (isServeFault(s)) attempt = Math.min(2, s.attempt + 1);
      else if (s.outcome !== "let") attempt = s.attempt;
    }
    const serves = ss.filter((s) => s.type === "serve");
    const deciding = serves.length ? hits.get(serves[serves.length - 1].id) : null;
    const last = ss.length ? hits.get(ss[ss.length - 1].id) : null;
    const derived = { serve_t: deciding?.t ?? null, server: deciding?.player ?? null, last_hitter: last?.player ?? null };
    const manual = (f) => r.prov?.[f]?.source === "manual";
    for (const [f, v] of Object.entries(derived)) if (!manual(f) && v != null) r[f] = v;
    const st = rallyTeamOf(r, r.server, teams.get(r.server));
    if (!manual("serving_team") && st) r.serving_team = st;
  }
  return m;
}

/** A player's team in one rally: the rally's line-up (`rally.teams`) if it has one, otherwise
 *  `fallback` (their players[].team). SCHEMA.md §5: partners may rotate between sets. */
export function rallyTeamOf(rally, pid, fallback) {
  for (const [team, ps] of Object.entries(rally?.teams ?? {})) if ((ps ?? []).includes(pid)) return team;
  return fallback ?? null;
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
    s.team = rallyTeamOf(rallies.get(s.rally_id), s.player, players.get(s.player)?.team);
    s.contact_px = hit?.px ?? null;
    s.contact_court = hit?.court ?? null;
    // Ball facts of the shot come only from events at or after its hit, so a pre-serve
    // bounce (or any earlier event wrongly attached to the shot) never becomes "the bounce".
    const after = hit ? s.events.filter((e) => e !== hit && e.t >= hit.t && !e.pre_serve)
                      : s.events.filter((e) => !e.pre_serve);
    const b = after.find((e) => e.type === "bounce");
    s.bounce = b ? { t: b.t, px: b.px, court: b.court, in: b.in ?? null, zone: b.zone ?? null,
                     half: b.half ?? null, event_id: b.id } : null;
    s.wall_contacts = after.filter((e) => e.type === "wall")
      .map((e) => ({ t: e.t, px: e.px, court: e.court, wall: e.wall, event_id: e.id }));
    s.net_event = after.find((e) => e.type === "net") ?? null;
    s.fault = isServeFault(s);
    s.let = s.type === "serve" && s.outcome === "let";
  }

  for (const r of m.rallies) {
    r.shots.sort((a, b) => a.index - b.index);
    // Summary fields were settled by normalise(); here only purely derived extras.
    r.duration = Number.isFinite(r.end_t - r.start_t) ? r.end_t - r.start_t : null;
    r.n_shots = r.shots.length;                                       // every shot, faults and lets included
    r.rally_length = r.shots.filter((s) => !s.fault && !s.let).length; // shots that were played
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

/** Indexes of a hydrated match (also used for line-up slices, analyses/lineups.js). */
export function buildIndex(m) {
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
  const team = rallyTeamOf(rally, playerId, match.index.players.get(playerId)?.team);
  return team ? rally.sides?.[team] ?? null : null;
}

// ---------------------------------------------------------------------------
// Projection (SCHEMA.md §3.2). The implementation is web/js/geometry.js (a port of
// pipeline/model.py, checked by tests/geometry); these take the match for convenience.
// ---------------------------------------------------------------------------

/** Image px [u, v] -> court [x, y] on the ground, lens-aware. imageSize: size px refers to, if not calibration's. */
export function courtFromPx(match, px, imageSize = null) {
  return geo.courtFromPx(match.calibration, px, imageSize);
}

/** Court [x, y] -> image px [u, v] (in calibration space, or scaled to imageSize), lens-aware. */
export function pxFromCourt(match, court, imageSize = null) {
  return geo.pxFromCourt(match.calibration, court, imageSize);
}

/** Court [x, y, z] (z up) -> image px through the 3D camera; null without a camera (unless z = 0). */
export function pxFromCourt3d(match, xyz, imageSize = null) {
  return geo.pxFromCourt3d(match.calibration, xyz, imageSize);
}

/** Source-video px -> displayed element px (for overlays on a scaled <video>). */
export function toDisplay(match, [u, v], displayW, displayH) {
  const s = match.video.source;
  return [u * displayW / s.width, v * displayH / s.height];
}
