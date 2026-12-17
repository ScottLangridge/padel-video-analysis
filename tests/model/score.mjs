// Score tally (web/js/score.js, port pipeline/score.py): padel rules, exact reproduction of
// fuse's score without corrections, corrections reaching score_before, and Python/JS parity.
//   node tests/model/score.mjs        (needs python3 on PATH)
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { applyOverrides, normalise, buildModel, upgrade } from "../../web/js/model.js";
import { applyResult, revertResult } from "../../web/js/corrections.js";
import * as S from "../../web/js/score.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const load = (id) => upgrade(JSON.parse(readFileSync(path.join(root, `data/${id}/match.json`), "utf8")));
const REAL = "court7_2026-12-16";
const real = load(REAL), syn = load("synthetic");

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
for (const [id, m] of [[REAL, real], ["synthetic", syn]]) {
  const snap = S.pipelineSnapshot(m);
  const t = S.tally(S.buildPlan(snap.rallies, { format: m.format, setFinals: snap.setFinals }), snap.rallies);
  const bad = m.rallies.filter((r) => !eq(t.rallies.get(r.id)?.score_before ?? null, r.score_before ?? null));
  check(bad.length === 0, `${id}: every score_before reproduced (${bad.length} differ, first ${bad[0]?.id})`);
  check([...t.rallies.values()].every((x) => !x.reconciled && !x.reanchored), `${id}: nothing reconciled or re-anchored`);
  const bm = buildModel({ ...m, tracks: null });
  check(bm.rallies.every((r, i) => eq(r.score_before ?? null, m.rallies[i].score_before ?? null) && eq(r.prov?.score_before ?? null, m.rallies[i].prov?.score_before ?? null)), `${id}: buildModel keeps the pipeline's score`);
}
{
  const fs = real.ext.fuse.score.sets.map((s) => s.games);
  const snap = S.pipelineSnapshot(real);
  const t = S.tally(S.buildPlan(snap.rallies, { format: real.format, setFinals: snap.setFinals }), snap.rallies);
  check(eq(t.sets.map((s) => s.games), fs), `set results equal fuse's (${JSON.stringify(t.sets.map((s) => s.games))})`);
  // the legacy place of the per-set format gives the same plan
  const legacy = { ...real.format, golden_point_by_set: undefined, ext: { golden_point_by_set: real.format.golden_point_by_set } };
  check(eq(S.buildPlan(snap.rallies, { format: legacy, setFinals: snap.setFinals }), S.buildPlan(snap.rallies, { format: real.format, setFinals: snap.setFinals })), "format.ext.golden_point_by_set still read");
}

// --- corrections
console.log("corrections");
const withLayer = (m, layer) => buildModel({ ...m, tracks: null }, { overrides: [layer] });
const R = (m, id) => m.rallies.find((r) => r.id === id);
{
  // R008: set 1, game 1 at 40-40 (golden point), fuse gave it to A. B won it instead.
  check(R(real, "R008").winner_team === "A" && eq(R(real, "R008").score_before.points, ["40", "40"]), "fixture: R008 at 40-40, A won it");
  const m = withLayer(real, { rallies: { R008: { winner_team: "B" } } });
  check(eq(R(m, "R009").score_before.games, [0, 1]), `game result flips: R009 at 0-1 (${JSON.stringify(R(m, "R009").score_before.games)})`);
  check(eq(R(m, "R009").score_before.points, ["0", "0"]) && R(m, "R009").score_before.serving_team === "B", "next game keeps its boundary and server");
  check(eq(R(m, "R020").score_before.games, [1, 2]), `later games shift (R020 ${JSON.stringify(R(m, "R020").score_before.games)})`);
  check(eq(R(m, "R052").score_before.sets, [[3, 5]]), `set 1 result follows (${JSON.stringify(R(m, "R052").score_before.sets)})`);
  check(["R002", "R005", "R008"].every((id) => R(m, id).prov.score_before.source === "recomputed" && R(m, id).prov.score_before.confidence >= S.MANUAL_GAME_CONFIDENCE), "the corrected game's score is high confidence");
  check(R(m, "R020").prov.score_before.confidence === real.rallies.find((r) => r.id === "R020").prov.score_before.confidence, "other changed games keep the pipeline's confidence");
  const r126 = R(m, "R126"), f126 = R(real, "R126");
  check(eq(r126.score_before.sets[0], [3, 5]) && eq(r126.score_before.points, f126.score_before.points) && eq(r126.score_before.games, f126.score_before.games)
    && r126.prov.score_before.confidence === f126.prov.score_before.confidence, "a later set: the completed sets change, its games and points do not");
  // revert in place (the UI path): the pipeline's values come back
  revertResult(m, R(m, "R008"));
  S.rescore(m, m.pipelineScore);
  check(m.rallies.every((r) => eq(r.score_before, R(real, r.id).score_before) && eq(r.prov.score_before, R(real, r.id).prov.score_before)), "revert restores the pipeline's score");
  // and applying in place gives the same as loading with the override
  applyResult(R(m, "R008"), { winner_team: "B" });
  S.rescore(m, m.pipelineScore);
  const m2 = withLayer(real, { rallies: { R008: { winner_team: "B" } } });
  check(m.rallies.every((r) => eq(r.score_before, R(m2, r.id).score_before)), "in-place correction = reload with the override");
}
{
  // R012: 40-0 game point won by A; B instead -> 40-15 when the next game starts: reconciled to A
  const m = withLayer(real, { rallies: { R012: { winner_team: "B" } } });
  check(eq(R(m, "R013").score_before.games, R(real, "R013").score_before.games), "unfinished game goes to the pair ahead (games unchanged)");
  check(R(m, "R012").prov.score_before.confidence <= S.RECONCILED_CONFIDENCE && R(m, "R009").prov.score_before.confidence <= S.RECONCILED_CONFIDENCE, "reconciled game is low confidence");
  check(R(m, "R013").prov.score_before.source === "fused", "the next game is untouched");
}
{
  // a correction that finishes a game early: R007 (40-30 to A in game 1, fuse gave it to B)
  const m = withLayer(real, { rallies: { R007: { winner_team: "A" } } });
  check(eq(R(m, "R008").score_before.games, [1, 0]) && eq(R(m, "R008").score_before.points, ["0", "0"]), "early game end: the rest of fuse's game is a new game");
  check(eq(R(m, "R009").score_before.games, [1, 0]), "an unfinished overflow game does not count");
}
{
  // advantage set (3): R193 at AD-40 to A; fuse gave B the point (deuce). A wins the game at once.
  check(eq(R(real, "R193").score_before.points, ["AD", "40"]) && R(real, "R193").winner_team === "B", "fixture: R193 at AD-40, B won it");
  const m = withLayer(real, { rallies: { R193: { winner_team: "A" } } });
  check(eq(R(m, "R194").score_before.games, [4, 5]) && eq(R(m, "R194").score_before.points, ["0", "0"]), `advantage game won at AD (R194 ${JSON.stringify(R(m, "R194").score_before)})`);
  // and the point at AD going the other way is deuce, not a game (advantage, unlike golden point)
  const d = withLayer(real, { rallies: { R168: { winner_team: "B" } } });
  check(eq(R(real, "R168").score_before.points, ["AD", "40"]) && eq(R(d, "R169").score_before.games, [2, 4])
    && R(d, "R168").prov.score_before.confidence <= S.RECONCILED_CONFIDENCE && R(d, "R169").prov.score_before.source === "fused",
    "AD-40 lost is deuce: the game is unfinished at the boundary and reconciled");
}
{
  // not a point / let, deleted and added rallies
  const let_ = withLayer(real, { rallies: { R019: { winner_team: null, end_reason: "let" } } });
  check(eq(R(let_, "R020").score_before.games, R(real, "R020").score_before.games) && R(let_, "R019").prov.score_before.confidence <= S.RECONCILED_CONFIDENCE, "a manual let removes the point (40-40 left: the game stays fuse's, reconciled)");
  const del = withLayer(real, { rallies: { R002: null } });
  check(eq(R(del, "R003").score_before.points, ["0", "0"]) && del.rallies.length === real.rallies.length - 1, "a deleted rally's point is gone");
  const add = withLayer(real, { rallies: { R900: { start_t: R(real, "R002").end_t + 0.5, end_t: R(real, "R002").end_t + 1, winner_team: "B", end_reason: "winner" } } });
  check(eq(R(add, "R900").score_before.points, ["15", "0"]) && eq(R(add, "R003").score_before.points, ["15", "15"]), "an added rally joins its game");
  check(R(real, "R134").ext.score.map_not_a_point && eq(R(real, "R135").score_before.points, ["30", "0"]), "fixture: R134 is a non-point at 30-0");
  const nap = withLayer(real, { rallies: { R134: { winner_team: "B" } } });
  check(eq(R(nap, "R135").score_before.points, ["30", "15"]), "a manual winner on a non-point counts it");
}

// --- Python / JS parity
console.log("parity: python vs js");
{
  const cases = [
    { name: "real, no overrides", match: REAL, layers: [] },
    { name: "real, game flip", match: REAL, layers: [{ rallies: { R008: { winner_team: "B" } } }] },
    { name: "real, reconciled", match: REAL, layers: [{ rallies: { R012: { winner_team: "B" } } }] },
    { name: "real, confirm map-differing winner", match: REAL, layers: [{ rallies: { R051: { winner_team: "A" } } }] },
    { name: "real, set 3 non-points and flips", match: REAL, layers: [{ rallies: { R126: { winner_team: "A" }, R134: { winner_team: "A" }, R139: { winner_team: "B" } } }] },
    { name: "real, delete and add", match: REAL, layers: [{ rallies: { R002: null, R900: { start_t: 600, end_t: 601, winner_team: "A" } } }] },
    { name: "synthetic, deuce flip", match: "synthetic", layers: [{ rallies: { R014: { winner_team: "B" } } }] },
    { name: "synthetic, revert to null", match: "synthetic", layers: [{ rallies: { R001: { winner_team: "A" } } }, { rallies: { R001: { winner_team: null } } }] },
  ];
  // seeded random flips over the whole real match
  let seed = 7;
  const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
  for (let c = 0; c < 6; c++) {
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

console.log(`\n${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
