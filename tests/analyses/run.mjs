// Analysis plugin tests. Plain node, no dependencies:
//   node tests/analyses/run.mjs
// Loads data/synthetic through web/js/model.js (buildModel), runs every analysis,
// checks values are sane, then repeats on degraded copies (no tracks, nulls,
// unknown players, empty match) and asserts nothing throws.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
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
check(R.rallies.byShots.reduce((a, b) => a + b.count.v, 0) === R.rallies.summary.played.v, "shot bins cover played rallies");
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
const ip = R.comparison.rows.find((r) => r.id === "inPct");
check(ip.best.length >= 1, "inPct has a best player");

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

// Views registry imports cleanly in node (no DOM at module load).
try {
  const { views } = await import("../../web/js/views/registry.js");
  check(Array.isArray(views) && views.length >= 6, "views registry exports views");
  check(views.every((v) => v.id && v.title && typeof v.mount === "function"), "view shape");
} catch (err) { check(false, `views registry import: ${err.message}`); }

console.log(`\n${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
