// Reaction / anticipation analysis and the uncertainty of rates (Wilson intervals, low-confidence
// shares in the comparison table). Plain node:
//   node tests/analyses/reaction.mjs
// Unit checks of the pieces, then synthetic, degraded and the real match: nothing may throw, and
// every rate cell carries a sane uncertainty record.
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { buildModel } from "../../web/js/model.js";
import { byId, run } from "../../web/js/analyses/index.js";
import { onset, towards, goodSpot, REACTION } from "../../web/js/analyses/reaction.js";
import { wilson90, lowShare, lowShot, cellUncertainty, SMALL_N } from "../../web/js/analyses/uncertainty.js";
import { BASIS } from "../../web/js/analyses/comparison.js";
import { generate } from "../../web/js/insights/engine.js";
import { ZONES } from "../../web/js/config.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
let failures = 0, passes = 0;
const check = (c, msg) => { if (c) passes++; else { failures++; console.error(`  FAIL ${msg}`); } };
const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const near = (a, b, e = 1e-3) => Math.abs(a - b) <= e;
function load(id) {
  const dir = path.join(root, "data", id);
  if (!existsSync(path.join(dir, "match.json"))) return null;
  const raw = JSON.parse(readFileSync(path.join(dir, "match.json"), "utf8"));
  if (existsSync(path.join(dir, "tracks.json"))) raw.tracks = JSON.parse(readFileSync(path.join(dir, "tracks.json"), "utf8")).groups;
  return raw;
}

console.log("units");
{
  // Wilson 90%: known values (k=8, n=10 -> about 0.54..0.93), bounds inside [0, 1], null for non-counts.
  const w = wilson90(8, 10);
  check(near(w[0], 0.5426, 2e-3) && near(w[1], 0.9311, 2e-3), `wilson90(8, 10) = ${w}`);
  check(wilson90(0, 5)[0] === 0 && wilson90(5, 5)[1] === 1, "wilson90 edges");
  check(wilson90(1.5, 4) === null && wilson90(1, 0) === null && wilson90(3, 2) === null, "wilson90 refuses non-counts");
  const u = cellUncertainty({ v: 0.5, num: 2, den: 4 }, { low: 0.25, basis: "shots" });
  check(u.small && u.n === 4 && u.ci && u.low === 0.25, "cell uncertainty: small N flagged");
  check(cellUncertainty({ v: 0.3, num: 120.5, den: 400.2 }, null).ci === null, "no interval for time shares");
  check(cellUncertainty({ v: null }, null) === null, "no record for n/a");
  check(SMALL_N === 10, "grey below 10");
  check(lowShot({ confidence: 0.5 }) && lowShot({ confidence: 0.9, prov: { phantom_score: 0.7 } }) && !lowShot({ confidence: 0.9, prov: { phantom_score: 0.1 } }), "lowShot");

  // Onset: a player standing then running at 3 m/s from t = 10.4 (5 Hz samples).
  const run1 = [];
  for (let i = 0; i <= 15; i++) { const t = 9 + i * 0.2; run1.push({ t, x: t <= 10.4 ? 0 : (t - 10.4) * 3, y: -8 }); }
  const o = onset(run1, 10, 11.5, REACTION.speed);
  check(o && isNum(o.t) && o.t > 10.3 && o.t < 10.6, `onset found near the true start (${o?.t})`);
  const still = run1.map((p) => ({ ...p, x: 0 }));
  check(onset(still, 10, 11.5, REACTION.speed)?.stayed === true, "standing still: stayed");
  const moving = run1.map((p) => ({ ...p, x: p.t * 3 }));
  check(onset(moving, 10, 11.5, REACTION.speed)?.pre === true, "already moving: anticipation");
  check(onset(run1.slice(6), 10, 11.5, REACTION.speed) === null, "a run that does not cover the hit: null");

  check(towards({ x: 0, y: 0 }, { x: 0.5, y: 0 }, [3, 1], REACTION) === true, "step towards");
  check(towards({ x: 0, y: 0 }, { x: -0.5, y: 0 }, [3, 1], REACTION) === false, "step away");
  check(towards({ x: 0, y: 0 }, { x: 0.05, y: 0 }, [3, 1], REACTION) === null, "tiny step: no judgement");
  check(towards({ x: 0, y: 0 }, { x: 0.5, y: 0 }, [0.3, 0.2], REACTION) === null, "target too close: no judgement");
  check(goodSpot({ x: 2.4, y: -9 }, 1, REACTION, ZONES) && !goodSpot({ x: 2.4, y: -5.5 }, 1, REACTION, ZONES) && !goodSpot({ x: -2.4, y: -9 }, 1, REACTION, ZONES), "goodSpot");
}

function exercise(match, label) {
  let R;
  try { R = byId.reaction.compute(match); } catch (e) { check(false, `${label}: reaction threw ${e.stack}`); return null; }
  check(R && typeof R === "object" && R.players, `${label}: reaction result`);
  for (const [pid, p] of Object.entries(R.players)) {
    check(p.delay.v === null || (p.delay.v >= 0 && p.delay.v <= REACTION.window), `${label} ${pid}: delay in range`);
    for (const k of ["anticipated", "firstStep", "recovered"]) check(p[k].v === null || (p[k].v >= 0 && p[k].v <= 1 && p[k].num <= p[k].den), `${label} ${pid}: ${k} is a rate`);
    check((p.delays ?? []).length === (p.delayClips ?? []).length, `${label} ${pid}: a clip per delay`);
    for (const c of [...(p.delay.clips ?? []), ...(p.firstStep.clips ?? []), ...(p.recovered.clips ?? [])]) if (!(isNum(c.t0) && c.t1 > c.t0)) { check(false, `${label}: bad clip`); break; }
  }
  try { structuredClone(R); passes++; } catch { check(false, `${label}: result clones`); }
  const C = run(match, "comparison");
  check(!C.error, `${label}: comparison runs (${C.error ?? ""})`);
  for (const row of C.rows ?? []) {
    if (row.fmt !== "pct" || !BASIS[row.id]) { check(row.unc == null, `${label}: ${row.id} is not a rate, no record`); continue; }
    for (const [who, st] of [...Object.entries(row.players), ...Object.entries(row.teams)]) {
      const u = row.unc?.players?.[who] ?? row.unc?.teams?.[who];
      if (!isNum(st?.v)) { check(u == null, `${label}: ${row.id} ${who}: n/a has no record`); continue; }
      check(u && (u.low === null || (u.low >= 0 && u.low <= 1)), `${label}: ${row.id} ${who}: low share in [0, 1]`);
      if (u?.ci) check(u.ci[0] <= st.v + 1e-9 && st.v <= u.ci[1] + 1e-9, `${label}: ${row.id} ${who}: interval contains the value`);
      if (u?.counted) check(u.small === (u.n < SMALL_N), `${label}: ${row.id} ${who}: small flag`);
    }
  }
  try { generate(match, { run }); passes++; } catch (e) { check(false, `${label}: insights threw ${e.stack}`); }
  return R;
}

console.log("synthetic");
const syn = load("synthetic");
const S = exercise(buildModel(structuredClone(syn)), "synthetic");
check(S?.available && Object.values(S.players).some((p) => p.events > 0), "synthetic: reactions measured");

console.log("degraded");
{
  const noTracks = buildModel({ ...structuredClone(syn), tracks: null, sidecars: {} });
  const R = exercise(noTracks, "no-tracks");
  check(R && !R.available && Object.values(R.players).every((p) => p.delay.v === null), "no tracks: n/a, not 0");
  const deg = structuredClone(syn);
  deg.events.forEach((ev, i) => { if (i % 3 === 0) ev.court = null; if (ev.type === "hit" && i % 7 === 0) ev.player = null; if (i % 13 === 0) ev.t = null; });
  deg.shots.forEach((s, i) => { if (i % 4 === 0) s.confidence = null; if (i % 5 === 0) s.prov = null; });
  exercise(buildModel(deg), "degraded");
  exercise(buildModel({ ...structuredClone(syn), rallies: [], shots: [], events: [], segments: [] }), "empty");
  const gappy = structuredClone(syn);
  for (const sp of gappy.tracks.players.spans) { delete sp.data.P4; for (const c of Object.values(sp.data.P1 ?? {})) for (let i = 0; i < c.length; i += 2) c[i] = null; }
  exercise(buildModel(gappy), "gappy-tracks");
  check(lowShare(buildModel(structuredClone(syn)), ["P1"], "nonsense").low === null, "unknown basis: null");
}

const real = load("court7_2026-12-16");
if (real) {
  console.log("real match");
  const t0 = Date.now();
  const R = exercise(buildModel(real), "real");
  console.log(`  ${Date.now() - t0} ms`);
  for (const [pid, p] of Object.entries(R?.players ?? {})) {
    console.log(`  ${pid}: delay ${p.delay.v?.toFixed(2)} s (n ${p.delay.n}), already moving ${p.anticipated.num}/${p.anticipated.den}, first step ${p.firstStep.num}/${p.firstStep.den}, recovered ${p.recovered.num}/${p.recovered.den}`);
    check(p.delay.n > 50 && p.delay.v > 0.2 && p.delay.v < 1.2, `real ${pid}: plausible delays`);
    check(p.firstStep.den > 50 && p.firstStep.v > 0.5, `real ${pid}: first steps mostly towards the ball`);
  }
} else console.log("real match not present: skipped");

console.log(`\n${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
