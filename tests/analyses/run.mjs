// Analysis plugin tests. Plain node, no dependencies:
//   node tests/analyses/run.mjs
// Loads data/synthetic through web/js/model.js (buildModel), runs every analysis,
// checks values are sane, then repeats on degraded copies (no tracks, nulls,
// unknown players, empty match) and asserts nothing throws.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { marked, MARK } from "../../web/js/analyses/comparison.js";
import { buildModel } from "../../web/js/model.js";
import { analyses, byId, run } from "../../web/js/analyses/index.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const raw = JSON.parse(readFileSync(path.join(root, "data/synthetic/match.json"), "utf8"));
const tracks = JSON.parse(readFileSync(path.join(root, "data/synthetic/tracks.json"), "utf8"));

let failures = 0, passes = 0;
function check(cond, msg) {
  if (cond) passes++;
  else { failures++; console.error(`  FAIL ${msg}`); }
}
const near = (a, b, eps = 1e-6) => Math.abs(a - b) <= eps;
const isNum = (x) => typeof x === "number" && Number.isFinite(x);

/** Walk a result and assert there is no NaN / Infinity in any `v` field. */
function noBadNumbers(obj, where, seen = new Set()) {
  if (!obj || typeof obj !== "object" || seen.has(obj)) return;
  seen.add(obj);
  if ("v" in obj && obj.v !== null && !isNum(obj.v)) check(false, `${where}: bad v ${obj.v}`);
  for (const [k, v] of Object.entries(obj)) if (k !== "clips") noBadNumbers(v, `${where}.${k}`, seen);
  for (const c of obj.clips ?? []) {
    if (!(isNum(c?.t0) && isNum(c?.t1) && c.t1 > c.t0)) check(false, `${where}: bad clip ${JSON.stringify(c)}`);
  }
}

function runEvery(match, label) {
  const out = {};
  for (const a of analyses) {
    let r;
    try { r = a.compute(match); } catch (e) { check(false, `${label}: ${a.id} threw ${e.stack}`); continue; }
    check(r && typeof r === "object", `${label}: ${a.id} returns an object`);
    noBadNumbers(r, `${label}:${a.id}`);
    out[a.id] = r;
  }
  return out;
}

// ---------------------------------------------------------------------------
console.log("synthetic match");
const match = buildModel({ ...raw, tracks: tracks.groups });
check(analyses.every((a) => a.id && a.title && a.description && typeof a.compute === "function"), "plugin shape");
check(new Set(analyses.map((a) => a.id)).size === analyses.length, "unique ids");
const R = runEvery(match, "synthetic");

// hits
const totalHits = Object.values(R.hits.players).reduce((a, p) => a + p.hits.v, 0);
check(totalHits + R.hits.unattributed === match.shots.length, `hits sum to shots (${totalHits})`);
check(R.hits.teams.A.hits.v + R.hits.teams.B.hits.v === totalHits, "team hits sum");
for (const [pid, p] of Object.entries(R.hits.players)) {
  const byType = Object.values(p.byType).reduce((a, s) => a + s.v, 0);
  check(byType === p.hits.v, `${pid} type breakdown sums to hits`);
  check(p.hits.clips.length === p.hits.v, `${pid} hit clips`);
}

// outcomes
for (const [pid, p] of Object.entries(R.outcomes.players)) {
  check(p.inPct.v === null || (p.inPct.v >= 0 && p.inPct.v <= 1), `${pid} inPct in [0,1]`);
  check(p.unforced.v + p.forced.v + p.unclearErrors.v === p.errors.v, `${pid} error split adds up`);
}
const errSum = Object.values(R.outcomes.players).reduce((a, p) => a + p.errors.v, 0);
const errRallies = match.rallies.filter((r) => ["error", "out_left", "out_right", "out_back", "net"].includes(r.end_reason)).length;
check(errSum === errRallies, `errors match error rallies (${errSum} vs ${errRallies})`);
const winSum = Object.values(R.outcomes.players).reduce((a, p) => a + p.winners.v, 0);
check(winSum >= match.rallies.filter((r) => r.end_reason === "winner").length, "winners >= winner rallies");

// serves
const nServes = match.shots.filter((s) => s.type === "serve").length;
check(R.serves.serves.length === nServes, "every serve listed");
const dfs = Object.values(R.serves.players).reduce((a, p) => a + p.doubleFaults.v, 0);
check(dfs === match.rallies.filter((r) => r.end_reason === "double_fault").length, "double faults");
for (const [pid, p] of Object.entries(R.serves.players)) {
  check(p.firstIn.v === null || (p.firstIn.v > 0 && p.firstIn.v <= 1), `${pid} first serve in %`);
  check(p.pointsWon.den === match.rallies.filter((r) => r.server === pid && r.winner_team).length, `${pid} service points`);
}
const lets = Object.values(R.serves.players).reduce((a, p) => a + p.lets.v, 0);
check(lets === match.shots.filter((x) => x.type === "serve" && x.outcome === "let").length, "service lets counted");
check(R.serves.serves.filter((v) => v.let).every((v) => !v.fault), "lets are not faults");
check(R.serves.serves.filter((v) => v.norm.bounce).every((v) => v.norm.bounce[1] > 0 || v.fault), "normalised serves land in far half");
const e = R.serves.players.P1.boxes.deuce.ellipse;
check(!e || (e.rx >= e.ry && e.ry >= 0), "ellipse axes ordered");

// rallies + momentum
check(R.rallies.rows.length === match.rallies.length, "rally rows");
check(R.rallies.byShots.reduce((a, b) => a + b.count.v, 0) === R.rallies.summary.count.v, "shot bins cover the points");
const pA = R.momentum.pointsWon.A.v, pB = R.momentum.pointsWon.B.v;
check(R.momentum.final.v === pA - pB, "momentum final diff");
check(pA + pB === match.rallies.filter((r) => r.winner_team).length, "points won total");
check(R.momentum.series.every((s, i, a) => i === 0 || s.t >= a[i - 1].t), "momentum ordered in time");

// tracks-based
check(R.zones.available, "zones available with tracks");
for (const [pid, p] of Object.entries(R.zones.players)) {
  const share = Object.values(p.share).reduce((a, s) => a + (s.v ?? 0), 0);
  check(near(share, 1, 1e-6), `${pid} zone shares sum to 1 (${share})`);
  check(p.tracked.v > 0, `${pid} tracked time > 0`);
}
for (const [pid, p] of Object.entries(R.movement.players)) {
  check(p.distance.v > 0 && p.distance.v < 50000, `${pid} distance sane (${p.distance.v?.toFixed(0)} m)`);
  check(p.depth.v >= 0 && p.depth.v <= 10, `${pid} depth in court`);
  check(p.perMinute.v > 1 && p.perMinute.v < 400, `${pid} m/min sane (${p.perMinute.v?.toFixed(1)})`);
}
for (const t of ["A", "B"]) {
  const pt = R.partners.teams[t];
  check(pt.spacing.v > 0 && pt.spacing.v < 23, `team ${t} spacing sane (${pt.spacing.v?.toFixed(2)})`);
  const fs = Object.values(pt.formationShare).reduce((a, s) => a + s.v, 0);
  check(near(fs, 1, 1e-6), `team ${t} formations sum to 1`);
}
const hm = R.heatmap.players.P1;
check(hm && hm.all.length === R.heatmap.nx * R.heatmap.ny, "heatmap grid size");
check(hm && near(hm.all.reduce((a, b) => a + b, 0), hm.seconds.all, 1e-3), "heatmap sums to tracked seconds");
check(near(hm.seconds.all, R.zones.players.P1.tracked.v, 0.5), "heatmap seconds ~ zone seconds");

// placement + contact
check(R.placement.bounces.filter((b) => b.landing === "bounce").length === match.shots.filter((s) => s.bounce?.court).length, "placement bounces");
check(R.placement.bounces.some((b) => b.landing === "wall" && b.outcome.startsWith("out")), "direct outs placed at the wall");
check(R.placement.bounces.filter((b) => b.type !== "serve" && b.in !== false && b.norm).every((b) => b.norm[1] > -10.01), "norm coords in court");

// comparison
check(R.comparison.rows.length > 25, "comparison rows");
for (const row of R.comparison.rows) {
  for (const id of row.best) check(isNum(row.players[id]?.v), `best of ${row.id} has a value`);
}
// H5: best marks only on rates with a direction, a minimum sample and a significant difference.
for (const row of R.comparison.rows) {
  if (!row.best.length && !row.bestTeam.length) continue;
  check(row.better && row.fmt === "pct", `${row.id}: only directed rates are marked`);
  for (const id of row.best) check(row.players[id].den >= MARK.minN, `${row.id}: marked best has n >= ${MARK.minN}`);
}
for (const id of ["winners", "errors", "faults", "aces", "unforced"]) check(!R.comparison.rows.find((r) => r.id === id)?.better, `${id}: a raw count has no direction`);
{
  const st = (k, n) => ({ v: k / n, num: k, den: n });
  check(marked({ P1: st(45, 50), P2: st(20, 50), P3: st(22, 50), P4: st(21, 50) }, "high").join() === "P1", "marked: a clear best rate");
  check(marked({ P1: st(26, 50), P2: st(24, 50), P3: st(25, 50), P4: st(23, 50) }, "high").length === 0, "marked: no mark on a small difference");
  check(marked({ P1: st(9, 10), P2: st(2, 10), P3: st(2, 10), P4: st(2, 10) }, "high").length === 0, "marked: no mark below the minimum sample");
  check(marked({ P1: st(5, 50), P2: st(25, 50), P3: st(24, 50), P4: st(26, 50) }, "low").join() === "P1", "marked: lower is better");
  check(marked({ P1: st(5, 50), P2: st(25, 50), P3: st(24, 50), P4: st(26, 50) }, "low", "worst").length === 0, "marked: worst needs its own test");
}

// registry run() memoises and never throws
check(run(match, "hits") === run(match, "hits"), "run() memoises");
check(run(match, "nope").error, "unknown analysis -> error");
check(!run(match, "comparison").error, "comparison via run()");

// ---------------------------------------------------------------------------
console.log("degraded: no tracks, null bounces/positions, unknown players, missing summaries");
const deg = structuredClone(raw);
deg.tracks = null; deg.sidecars = {};
deg.events.forEach((ev, i) => {
  if (i % 3 === 0) ev.court = null;
  if (i % 5 === 0) ev.px = null;
  if (ev.type === "hit" && i % 7 === 0) ev.player = null;
  if (ev.type === "hit" && i % 11 === 0) ev.player = "P9";
  if (i % 13 === 0) ev.t = null;
});
deg.rallies.forEach((r, i) => {
  if (i % 2) r.sides = null;
  if (i % 3 === 0) { r.winner_team = null; r.server = null; r.serving_team = null; r.last_hitter = null; }
  if (i % 4 === 0) r.end_reason = "unknown";
  if (i % 9 === 0) r.score_before = null;
});
deg.shots.forEach((s, i) => { if (i % 4 === 0) s.outcome = null; if (i % 6 === 0) s.type = "unknown"; });
const D = runEvery(buildModel(deg), "degraded");
check(D.zones && D.zones.available === false, "zones unavailable without tracks");
check(Object.values(D.zones?.players ?? {}).every((p) => p.share.net.v === null), "zone shares n/a");
check(Object.values(D.movement?.players ?? {}).every((p) => p.distance.v === null), "distance n/a");
check(D.partners?.teams.A.spacing.v === null, "spacing n/a");
check(Object.values(D.heatmap?.players ?? {}).every((p) => p === null), "heatmaps n/a");

console.log("degraded: tracks with gaps and NaNs");
const tr = structuredClone(tracks.groups);
for (const sp of tr.players.spans) {
  delete sp.data.P4;
  for (const c of Object.values(sp.data.P1 ?? {})) for (let i = 0; i < c.length; i += 3) c[i] = null;
}
const G = runEvery(buildModel({ ...raw, tracks: tr }), "gappy-tracks");
check(G.zones?.players.P4.tracked.v === null, "untracked P4 -> n/a");
check(G.partners?.teams.B.spacing.v === null, "team B spacing n/a without P4");
check(G.movement?.players.P1.distance.v > 0, "P1 distance still computed with gaps");

console.log("degraded: empty match and odd players");
const empty = { ...structuredClone(raw), rallies: [], shots: [], events: [], segments: [], tracks: null, sidecars: {} };
runEvery(buildModel(empty), "empty");
const odd = { ...structuredClone(raw), tracks: null, sidecars: {}, players: raw.players.slice(0, 3) };
runEvery(buildModel(odd), "three-players");
check(byId.comparison.compute(buildModel(empty)).rows.every((r) => r.best.length === 0), "empty comparison has no best");

// ---------------------------------------------------------------------------
console.log("rotating partners (rally.teams): line-ups, slices, partnerships, comparison");
{
  const { lineups, sliceMatch, teamColumns, rallyLineup, rotates, setsLabel, pairName } = await import("../../web/js/analyses/lineups.js");
  check(!rotates(match) && lineups(match).length === 1, "synthetic: one line-up");
  check(teamColumns(match).map((c) => c.id).join() === "A,B", "single line-up: team columns keyed A/B");

  // The second half of the rallies is played with P1+P4 vs P2+P3.
  const rot = structuredClone(raw);
  const half = Math.floor(rot.rallies.length / 2);
  rot.rallies.forEach((r, i) => { if (i >= half) r.teams = { A: ["P4", "P1"], B: ["P2", "P3"] }; });
  const M = buildModel({ ...rot, tracks: tracks.groups });
  const L = lineups(M);
  check(rotates(M) && L.length === 2, `two line-ups (${L.length})`);
  check(L[1].teams.A.join() === "P1,P4" && L[1].teams.B.join() === "P2,P3", "line-up pairs sorted by id");
  check(L[0].rallyIds.length + L[1].rallyIds.length === M.rallies.length, "every rally in exactly one line-up");
  check(rallyLineup(M, M.rallies[0]).A.join() === "P1,P2", "rally without teams uses players[].team");

  const S = sliceMatch(M, L[1]);
  check(S === sliceMatch(M, L[1]), "slices are cached");
  check(S.rallies.length === L[1].rallyIds.length && S.shots.every((x) => L[1].rallyIds.includes(x.rally_id)), "slice keeps only its rallies and shots");
  check(S.players.find((p) => p.id === "P4").team === "A" && M.players.find((p) => p.id === "P4").team === "B", "slice re-teams P4, the match is untouched");
  check(S.index.rallies.size === S.rallies.length && S.segments.every((x) => x.kind === "play"), "slice index and play segments");

  // Team values in a slice: P1+P4 hits = P1 + P4 hits in those rallies.
  const hS = byId.hits.compute(S);
  check(hS.teams.A.hits.v === hS.players.P1.hits.v + hS.players.P4.hits.v, "slice team hits = the pair's hits");
  // teamShare uses the partner of the moment: P4's denominator counts P3's hits early, P1's late.
  const hM = byId.hits.compute(M);
  const den = M.shots.filter((x) => x.team === (L[1].rallyIds.includes(x.rally_id) ? "A" : "B") && x.player).length;
  check(hM.players.P4.teamShare.den === den, `P4 team share denominator follows the line-up (${hM.players.P4.teamShare.den} vs ${den})`);

  const cols = teamColumns(M);
  check(cols.length === 4 && cols.map((c) => c.id).join() === "P1+P2@1,P3+P4@1,P1+P4@2,P2+P3@2", `per-partnership columns (${cols.map((c) => c.id)})`);
  const C = run(M, "comparison");
  check(C.teamCols.length === 4 && C.rows.every((r) => Object.keys(r.teams).length === 4), "comparison has 4 team columns");
  const hitsRow = C.rows.find((r) => r.id === "hits");
  check(hitsRow.teams["P1+P4@2"].v === hS.teams.A.hits.v, "comparison team value comes from the slice");
  const sumTeams = Object.values(hitsRow.teams).reduce((a, x) => a + x.v, 0);
  const sumPlayers = Object.values(hitsRow.players).reduce((a, x) => a + x.v, 0);
  check(sumTeams === sumPlayers, `team columns partition the hits (${sumTeams} vs ${sumPlayers})`);
  noBadNumbers(C, "rotating:comparison");

  const PS = run(M, "partnerships");
  check(PS.rotates && PS.pairs.length === 4, `four pairings (${PS.pairs.map((p) => p.id)})`);
  for (const p of PS.pairs) {
    const decided = p.won.v + p.lost.v;
    check(p.played.v === decided + p.unknown.v + p.lets.v, `${p.id}: played = won + lost + unknown + lets`);
  }
  const p12 = PS.pairs.find((p) => p.id === "P1+P2"), p34 = PS.pairs.find((p) => p.id === "P3+P4");
  check(p12.won.v === p34.lost.v && p12.lost.v === p34.won.v, "opponents mirror each other");
  check(p12.opponents.join() === "P3+P4", "opponents recorded");
  const wonA = M.rallies.filter((r, i) => i >= half && r.winner_team === "A").length;
  check(PS.pairs.find((p) => p.id === "P1+P4").won.v === wonA, "P1+P4 won = team A points in the rotated half");
  noBadNumbers(PS, "rotating:partnerships");
  check(setsLabel([1, 2]) === "Sets 1–2" && setsLabel([3]) === "Set 3" && setsLabel([1, 3]) === "Sets 1, 3" && setsLabel([]) === "", "setsLabel");
  check(pairName(M, ["P1", "P4"]) === `${M.players[0].name} & ${M.players[3].name}`, "pairName");
  runEvery(M, "rotating");
}

// Views registry imports cleanly in node (no DOM at module load).
try {
  const { views } = await import("../../web/js/views/registry.js");
  check(Array.isArray(views) && views.length >= 6, "views registry exports views");
  check(views.every((v) => v.id && v.title && typeof v.mount === "function"), "view shape");
} catch (err) { check(false, `views registry import: ${err.message}`); }

console.log(`\n${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
