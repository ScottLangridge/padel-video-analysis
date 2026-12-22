// Match facts from the web: validate a match_config `phases` list (docs/SCHEMA.md §3.3, the shape
// pipeline/config.py phases() and fuse's score model read) and write it into
// data/<m>/match_config.json. The web app's only writer of match_config.json; the pipeline writes it
// through config.py save() (run.py new, sync-changeovers), never while the web holds the lock below
// (the server's lock is per process: a hand edit at the same moment can still race, as with any file).
"use strict";
const fsp = require("node:fs/promises");
const path = require("node:path");
const { atomicWrite, dataDir, withLock } = require("./files.js");
const { isObject } = require("./http.js");

/** pipeline/schema.py PHASE_KINDS (tests/server checks they agree). */
const PHASE_KINDS = ["warmup", "match", "practice"];
const BEST_OF = [1, 3, 5];
const FINAL_SET = ["set", "super_tiebreak"];
const PHASE_KEYS = new Set(["kind", "t0", "t1", "format", "complete", "note", "result"]);
const SLACK_S = 1;   // a time may sit this far past the video's end (rounding of "use current video time")

const num = (v) => typeof v === "number" && Number.isFinite(v);

/** The result the players give: {winner_team?, sets_won?: [A, B]}; error message or null. */
function badResult(r, bestOf) {
  if (!isObject(r)) return "result must be an object";
  for (const k of Object.keys(r)) if (!["winner_team", "sets_won", "source"].includes(k)) return `result: unknown field ${k}`;
  if (r.winner_team !== undefined && !["A", "B"].includes(r.winner_team)) return "result.winner_team must be A or B";
  if (r.sets_won !== undefined) {
    const s = r.sets_won, need = Math.floor(bestOf / 2) + 1;
    if (!Array.isArray(s) || s.length !== 2 || !s.every((x) => Number.isInteger(x) && x >= 0 && x <= need)) return "result.sets_won must be [sets of A, sets of B]";
    if (Math.max(...s) !== need || Math.min(...s) >= need) return `result.sets_won: the winner of a best-of-${bestOf} has ${need} sets, the loser fewer`;
    if (r.winner_team && s[r.winner_team === "A" ? 0 : 1] !== need) return "result.sets_won does not agree with result.winner_team";
  }
  if (r.source !== undefined && typeof r.source !== "string") return "result.source must be text";
  return null;
}

/** Validate a phases list against the video length (seconds, or null when unknown). Error message or null. */
function badPhases(phases, duration = null) {
  if (!Array.isArray(phases) || !phases.length || phases.length > 20) return "phases must be a list of 1 to 20 phases";
  let prev = -Infinity, matches = 0;
  for (const [i, ph] of phases.entries()) {
    const at = `phases[${i}]`;
    if (!isObject(ph)) return `${at} must be an object`;
    for (const k of Object.keys(ph)) if (!PHASE_KEYS.has(k)) return `${at}: unknown field ${k}`;
    if (!PHASE_KINDS.includes(ph.kind)) return `${at}.kind must be one of ${PHASE_KINDS.join(", ")}`;
    if (!num(ph.t0) || !num(ph.t1) || !(ph.t0 < ph.t1)) return `${at}: needs numbers t0 < t1`;
    if (ph.t0 < 0 || (duration != null && ph.t1 > duration + SLACK_S)) return `${at}: ${ph.t0}-${ph.t1} s is outside the video (0-${duration ?? "?"} s)`;
    if (ph.t0 < prev - 1e-6) return `${at} starts before the previous phase ends`;
    prev = ph.t1;
    if (ph.note !== undefined && !(typeof ph.note === "string" && ph.note.length <= 1000)) return `${at}.note must be text (at most 1000 characters)`;
    if (ph.kind !== "match") {
      if (ph.format !== undefined || ph.complete !== undefined || ph.result !== undefined) return `${at}: format, complete and result belong to a match phase`;
      continue;
    }
    matches++;
    let bestOf = 3;
    if (ph.format !== undefined) {
      if (!isObject(ph.format)) return `${at}.format must be an object`;
      for (const k of Object.keys(ph.format)) if (!["best_of", "final_set"].includes(k)) return `${at}.format: unknown field ${k}`;
      if (ph.format.best_of !== undefined && !BEST_OF.includes(ph.format.best_of)) return `${at}.format.best_of must be 1, 3 or 5`;
      if (ph.format.final_set !== undefined && !FINAL_SET.includes(ph.format.final_set)) return `${at}.format.final_set must be set or super_tiebreak`;
      bestOf = ph.format.best_of ?? 3;
    }
    if (ph.complete !== undefined && typeof ph.complete !== "boolean") return `${at}.complete must be true or false`;
    if (ph.result !== undefined) {
      const bad = badResult(ph.result, bestOf);
      if (bad) return `${at}.${bad}`;
    }
  }
  if (!matches) return "phases: no match phase";
  return null;
}

/** The phases rounded to 0.1 s (times from a video element have many decimals), in order. */
const tidy = (phases) => phases.map((ph) => ({ ...ph, t0: Math.round(ph.t0 * 10) / 10, t1: Math.round(ph.t1 * 10) / 10 }));

/**
 * Write `phases` into data/<m>/match_config.json (validated against the config's video length).
 * Returns { ok: true, phases } or { error: [status, message] }.
 */
function writePhases(m, phases) {
  const dir = dataDir(m), file = path.join(dir, "match_config.json");
  return withLock(`${m}/match_config`, async () => {
    let cfg;
    try { cfg = JSON.parse(await fsp.readFile(file, "utf8")); } catch (e) {
      return { error: e.code === "ENOENT" ? [404, "No such match (no match_config.json)"] : [409, "match_config.json is not valid JSON; fix it by hand first"] };
    }
    if (!isObject(cfg)) return { error: [409, "match_config.json is not an object"] };
    const duration = cfg.video?.source?.duration ?? null;
    const clean = Array.isArray(phases) ? tidy(phases.filter(isObject).length === phases.length ? phases : [null]) : phases;
    const bad = badPhases(clean, num(duration) ? duration : null);
    if (bad) return { error: [400, bad] };
    cfg.phases = clean;
    await atomicWrite(dir, "match_config.json", JSON.stringify(cfg, null, 1) + "\n");
    return { ok: true, phases: clean };
  });
}

module.exports = { PHASE_KINDS, BEST_OF, FINAL_SET, badPhases, writePhases };
