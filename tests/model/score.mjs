// Score tally (web/js/score.js, port pipeline/score.py): padel rules, exact reproduction of
// fuse's score without corrections, corrections reaching score_before, and Python/JS parity.
// Exact values are checked on synthetic fixtures only; on the real match (whose values change with
// every fuse run) only invariants, with rallies picked from the data.
//   node tests/model/score.mjs        (needs python3 on PATH)
import { readFileSync, existsSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { applyOverrides, normalise, buildModel, upgrade, isPoint } from "../../web/js/model.js";
import { applyResult, revertResult } from "../../web/js/corrections.js";
import * as S from "../../web/js/score.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const load = (id) => upgrade(JSON.parse(readFileSync(path.join(root, `data/${id}/match.json`), "utf8")));
const REAL = "court7_2026-12-16";
// The real match is optional (data/ may hold only the synthetic one): its checks are skipped then.
const real = existsSync(path.join(root, `data/${REAL}/match.json`)) ? load(REAL) : null, syn = load("synthetic");
if (!real) console.log(`real match (${REAL}) not present: its checks are skipped`);

let fails = 0, passes = 0;
const check = (c, msg) => { if (c) passes++; else { fails++; console.error(`  FAIL ${msg}`); } };
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/** Play winners from a state; returns the states before each point and the end state. */
function play(seq, golden, s = [0, 0, 0, 0]) {
  const before = [];
  for (const w of seq) { before.push(s); s = S.point(s, w, golden); }
  return { before, end: s };
}

// --- padel rules
console.log("rules");
{
  // advantage: 40-40 -> AD -> deuce -> AD -> game
  const { before, end } = play("AAABBBABAA", false);
  check(eq(S.label(before[6]), ["40", "40"]) && eq(S.label(before[7]), ["AD", "40"]) && eq(S.label(before[8]), ["40", "40"]), "deuce / advantage labels");
  check(eq(end, [1, 0, 0, 0]), `advantage game ends at the second point in a row (${end})`);
  // golden point: 40-40, the next point wins the game
  const g = play("AAABBBB", true);
  check(eq(g.end, [0, 1, 0, 0]), "golden point decides the game at 40-40");
  check(eq(S.point([0, 0, 3, 3], "B", false), [0, 0, 3, 4]), "without golden point 40-40 goes to advantage");
  // set end: 6-4 ends the set, 6-5 does not, 7-5 does
  check(S.point([5, 4, 3, 0], "A", false) === S.DONE, "6-4 ends the set");
  check(eq(S.point([5, 5, 3, 0], "A", false), [6, 5, 0, 0]), "6-5 does not end the set");
  check(S.point([6, 5, 3, 0], "A", false) === S.DONE, "7-5 ends the set");
  check(eq(S.gamesAfter([6, 5, 3, 0], "A", false), [7, 5]), "games after the set point");
  // tie-break at 6-6: first to 7 by 2, integers, server changes after 1 then every 2 points
  const tb = play("ABABABABABABAA", false, [6, 6, 0, 0]);
  check(eq(S.label(tb.before[1]), [1, 0]) && tb.end === S.DONE, "tie-break counts integers and ends 8-6");
  check(eq(S.point([6, 6, 6, 5], "A", true), S.DONE) && eq(S.point([6, 6, 6, 6], "A", true), [6, 6, 7, 6]), "tie-break needs 2 clear points (golden point does not apply)");
  check(eq(S.point([6, 6, 9, 10], "A", false), [6, 6, 6, 6]), "a long tie-break is shifted down (parity kept)");
  check(eq(S.gamesAfter([6, 6, 6, 4], "A", false), [7, 6]), "tie-break win is 7-6");
  check([0, 1, 2, 3, 4].map((n) => S.serverIndex([6, 6, n, 0])).join() === "0,1,1,2,2", "tie-break server rotation");
  check(eq(S.parseScore({ games: [1, 2], points: ["AD", "40"] }), [1, 2, 4, 3]) && S.parseScore({ games: [1, 2], points: ["AD", "AD"] }) === null, "parseScore");
  check(S.goldenForSet({ golden_point: true, golden_point_by_set: { 3: false } }, 3) === false
    && S.goldenForSet({ golden_point: true, ext: { golden_point_by_set: { 1: true } } }, 2) === true
    && S.goldenForSet(null, 1) === false, "golden point per set (field, legacy ext, default)");
}

// --- a pure tally (no pipeline score): sets, serving team, set boundaries
console.log("tally");
{
  const items = [];
  let n = 0;
  const add = (set, ws, st) => { for (const w of ws) items.push({ id: `X${++n}`, set, act: w, serving_team: st, score_before: null }); };
  add(0, "AAAA".repeat(6), "B");            // 6-0 to A, B serves first
  add(1, "BBBB".repeat(5) + "AAAA".repeat(5) + "BBBB".repeat(2), "A");   // 5-7
  const plan = S.buildPlan(items, { format: { golden_point: true } });
  const t = S.tally(plan, items.map((x) => ({ id: x.id, act: x.act })));
  check(eq(t.sets.map((s) => s.games), [[6, 0], [5, 7]]) && t.sets.every((s) => s.finished), `sets 6-0 5-7 (${JSON.stringify(t.sets)})`);
  check(t.rallies.get("X1").score_before.serving_team === "B" && t.rallies.get("X5").score_before.serving_team === "A", "serving team alternates per game");
  check(eq(t.rallies.get("X25").score_before.sets, [[6, 0]]) && eq(t.rallies.get("X25").score_before.games, [0, 0]), "second set starts at 0-0 with the first set completed");
  check(eq(t.rallies.get("X4").score_after.games, [1, 0]), "score_after of a game point");
}

// --- phantom points: fuse-style scores that jump over points nobody saw (synthetic; the real
// match has none since the adjudication pass)
console.log("phantom points");
{
  const sb = (sets, games, points, st) => ({ sets, games, points, serving_team: st });
  const items = [
    { id: "P1", act: "A", score_before: sb([], [0, 0], ["0", "0"], "A") },
    { id: "P2", act: "A", score_before: sb([], [0, 0], ["30", "0"], "A") },     // 1 phantom (A) before
    { id: "P3", act: "A", score_before: sb([], [0, 0], ["40", "0"], "A") },
    { id: "P4", act: "B", score_before: sb([], [1, 0], ["0", "15"], "B") },     // after P3's game: 1 phantom (B) in the new game
    { id: "P5", act: "B", score_before: sb([], [1, 0], ["0", "30"], "B") },
    { id: "P6", act: "A", score_before: sb([], [1, 0], ["30", "40"], "B") },    // 2 phantoms (A, A)
    { id: "P7", act: "B", score_before: sb([], [3, 0], ["0", "0"], "B") },      // unexplained jump: re-anchor
  ];
  const plan = S.buildPlan(items, { format: { golden_point: false } });
  const ph = plan.flatMap((p) => p.segments.flatMap((g) => g.points.filter((x) => x.phantom).map((x) => x.phantom))).join("");
  check(ph === "ABAA", `phantom winners replayed from the score jumps (${ph})`);
  const t = S.tally(plan, items.map((x) => ({ id: x.id, act: x.act })));
  check(items.every((x) => eq(t.rallies.get(x.id).score_before, x.score_before)), "tally with phantoms reproduces the scores");
  check(t.rallies.get("P7").reanchored && !t.rallies.get("P6").reanchored, "an unexplained jump re-anchors");
  // a correction before phantoms keeps them: P5 to A -> 15-30, then the 2 phantoms -> 40-30 at P6
  const t2 = S.tally(plan, items.map((x) => ({ id: x.id, act: x.id === "P5" ? "A" : x.act })));
  check(eq(t2.rallies.get("P6").score_before.points, ["40", "30"]), `phantoms stay counted after a correction (${JSON.stringify(t2.rallies.get("P6").score_before.points)})`);
  // points missed after a set's last rally: from setFinals
  const fin = S.buildPlan(items.slice(0, 2), { format: { golden_point: false }, setFinals: [[1, 0]] });
  check(fin[0].segments.flatMap((g) => g.points).filter((x) => x.phantom).map((x) => x.phantom).join("") === "AA", "set-end phantoms from the set's final games");
}

// --- fuse's score is reproduced exactly without corrections
console.log("reproduces fuse");
for (const [id, m] of [[REAL, real], ["synthetic", syn]].filter(([, x]) => x)) {
  const snap = S.pipelineSnapshot(m);
  const t = S.tally(S.buildPlan(snap.rallies, { format: m.format, setFinals: snap.setFinals }), snap.rallies);
  const bad = m.rallies.filter((r) => !eq(t.rallies.get(r.id)?.score_before ?? null, r.score_before ?? null));
  check(bad.length === 0, `${id}: every score_before reproduced (${bad.length} differ, first ${bad[0]?.id})`);
  check([...t.rallies.values()].every((x) => !x.reconciled && !x.reanchored), `${id}: nothing reconciled or re-anchored`);
  const bm = buildModel({ ...m, tracks: null });
  check(bm.rallies.every((r, i) => eq(r.score_before ?? null, m.rallies[i].score_before ?? null) && eq(r.prov?.score_before ?? null, m.rallies[i].prov?.score_before ?? null)), `${id}: buildModel keeps the pipeline's score`);
}
if (real) {
  const fs = real.ext.fuse.score.sets.map((s) => s.games);
  const snap = S.pipelineSnapshot(real);
  const t = S.tally(S.buildPlan(snap.rallies, { format: real.format, setFinals: snap.setFinals }), snap.rallies);
  check(eq(t.sets.map((s) => s.games), fs), `set results equal fuse's (${JSON.stringify(t.sets.map((s) => s.games))})`);
  // the legacy place of the per-set format gives the same plan
  const legacy = { ...real.format, golden_point_by_set: undefined, ext: { golden_point_by_set: real.format.golden_point_by_set } };
  check(eq(S.buildPlan(snap.rallies, { format: legacy, setFinals: snap.setFinals }), S.buildPlan(snap.rallies, { format: real.format, setFinals: snap.setFinals })), "format.ext.golden_point_by_set still read");
}

// --- corrections, exact values on synthetic fixtures: the synthetic match (advantage scoring) and
// a golden-point fixture built from it (same rallies, R019 made a non-point, scores re-tallied)
console.log("corrections: synthetic fixtures");
const withLayer = (m, layer) => buildModel({ ...m, tracks: null }, { overrides: [layer] });
const R = (m, id) => m.rallies.find((r) => r.id === id);
const isTeam = (t) => t === "A" || t === "B";
/** A fuse-like fixture: the match's rallies with new winners / format and score_before re-tallied. */
function refit(m, format, winners = {}) {
  const rallies = m.rallies.map((r) => {
    const w = r.id in winners ? winners[r.id] : r.winner_team;
    return { ...r, winner_team: w, ext: { ...(r.ext ?? {}), score: { map_winner: w, map_not_a_point: !isTeam(w) } } };
  });
  const items = rallies.map((r) => ({ id: r.id, set: 0, act: isTeam(r.winner_team) ? r.winner_team : "skip", serving_team: rallies[0].serving_team, score_before: null }));
  const t = S.tally(S.buildPlan(items, { format }), items);
  for (const r of rallies) r.score_before = t.rallies.get(r.id).score_before;
  return { ...m, format, rallies, ext: { ...(m.ext ?? {}), fuse: { ...(m.ext?.fuse ?? {}), score: { sets: t.sets.map((s) => ({ games: s.games })) } } } };
}
const gold = refit(syn, { golden_point: true }, { R019: null });
{
  // fixture: winners A A B A B A | B B A A A B A | A A A A | A - B A B A A | ... (golden point)
  check(eq(R(gold, "R013").score_before.points, ["40", "40"]) && R(gold, "R013").winner_team === "A" && eq(R(gold, "R014").score_before.games, [2, 0]), "golden fixture: R013 at 40-40, A won the game");
  const m = withLayer(gold, { rallies: { R013: { winner_team: "B" } } });
  check(eq(R(m, "R014").score_before.games, [1, 1]) && eq(R(m, "R014").score_before.points, ["0", "0"]), `golden point flip changes the game (R014 ${JSON.stringify(R(m, "R014").score_before)})`);
  check(eq(R(m, "R040").score_before.games, [4, 3]), `later games shift (R040 ${JSON.stringify(R(m, "R040").score_before.games)})`);
  check(["R007", "R010", "R013"].every((id) => R(m, id).prov.score_before.source === "recomputed" && R(m, id).prov.score_before.confidence >= S.MANUAL_GAME_CONFIDENCE), "the corrected game's score is high confidence");
  check(eq(R(gold, "R020").score_before, R(gold, "R019").score_before), "golden fixture: the non-point R019 leaves the score unchanged");
  const nap = withLayer(gold, { rallies: { R019: { winner_team: "B" } } });
  check(eq(R(nap, "R020").score_before.points, ["15", "15"]), "a manual winner on a non-point counts it");
  const let_ = withLayer(gold, { rallies: { R020: { winner_team: null, end_reason: "let" } } });
  check(eq(R(let_, "R021").score_before.points, ["15", "0"]), `a manual let removes the point (R021 ${JSON.stringify(R(let_, "R021").score_before.points)})`);
}
{
  // advantage (the synthetic match): R014 at AD-40, A won the game; B instead -> deuce at the boundary
  check(eq(R(syn, "R014").score_before.points, ["AD", "40"]) && R(syn, "R014").winner_team === "A", "fixture: R014 at AD-40, A won it");
  const m = withLayer(syn, { rallies: { R014: { winner_team: "B" } } });
  check(eq(R(m, "R015").score_before.games, [2, 0]) && R(m, "R014").prov.score_before.confidence <= S.RECONCILED_CONFIDENCE
    && R(m, "R007").prov.score_before.confidence <= S.RECONCILED_CONFIDENCE && R(m, "R015").prov?.score_before?.source !== "recomputed",
    "AD-40 lost is deuce: the unfinished game is reconciled to fuse's winner, the next game untouched");
  // R012 at 40-30 (B won it); A instead finishes the game early: the rest of fuse's game is a new game
  const e = withLayer(syn, { rallies: { R012: { winner_team: "A" } } });
  check(eq(R(e, "R013").score_before.games, [2, 0]) && eq(R(e, "R013").score_before.points, ["0", "0"]), "early game end: the rest of fuse's game is a new game");
  check(eq(R(e, "R015").score_before.games, [2, 0]), "an unfinished overflow game does not count");
  // revert in place (the UI path): the pipeline's values come back; applying in place = reloading
  revertResult(e, R(e, "R012"));
  S.rescore(e, e.pipelineScore);
  check(e.rallies.every((r) => eq(r.score_before, R(syn, r.id).score_before) && eq(r.prov.score_before, R(syn, r.id).prov?.score_before)), "revert restores the pipeline's score");
  applyResult(R(e, "R012"), { winner_team: "A" });
  S.rescore(e, e.pipelineScore);
  const e2 = withLayer(syn, { rallies: { R012: { winner_team: "A" } } });
  check(e.rallies.every((r) => eq(r.score_before, R(e2, r.id).score_before)), "in-place correction = reload with the override");
  const del = withLayer(syn, { rallies: { R002: null } });
  check(eq(R(del, "R003").score_before.points, ["15", "0"]) && del.rallies.length === syn.rallies.length - 1, "a deleted rally's point is gone");
  const add = withLayer(syn, { rallies: { R900: { start_t: R(syn, "R002").end_t + 0.5, end_t: R(syn, "R002").end_t + 1, winner_team: "B", end_reason: "winner" } } });
  check(eq(R(add, "R900").score_before.points, ["30", "0"]) && eq(R(add, "R003").score_before.points, ["30", "15"]), "an added rally joins its game");
}

// --- corrections on the real match: invariants only (fuse re-runs change its values)
console.log("corrections: real match invariants");
if (real) {
  const orig = new Map(real.rallies.map((r) => [r.id, r]));
  const setOf = (r) => r.score_before?.sets?.length ?? null;
  const gameOf = (r) => (r.score_before ? `${setOf(r)}:${r.score_before.games.join("-")}` : null);
  const order = new Map(real.rallies.map((r, i) => [r.id, i]));
  const points = real.rallies.filter((r) => isTeam(S.pipelineAct(r)) && r.score_before);
  const snap = S.pipelineSnapshot(real);
  const plan = S.buildPlan(snap.rallies, { format: real.format, setFinals: snap.setFinals });
  const bad = [];
  let nRec = 0;
  for (const p of points) {
    // the tally alone (fast) for every point; buildModel (prov, confidence) for every 15th
    const flip = p.winner_team === "A" ? "B" : "A";
    const t = S.tally(plan, snap.rallies.map((r) => ({ id: r.id, act: r.id === p.id ? flip : r.act })));
    const g = gameOf(p), set = setOf(p);
    const rec = real.rallies.some((r) => gameOf(r) === g && t.rallies.get(r.id).reconciled);
    nRec += rec;
    for (const o of real.rallies) {
      if (!o.score_before || gameOf(o) === g) continue;
      const a = o.score_before, b = t.rallies.get(o.id).score_before;
      if (order.get(o.id) < order.get(p.id)) { if (!eq(a, b)) bad.push(`${p.id}: earlier ${o.id}`); continue; }
      if (b === null) { if (setOf(o) !== set) bad.push(`${p.id}: ${o.id} null in a later set`); continue; }   // the flip ended the set
      if (!eq(a.points, b.points)) bad.push(`${p.id}: ${o.id} points`);
      else if (setOf(o) > set && !eq(a.games, b.games)) bad.push(`${p.id}: ${o.id} later set games`);
      // a game finished early can make a second game out of the rest of fuse's game (reconciled):
      // then the later games of the set and their servers may shift; otherwise only who won it
      else if (!rec && setOf(o) === set && (a.serving_team !== b.serving_team || a.games[0] + a.games[1] !== b.games[0] + b.games[1]
        || Math.abs(a.games[0] - b.games[0]) > 1)) bad.push(`${p.id}: ${o.id} games/server`);
    }
    if (order.get(p.id) % 15 === 0) {
      const m = withLayer(real, { rallies: { [p.id]: { winner_team: flip } } });
      for (const r of m.rallies) {
        const o = orig.get(r.id), x = t.rallies.get(r.id), c = r.prov?.score_before;
        if (!eq(r.score_before ?? null, x ? x.score_before : o.score_before ?? null)) bad.push(`${p.id}: buildModel ${r.id} differs from the tally`);
        if (o.score_before && gameOf(o) === g && !(c?.source === "recomputed" && (c.confidence >= S.MANUAL_GAME_CONFIDENCE || c.confidence <= S.RECONCILED_CONFIDENCE)))
          bad.push(`${p.id}: ${r.id} prov`);
      }
    }
  }
  check(points.length > 0 && bad.length === 0, `flipping any of ${points.length} real points (${nRec} reconciled) leaves earlier scores, later points and later sets alone (${bad.length} violations, first ${bad.slice(0, 3)})`);
  // non-points (fuse's path skipped them) never change the score, and deleting one changes nothing
  const skips = real.rallies.filter((r, i) => r.score_before && S.pipelineAct(r) === "skip" && real.rallies[i + 1]?.score_before && setOf(real.rallies[i + 1]) === setOf(r));
  check(skips.every((r) => eq(real.rallies[order.get(r.id) + 1].score_before, r.score_before)), `${skips.length} non-points leave the score unchanged`);
  const del = withLayer(real, { rallies: Object.fromEntries(skips.map((r) => [r.id, null])) });
  check(del.rallies.every((r) => eq(r.score_before, orig.get(r.id).score_before)), "deleting the non-points changes no score");
}

// --- Practice and warm-up rallies (SCHEMA.md §3.3) are never tallied
console.log("phases");
if (real) {
  const unscored = real.rallies.filter((r) => !S.isScored(r));
  check(unscored.every((r) => r.score_before == null && r.winner_team == null), "unscored rallies have no score and no winner");
  check(real.rallies.filter((r) => !S.isScored(r)).every((r) => !isPoint(r)), "isPoint excludes unscored rallies");
}

// --- Python / JS parity
console.log("parity: python vs js");
{
  const cases = [];
  // real-match rallies picked from the data (fuse re-runs change which rally is what)
  if (real) {
  const ids = real.rallies.map((r) => r.id);
  const firstSkip = real.rallies.find((r) => S.pipelineAct(r) === "skip")?.id ?? ids[0];
  const goldenPt = real.rallies.find((r) => isTeam(r.winner_team) && eq(r.score_before?.points, ["40", "40"])
    && S.goldenForSet(real.format, (r.score_before?.sets?.length ?? 0) + 1))?.id ?? ids[7];
  const firstPractice = real.rallies.find((r) => !S.isScored(r))?.id ?? null;
  cases.push(
    { name: "real, no overrides", match: REAL, layers: [] },
    { name: "real, golden point flip", match: REAL, layers: [{ rallies: { [goldenPt]: { winner_team: "B" } } }] },
    { name: "real, game point flip", match: REAL, layers: [{ rallies: { [ids[11]]: { winner_team: "B" } } }] },
    { name: "real, non-point given a winner", match: REAL, layers: [{ rallies: { [firstSkip]: { winner_team: "A" } } }] },
    { name: "real, late flips", match: REAL, layers: [{ rallies: { [ids.at(-60)]: { winner_team: "A" }, [ids.at(-55)]: { winner_team: "A" }, [ids.at(-50)]: { winner_team: "B" } } }] },
    { name: "real, delete and add", match: REAL, layers: [{ rallies: { [ids[1]]: null, R900: { start_t: real.rallies[2].start_t - 1, end_t: real.rallies[2].start_t - 0.5, winner_team: "A" } } }] },
    ...(firstPractice ? [
      { name: "real, practice rally given a winner", match: REAL, layers: [{ rallies: { [firstPractice]: { winner_team: "A" } } }] },
      { name: "real, match rally moved to practice", match: REAL, layers: [{ rallies: { [ids[11]]: { phase: "practice" } } }] }] : []));
  }
  const synCases = [
    { name: "synthetic, deuce flip", match: "synthetic", layers: [{ rallies: { R014: { winner_team: "B" } } }] },
    { name: "synthetic, revert to null", match: "synthetic", layers: [{ rallies: { R001: { winner_team: "A" } } }, { rallies: { R001: { winner_team: null } } }] },
  ];
  // seeded random flips over the whole real match
  let seed = 7;
  const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
  cases.push(...synCases);
  for (let c = 0; real && c < 6; c++) {
    const rallies = {};
    for (const r of real.rallies) if (rnd() < 0.12) rallies[r.id] = { winner_team: rnd() < 0.15 ? null : rnd() < 0.5 ? "A" : "B" };
    cases.push({ name: `real, random flips ${c}`, match: REAL, layers: [{ rallies }] });
  }
  const py = JSON.parse(execFileSync("python3", [path.join(root, "tests/model/score_parity.py")],
    { input: JSON.stringify({ cases }), encoding: "utf8", maxBuffer: 1 << 28 }));
  for (const [i, c] of cases.entries()) {
    let m = { ...(c.match === REAL ? real : syn), tracks: null };
    const snap = S.pipelineSnapshot(m);
    for (const layer of c.layers) m = applyOverrides(m, layer, []);
    m = normalise(applyOverrides(m, null));
    const res = S.rescore(m, snap);
    const js = { name: c.name, rescored: res !== null, sets: res ? res.sets : null,
                 rallies: m.rallies.map((r) => ({ id: r.id, score_before: r.score_before ?? null, prov: r.prov?.score_before ?? null })) };
    const bad = js.rallies.filter((r, k) => !eq(r, py[i].rallies[k]));
    check(js.rescored === py[i].rescored && eq(js.sets, py[i].sets) && bad.length === 0 && js.rallies.length === py[i].rallies.length,
      `${c.name}: ${bad.length} rallies differ${bad[0] ? ` (${bad[0].id}: ${JSON.stringify(bad[0])} vs ${JSON.stringify(py[i].rallies.find((r) => r.id === bad[0].id))})` : ""}`);
  }
}

// --- padel-rule predicates for the analyses (JS-only): the same answers as the copies they
// replaced in insights/summary.js (winsGame, setDone, validSet), analyses/pressure.js (game point)
// and analyses/highlights.js (game won), plus pressure's deuce test, over every label pair, tie-break score and game count.
console.log("rule predicates");
{
  const PV = { 0: 0, 15: 1, 30: 2, 40: 3, AD: 4 };
  const oldWins = (points, w, golden) => {
    if (!Array.isArray(points) || points.length !== 2 || !["A", "B"].includes(w)) return false;
    const i = w === "A" ? 0 : 1, me = points[i], them = points[1 - i];
    if (typeof me === "number" && typeof them === "number") return me + 1 >= 7 && me + 1 - them >= 2;
    const a = PV[String(me)], b = PV[String(them)];
    if (a === undefined || b === undefined) return false;
    return a === 4 || (a === 3 && b < 3) || (!!golden && a === 3 && b === 3);
  };
  const oldGp = (pts, t, format) => {   // pressure.js, non-tie-break branch (labels valid)
    const golden = !!format?.golden_point;
    const v = pts.map((p) => PV[String(p)]), idx = { A: 0, B: 1 };
    const me = v[idx[t]], them = v[idx[t === "A" ? "B" : "A"]];
    return me === 4 || (me === 3 && them < 3) || (golden && me === 3 && them === 3);
  };
  const oldDone = (w, l, tiebreak, golden) => (tiebreak ? w >= 7 && w - l >= 2 : (w >= 4 && w - l >= 2) || (golden && w === 4 && l === 3));
  const oldSetDone = ([a, b]) => (a >= 6 || b >= 6) && (Math.abs(a - b) >= 2 || a === 7 || b === 7);
  const oldValid = ([a, b]) => { const [hi, lo] = a >= b ? [a, b] : [b, a]; return (hi === 6 && lo <= 4) || (hi === 7 && (lo === 5 || lo === 6)); };
  const labels = ["0", "15", "30", "40", "AD", 0, 15, 30, 40, "??", null, undefined, "constructor"];
  const nums = [...Array(14).keys()];
  let n = 0, bad = [];
  for (const golden of [false, true, undefined]) for (const w of ["A", "B", null, "C"]) {
    for (const a of labels) for (const b of labels) {
      n++; if (S.winsGameOn([a, b], w, golden) !== oldWins([a, b], w, golden)) bad.push(["wins", a, b, w, golden]);
      if (["A", "B"].includes(w) && S.isPointLabel(a) && S.isPointLabel(b) && !(typeof a === "number" && typeof b === "number")) {
        n++; if (S.winsGameOn([a, b], w, golden) !== oldGp([a, b], w, { golden_point: golden })) bad.push(["gp", a, b, w, golden]);
        const deuceOld = PV[String(a)] === 3 && PV[String(b)] === 3, deuceNew = [a, b].every((p) => String(p) === "40");
        n++; if (deuceOld !== deuceNew) bad.push(["deuce", a, b]);
      }
    }
    for (const a of nums) for (const b of nums) { n++; if (S.winsGameOn([a, b], w, golden) !== oldWins([a, b], w, golden)) bad.push(["wins-tb", a, b, w, golden]); }
  }
  for (const v of [[], ["40"], ["40", "40", "40"], "40-40", null]) { n++; if (S.winsGameOn(v, "A", true) !== oldWins(v, "A", true)) bad.push(["shape", v]); }
  for (const tiebreak of [false, true]) for (const golden of [false, true]) for (const w of nums) for (const l of nums) {
    n++; if (S.gameWonAt(w, l, { tiebreak, golden }) !== oldDone(w, l, tiebreak, golden)) bad.push(["game", w, l, tiebreak, golden]);
  }
  const odd = [null, undefined, "6", "7", -1, 6.5, NaN];
  for (const a of [...nums, ...odd]) for (const b of [...nums, ...odd]) {
    n += 2;
    if (S.setFinished([a, b]) !== oldSetDone([a, b])) bad.push(["set", a, b]);
    if (S.validSetScore([a, b]) !== oldValid([a, b])) bad.push(["valid", a, b]);
  }
  check(bad.length === 0, `predicates equal the replaced copies on ${n} cases${bad.length ? `: ${JSON.stringify(bad.slice(0, 5))}` : ""}`);
  // On whole-number games the analyses' setFinished agrees with the tally's set end (point -> DONE).
  let agree = true;
  for (let a = 0; a <= 7; a++) for (let b = 0; b <= 7; b++) {
    const s0 = [a, b, 3, 0];   // A at 40-0: the next point wins A the game (or the set)
    if ((a === 6 && b === 6) || S.setFinished([a, b])) continue;   // a tie-break, or a set already over
    const tallyOver = S.point(s0, "A", false) === S.DONE;
    if (tallyOver !== S.setFinished([a + 1, b])) agree = false;
  }
  check(agree, "setFinished agrees with the tally's set end on whole-number games");
}

console.log(`\n${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
