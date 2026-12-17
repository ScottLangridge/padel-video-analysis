// Helpers of the analysis test suites (tests/analyses/*.mjs) on top of tests/lib/harness.mjs
// (root, check / pass / done, match loading): number helpers and the degraded fixture recipe.
// Plain node, no dependencies.

export const isNum = (x) => typeof x === "number" && Number.isFinite(x);
export const near = (a, b, eps = 1e-6) => Math.abs(a - b) <= eps;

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
