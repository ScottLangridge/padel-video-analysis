// Review queue: pure logic (no DOM). Which rallies to check, the clip of each, what a key
// press writes, and what has been checked or changed. views/review.js is the UI.
//
// An answer is { set, remove } over the rally fields corrections.js REVIEW_FIELDS:
// winner_team, end_reason, last_hitter, error_type ("forced" | "unforced"), not_a_point (true),
// verified (true). SCHEMA.md §5 "Hand-checked results" defines them; ui/results.js
// writeRallyFields applies one in place and saves it to overrides.json.
import { isPoint, rallyTeamOf } from "../model.js";
import { winnerConfidence, isManual } from "../confidence.js";

/** End reasons that are an error by the last hitter (SCHEMA.md §5). */
export const ERROR_REASONS = ["error", "net", "out_back", "out_left", "out_right", "double_fault"];

/** Unsure queue: rallies whose winner confidence is below this (or that have no winner). */
export const UNSURE_BELOW = 0.9;

export const QUEUES = [
  { id: "lost", label: "Points I lost", needsPlayer: true },
  { id: "errors", label: "My errors", needsPlayer: true },
  { id: "unsure", label: "Unsure winners" },
  { id: "all", label: "All rallies in order" },
  { id: "flagged", label: "Flagged by the pipeline" },
];

/** Clip timing: the last TAIL s of the rally (or all of it), then POST s after its end. */
export const CLIP = { tail: 6, post: 1.5, pre: 0.5 };

const other = (t) => (t === "A" ? "B" : t === "B" ? "A" : null);
const decided = (r) => r?.winner_team === "A" || r?.winner_team === "B";

/** A player's pair in this rally (line-ups may rotate). */
export function teamOf(match, r, pid) {
  if (!pid) return null;
  return rallyTeamOf(r, pid, match.index?.players?.get(pid)?.team ?? (match.players ?? []).find((p) => p.id === pid)?.team);
}

// ---------------------------------------------------------------------------
// Pipeline flags: why the pipeline doubts a rally
// ---------------------------------------------------------------------------

const CONTRADICTION_FLAGS = {
  winner_conflicts_game_scoring: "Winner conflicts with the game score",
  astra_winner_contradicts_end_reason: "Video model's winner contradicts its end reason",
  winner_inconsistent_with_end_reason: "Winner inconsistent with the end reason",
  map_winner_differs_from_posterior: "Score path and posterior disagree",
  last_hitter_differs_from_last_hit: "Last hitter is not the last hit",
  same_team_consecutive_hits: "Same pair hit twice in a row",
  adjudicated_real_point_not_placed: "Real point the score could not place",
};

/**
 * Why the pipeline doubts this rally: [{ kind: "not_point" | "over" | "contradiction", label }].
 * Read from the pipeline's own fields (ext.flags, ext.score, ext.end_trim, ext.ending, and the
 * pipeline's winner when given), so a correction does not make a rally leave the flagged queue.
 */
export function pipelineFlags(r, pipelineResult = null) {
  const ext = r?.ext ?? {};
  const flags = Array.isArray(ext.flags) ? ext.flags : [];
  const out = [];
  if (flags.includes("adjudicated_not_a_point")) out.push({ kind: "not_point", label: "Judged not a point" });
  else if (ext.score?.map_not_a_point) out.push({ kind: "not_point", label: "Score model: not a point" });
  else if (flags.includes("suspected_not_a_point")) out.push({ kind: "not_point", label: "Suspected not a point" });
  const orig = pipelineResult ?? r;   // the pipeline's winner (match.pipelineResults), not a correction
  if (!decided(orig) && orig.end_reason !== "let" && !out.length) out.push({ kind: "not_point", label: "No winner" });
  if (/over before its clip/.test(ext.end_trim?.note ?? "")) out.push({ kind: "over", label: "Point already over when its clip starts" });
  if (ext.ending?.how === "unclear") out.push({ kind: "over", label: "Ending unclear (players relaxed / feeding?)" });
  for (const f of flags) if (CONTRADICTION_FLAGS[f]) out.push({ kind: "contradiction", label: CONTRADICTION_FLAGS[f] });
  if (ext.ending?.consistent === false) out.push({ kind: "contradiction", label: "Ending contradicts the result" });
  return out;
}

// ---------------------------------------------------------------------------
// Queue builders
// ---------------------------------------------------------------------------

/**
 * The rallies of one queue, as [{ id, why: [label] }]. kind: a QUEUES id; player: a player id
 * (lost, errors). The list is a snapshot: the UI keeps it while answers change the rallies.
 */
export function buildQueue(match, kind, { player = null } = {}) {
  const rallies = [...(match.rallies ?? [])].sort((a, b) => a.start_t - b.start_t);
  const conf = (r) => winnerConfidence(r);
  switch (kind) {
    case "lost": {
      if (!player) return [];
      return rallies.filter((r) => isPoint(r) && decided(r) && teamOf(match, r, player) && r.winner_team !== teamOf(match, r, player))
        .map((r) => ({ id: r.id, why: [r.last_hitter === player && ERROR_REASONS.includes(r.end_reason) ? "your error" : "lost"] }));
    }
    case "errors": {
      if (!player) return [];
      return rallies.filter((r) => isPoint(r) && r.last_hitter === player && (ERROR_REASONS.includes(r.end_reason) || r.error_type))
        .map((r) => ({ id: r.id, why: [r.error_type ? `${r.error_type} error` : "error"] }));
    }
    case "unsure": {
      const items = rallies.filter((r) => !r.verified && (!decided(r) ? r.end_reason !== "let" : (conf(r) ?? 0) < UNSURE_BELOW));
      return items.map((r) => ({ id: r.id, c: decided(r) ? conf(r) ?? 0 : -1 }))
        .sort((a, b) => a.c - b.c)
        .map(({ id, c }) => ({ id, why: [c < 0 ? "no winner" : `winner ${Math.round(c * 100)}% sure`] }));
    }
    case "flagged":
      return rallies.map((r) => ({ id: r.id, why: pipelineFlags(r, match.pipelineResults?.get?.(r.id)).map((f) => f.label) })).filter((x) => x.why.length);
    case "all":
      return rallies.map((r) => ({ id: r.id, why: [] }));
    default:
      return [];
  }
}

/** The clip of a rally: its last CLIP.tail s (or all of it) plus CLIP.post s. */
export function clipFor(match, r, { whole = false } = {}) {
  const dur = match.video?.source?.duration ?? Infinity;
  const start = Math.max(0, r.start_t - CLIP.pre);
  const t0 = whole ? start : Math.max(start, r.end_t - CLIP.tail);
  return { t0, t1: Math.min(dur, r.end_t + CLIP.post), rally_id: r.id };
}

// ---------------------------------------------------------------------------
// Answers
// ---------------------------------------------------------------------------

/**
 * What a key writes. key: "A" | "B" (won by that pair), "unforced" | "forced" (an error by the
 * last hitter), "winner" (a winner by the last hitter), "not_point", "hitter" (arg: player id),
 * "skip". Returns { set, remove, advance } or { error } when the answer needs a last hitter.
 * Every answer but "hitter" and "skip" marks the rally verified.
 */
export function answerFields(match, r, key, arg = null) {
  const clearNap = r.not_a_point === true ? ["not_a_point"] : [];
  const lh = r.last_hitter ?? null;
  const lhTeam = teamOf(match, r, lh);
  switch (key) {
    case "A": case "B": {
      const set = { winner_team: key, verified: true };
      if (r.end_reason === "let") set.end_reason = "unknown";
      return { set, remove: clearNap, advance: true };
    }
    case "unforced": case "forced": case "winner": {
      if (!lhTeam) return { error: "Who hit last? Press H, then 1–4 first." };
      const set = key === "winner"
        ? { winner_team: lhTeam, end_reason: "winner", last_hitter: lh, verified: true }
        : { winner_team: other(lhTeam), end_reason: ERROR_REASONS.includes(r.end_reason) ? r.end_reason : "error",
            error_type: key, last_hitter: lh, verified: true };
      const remove = [...clearNap];
      if (key === "winner" && "error_type" in r) remove.push("error_type");
      return { set, remove, advance: true };
    }
    case "not_point": {
      const remove = "error_type" in r ? ["error_type"] : [];
      return { set: { not_a_point: true, winner_team: null, verified: true }, remove, advance: true };
    }
    case "hitter":
      if (!arg) return { error: "No such player" };
      return { set: { last_hitter: arg }, remove: [], advance: false };
    case "skip":
      return { set: {}, remove: [], advance: true };
    default:
      return { error: `Unknown answer ${key}` };
  }
}

/** A short contradiction in the rally's current data, or null (shown next to the result). */
export function inconsistency(match, r) {
  if (!decided(r) || !r.last_hitter) return null;
  const t = teamOf(match, r, r.last_hitter);
  if (!t) return null;
  if (ERROR_REASONS.includes(r.end_reason) && t === r.winner_team) return "an error by the last hitter, yet their pair won";
  if (r.end_reason === "winner" && t !== r.winner_team) return "a winner by the last hitter, yet the other pair won";
  return null;
}

/** The last hitter the shots give (what the pipeline would say without a manual value). */
function derivedLastHitter(r) {
  const s = r.shots?.length ? r.shots[r.shots.length - 1] : null;
  return s?.player ?? s?.hit?.player ?? null;
}

/** Fields whose current value differs from the pipeline's: [] when the pipeline was right. */
export function changedFields(match, r) {
  const p = match.pipelineResults?.get?.(r.id);
  if (!p) return [];
  if (r.not_a_point === true) return decided(p) ? ["not_a_point"] : [];
  const out = [];
  if ((r.winner_team ?? null) !== (p.winner_team ?? null)) out.push("winner_team");
  if ((r.end_reason ?? null) !== (p.end_reason ?? null)) out.push("end_reason");
  if (isManual(r, "last_hitter") && r.last_hitter !== derivedLastHitter(r)) out.push("last_hitter");
  return out;
}

/** Counts for the progress bar: { total, verified, changed, skipped, done }. */
export function progress(match, ids, skipped = new Set()) {
  let verified = 0, changed = 0, skip = 0;
  for (const id of ids) {
    const r = match.index.rallies.get(id);
    if (!r) continue;
    if (r.verified === true) {
      verified++;
      if (changedFields(match, r).length) changed++;
    } else if (skipped.has(id)) skip++;
  }
  return { total: ids.length, verified, changed, skipped: skip, done: verified + skip };
}

/** First item at or after `from` that is neither verified nor skipped (wraps), or -1. */
export function nextOpen(match, ids, from, skipped = new Set()) {
  for (let k = 0; k < ids.length; k++) {
    const i = (from + k) % ids.length;
    const r = match.index.rallies.get(ids[i]);
    if (r && r.verified !== true && !skipped.has(ids[i])) return i;
  }
  return -1;
}

// ---------------------------------------------------------------------------
// Session (localStorage): the queue, its position and skips survive a reload
// ---------------------------------------------------------------------------

const SESSION_KEY = (matchId) => `padel.review.v1.${matchId}`;
export const sessionId = (kind, player) => (QUEUES.find((q) => q.id === kind)?.needsPlayer ? `${kind}:${player ?? ""}` : kind);

export function loadSession(matchId, storage = globalThis.localStorage) {
  try {
    const s = JSON.parse(storage?.getItem(SESSION_KEY(matchId)) ?? "null");
    if (s && typeof s === "object" && s.sessions && typeof s.sessions === "object") return s;
  } catch { /* ignore */ }
  return { kind: "unsure", player: null, whole: false, sessions: {} };
}

export function saveSession(matchId, session, storage = globalThis.localStorage) {
  try { storage?.setItem(SESSION_KEY(matchId), JSON.stringify(session)); } catch { /* full or blocked */ }
}

/**
 * The queue of a session entry, kept stable across reloads: the stored ids that still exist,
 * else a fresh build. Returns { ids, why, pos, skipped }.
 */
export function restoreQueue(match, session, kind, player) {
  const saved = session.sessions?.[sessionId(kind, player)];
  const fresh = buildQueue(match, kind, { player });
  const why = new Map(fresh.map((x) => [x.id, x.why]));
  if (saved && Array.isArray(saved.ids)) {
    const ids = saved.ids.filter((id) => match.index.rallies.has(id));
    if (ids.length) {
      const pos = Math.max(0, Math.min(ids.length - 1, ids.indexOf(saved.at) >= 0 ? ids.indexOf(saved.at) : saved.pos ?? 0));
      return { ids, why, pos, skipped: new Set((saved.skipped ?? []).filter((id) => ids.includes(id))) };
    }
  }
  return { ids: fresh.map((x) => x.id), why, pos: 0, skipped: new Set() };
}
