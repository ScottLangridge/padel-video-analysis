// Shared scaffolding of the analysis test suites (tests/analyses/*.mjs): the repo root, a check
// counter with its summary line and exit code, number helpers, match loading and the degraded
// fixture recipe. Plain node, no dependencies.
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

export const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");

let failures = 0, passes = 0;
/** Count a check; print FAIL and the message when it does not hold. */
export function check(cond, msg) { if (cond) passes++; else { failures++; console.error(`  FAIL ${msg}`); } }
/** Count a pass without a condition (a step that did not throw). */
export function pass() { passes++; }
/** Print "N passed, M failed" (after a blank line unless blankLine: false) and exit 1 on a failure. */
export function done({ blankLine = true } = {}) {
  console.log(`${blankLine ? "\n" : ""}${passes} passed, ${failures} failed`);
  process.exit(failures ? 1 : 0);
}

export const isNum = (x) => typeof x === "number" && Number.isFinite(x);
export const near = (a, b, eps = 1e-6) => Math.abs(a - b) <= eps;

/** Does data/<id>/match.json exist? */
export const hasMatch = (id) => existsSync(path.join(root, "data", id, "match.json"));

/** data/<id>: { raw: match.json, tracks: tracks.json groups or null }. */
export function loadMatch(id) {
  const dir = path.join(root, "data", id);
  const raw = JSON.parse(readFileSync(path.join(dir, "match.json"), "utf8"));
  const tracks = existsSync(path.join(dir, "tracks.json")) ? JSON.parse(readFileSync(path.join(dir, "tracks.json"), "utf8")).groups : null;
  return { raw, tracks };
}

/**
 * A degraded copy of a raw match: no tracks or sidecars, null courts / times, unknown and
 * missing hitters, nulled winners, servers and scores, unknown end reasons, outcomes and types.
 * nullPx: also null every 5th event's pixel position; badScores: every 5th rally gets an
 * unreadable score_before ({ points: ["??"] }) unless the every-9th null applies.
 */
export function degrade(raw, { nullPx = false, badScores = false } = {}) {
  const deg = structuredClone(raw);
  deg.tracks = null; deg.sidecars = {};
  deg.events.forEach((ev, i) => {
    if (i % 3 === 0) ev.court = null;
    if (nullPx && i % 5 === 0) ev.px = null;
    if (ev.type === "hit" && i % 7 === 0) ev.player = null;
    if (ev.type === "hit" && i % 11 === 0) ev.player = "P9";
    if (i % 13 === 0) ev.t = null;
  });
  deg.rallies.forEach((r, i) => {
    if (i % 2) r.sides = null;
    if (i % 3 === 0) { r.winner_team = null; r.server = null; r.serving_team = null; r.last_hitter = null; }
    if (i % 4 === 0) r.end_reason = "unknown";
    if (badScores && i % 5 === 0) r.score_before = { points: ["??"] };
    if (i % 9 === 0) r.score_before = null;
  });
  deg.shots.forEach((s, i) => { if (i % 4 === 0) s.outcome = null; if (i % 6 === 0) s.type = "unknown"; });
  return deg;
}
