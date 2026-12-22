// Rally result corrections: set the winner and/or end reason of a rally by hand.
//
// A correction is an override patch (SCHEMA.md §12) such as
//   { rallies: { R031: { winner_team: "A", end_reason: "net" } } }
// It is applied to the loaded match in place (so the UI updates at once, with
// prov.<field> = manual) and saved by persist: into the localStorage layer, then
// PATCHed into data/<id>/overrides.json; the local layer is cleared when the server has it.
// persist is the only writer of overrides.json in the app: renames (ui/players.js) go through
// it too, as a change { patch: { players: { P1: { name } } } }.
//
// Undoing a correction must REMOVE the override key, not write null: in an override a null
// deletes the field from the record (SCHEMA.md §12) and the server's PATCH keeps nulls. So a
// change is { set: {field: value}, remove: [field] } per rally; removals are done with
// GET + PUT If-Match on overrides.json.
import { readLocalOverrides, writeLocalOverrides, mergePatch } from "./model.js";
import { DATA_BASE } from "./config.js";

const RESULT_KEYS = ["winner_team", "end_reason"];
/** End reasons a user can pick, in menu order. */
export const END_REASONS = ["winner", "error", "net", "out_back", "out_left", "out_right", "double_fault", "let", "unknown"];

/**
 * The fields a result choice writes. `winner`: "A" | "B" | "let" | "unknown" | undefined (keep);
 * `endReason`: an END_REASONS id or undefined (keep). Keeps the pair consistent: a let has no
 * winner, a winner is never paired with the end reason "let".
 */
export function resultFields(r, { winner, endReason } = {}) {
  const out = {};
  if (winner === "let") { out.winner_team = null; out.end_reason = "let"; }
  else if (winner === "unknown") {
    out.winner_team = null;
    if ((endReason ?? r.end_reason) === "let") out.end_reason = "unknown";
  } else if (winner === "A" || winner === "B") {
    out.winner_team = winner;
    if ((endReason ?? r.end_reason) === "let") out.end_reason = "unknown";
  }
  if (endReason && !(winner === "let")) {
    if (endReason === "let") { out.winner_team = null; out.end_reason = "let"; }
    else out.end_reason = endReason;
  }
  return out;
}

/**
 * Apply result fields to a rally in place, marking them manual. Returns the override patch.
 * Every corrected field is written, even when equal to the old value: "confirmed by a human"
 * is information too (prov becomes manual, confidence 1).
 */
export function applyResult(r, fields) {
  r.prov = { ...(r.prov ?? {}) };
  for (const [k, v] of Object.entries(fields)) {
    r[k] = v;
    r.prov[k] = { source: "manual", confidence: 1 };
  }
  return { rallyId: r.id, set: { ...fields }, remove: [] };
}

/**
 * Drop the manual result of a rally: back to the pipeline values (match.pipelineResults,
 * recorded at load before any override). Returns the change (the override keys to remove).
 */
export function revertResult(match, r) {
  const keys = ["winner_team", "end_reason"].filter((k) => r.prov?.[k]?.source === "manual");
  const orig = match?.pipelineResults?.get?.(r.id);
  r.prov = { ...(r.prov ?? {}) };
  for (const k of keys) {
    r[k] = orig ? orig[k] : null;   // a rally created by an override has no pipeline value
    if (orig?.prov?.[k]) r.prov[k] = orig.prov[k]; else delete r.prov[k];
  }
  return { rallyId: r.id, set: {}, remove: keys };
}

/**
 * Apply a change to an override layer (a new object): merge `patch` (any override patch, e.g. a
 * rename), set the rally's fields, remove keys, drop empty records.
 */
export const PENDING = "_pending_remove";

export function applyChange(layer, { rallyId, set = {}, remove = [], patch = null }, { track = false } = {}) {
  let out = patch ? mergePatch(layer ?? {}, patch, { keepNulls: true }) : layer ?? {};
  out = mergePatch(out, Object.keys(set).length ? { rallies: { [rallyId]: set } } : {}, { keepNulls: true });
  const rec = out.rallies?.[rallyId];
  if (rec && remove.length) {
    const next = { ...rec };
    for (const k of remove) delete next[k];
    out.rallies = { ...out.rallies };
    if (Object.keys(next).length) out.rallies[rallyId] = next; else delete out.rallies[rallyId];
  }
  // The local layer remembers removals the server has not confirmed yet ("_" keys are
  // annotations, never applied as data): loadMatch strips them from overrides.json and the
  // next persist replays them. A later set of the same key cancels the pending removal.
  if (track && rallyId != null) {
    const pend = { ...(out[PENDING] ?? {}) };
    const keys = new Set(pend[rallyId] ?? []);
    for (const k of remove) keys.add(k);
    for (const k of Object.keys(set)) keys.delete(k);
    if (keys.size) pend[rallyId] = [...keys]; else delete pend[rallyId];
    if (Object.keys(pend).length) out[PENDING] = pend; else delete out[PENDING];
  }
  return out;
}

/** Delete the pending removals of a local layer from another layer (a new object). */
export function stripPending(layer, local) {
  const pend = local?.[PENDING];
  if (!layer || !pend) return layer;
  let out = layer;
  for (const [id, keys] of Object.entries(pend)) out = applyChange(out, { rallyId: id, remove: keys });
  return out;
}

/**
 * Save a change: into the localStorage layer first (never lost), then to the server. Plain
 * sets PATCH the whole local layer (earlier failed edits ride along); removals read
 * overrides.json, apply the local layer and the change, and PUT it back with If-Match
 * (retried once on a conflict). Resolves to { saved: "server" | "local", why? }.
 */
const queues = new Map();   // matchId -> promise: saves of one match run one at a time

export function persist(matchId, change, opts = {}) {
  const run = (queues.get(matchId) ?? Promise.resolve()).then(() => persistNow(matchId, change, opts));
  queues.set(matchId, run.catch(() => {}));
  return run;
}

function safeWrite(matchId, layer) {
  try { writeLocalOverrides(matchId, layer); return true; } catch { return false; }
}

/** A fetch that did not reach the server (network down, server stopped). */
class Unreachable extends Error {}

async function persistNow(matchId, change, { fetchImpl = globalThis.fetch } = {}) {
  const send = async (...args) => {
    try { return await fetchImpl(...args); } catch (e) { throw new Unreachable(e?.message ?? String(e)); }
  };
  const local = applyChange(readLocalOverrides(matchId) ?? { schema: "padel-overrides/1", match_id: matchId }, change, { track: true });
  const stored = safeWrite(matchId, local);
  const url = `${DATA_BASE}/${matchId}/overrides.json`;
  const why = (res) => res.status === 403 ? "the server refused it (only LAN / tailnet devices may save)"
    : res.status === 409 ? "overrides.json has a syntax error; fix it by hand" : `server said ${res.status}`;
  const failed = (w) => ({ saved: "local", why: stored ? w : `${w}; and this browser could not store it either` });
  try {
    let res;
    if (!local[PENDING]) {
      const { [PENDING]: _, ...body } = local;
      res = await send(url, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    } else {
      for (let attempt = 0; attempt < 2; attempt++) {
        const cur = await send(url, { cache: "no-store" });
        if (!cur.ok && cur.status !== 404) return failed(why(cur));
        const has = cur.ok && cur.status !== 204;   // 204: no overrides.json yet (server.js)
        const etag = has ? cur.headers.get("ETag") : null;
        const base = has ? await cur.json() : { schema: "padel-overrides/1", match_id: matchId };
        // The local layer holds this change and any edits that never reached the server.
        const { [PENDING]: _, ...data } = local;
        const next = stripPending(mergePatch(base, data, { keepNulls: true }), local);
        res = await send(url, { method: "PUT", body: JSON.stringify(next),
          headers: { "Content-Type": "application/json", "If-Match": etag ?? '"none"' } });
        if (res.status !== 412) break;
      }
    }
    if (res.ok) { safeWrite(matchId, null); return { saved: "server" }; }
    return failed(why(res));
  } catch (e) {
    if (e instanceof Unreachable) return failed("server not reachable");
    // Anything else is a bug or a bad server answer, not a network problem: say what it was.
    console.error("saving overrides failed", e);
    return failed(`save failed: ${e?.message ?? e}`);
  }
}

/** The result fields and their provenance, to undo a correction later. */
export function snapshotResult(r, fields = RESULT_KEYS) {
  const snap = { prov: {}, present: {} };
  for (const k of fields) {
    snap[k] = r[k] ?? null;
    snap.present[k] = k in r;
    snap.prov[k] = r.prov?.[k] ?? null;
  }
  return snap;
}

/**
 * Put a rally back to a snapshot in place. Returns the change that does the same on disk:
 * a field that was manual gets its old value back, a field that was not loses its override key.
 */
export function restoreResult(r, snap) {
  const change = { rallyId: r.id, set: {}, remove: [] };
  r.prov = { ...(r.prov ?? {}) };
  for (const k of Object.keys(snap.prov)) {
    if (snap.present?.[k] === false) delete r[k]; else r[k] = snap[k];
    if (snap.prov[k]) r.prov[k] = snap.prov[k]; else delete r.prov[k];
    if (snap.prov[k]?.source === "manual") change.set[k] = snap[k]; else change.remove.push(k);
  }
  return change;
}

/**
 * Rally fields the review queue writes (SCHEMA.md §5 "Hand-checked results"): the result,
 * the last hitter, and three fields only a person sets: error_type ("forced" | "unforced"),
 * not_a_point (true) and verified (true).
 */
export const REVIEW_FIELDS = ["winner_team", "end_reason", "last_hitter", "error_type", "not_a_point", "verified"];

/**
 * Remove manual fields of a rally in place (any REVIEW_FIELDS key): the result fields get the
 * pipeline's values back (match.pipelineResults), the others are deleted. Returns the change.
 */
export function removeFields(match, r, keys) {
  const orig = match?.pipelineResults?.get?.(r.id);
  r.prov = { ...(r.prov ?? {}) };
  for (const k of keys) {
    if (RESULT_KEYS.includes(k)) {
      r[k] = orig ? orig[k] : null;
      if (orig?.prov?.[k]) r.prov[k] = orig.prov[k]; else delete r.prov[k];
    } else { delete r[k]; delete r.prov[k]; }
  }
  return { rallyId: r.id, set: {}, remove: [...keys] };
}
