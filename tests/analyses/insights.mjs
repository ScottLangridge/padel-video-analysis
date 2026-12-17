// Tests for the coaching analyses (formations, net-gaining, chains, pressure, error map,
// movement intensity) and the insights engine + rules. Plain node:
//   node tests/analyses/insights.mjs
// Synthetic match, degraded copies (no tracks, nulls, empty), and the real match when its
// data is present: nothing may throw, numbers must be sane, and no finding may be stated
// from a sample below its rule's minimum.
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { buildModel } from "../../web/js/model.js";
import { byId, run } from "../../web/js/analyses/index.js";
import { classifyScore } from "../../web/js/analyses/pressure.js";
import { smoothSpeeds, sprintsOf, quantile } from "../../web/js/analyses/movement.js";
import { formationOf } from "../../web/js/analyses/moments.js";
import { generate, admissible, score } from "../../web/js/insights/engine.js";
import { rules } from "../../web/js/insights/rules/index.js";
import { wilson, separated, excludes, MIN_N, FLOOR_N } from "../../web/js/insights/util.js";
import { matchSummary, winsGame } from "../../web/js/insights/summary.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const load = (id) => {
  const dir = path.join(root, "data", id);
  const raw = JSON.parse(readFileSync(path.join(dir, "match.json"), "utf8"));
  const tracks = existsSync(path.join(dir, "tracks.json")) ? JSON.parse(readFileSync(path.join(dir, "tracks.json"), "utf8")).groups : null;
  return { raw, tracks };
};

let failures = 0, passes = 0;
function check(cond, msg) { if (cond) passes++; else { failures++; console.error(`  FAIL ${msg}`); } }
const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const NEW = ["formations", "net-gaining", "chains", "pressure", "error-map", "movement"];

function noBad(obj, where, seen = new Set()) {
  if (!obj || typeof obj !== "object" || seen.has(obj)) return;
  seen.add(obj);
  if ("v" in obj && obj.v !== null && !isNum(obj.v)) check(false, `${where}: bad v ${obj.v}`);
  for (const [k, v] of Object.entries(obj)) {
    if (k === "clips" || k === "allClips") { for (const c of v ?? []) if (!(isNum(c?.t0) && isNum(c?.t1) && c.t1 > c.t0)) check(false, `${where}.${k}: bad clip`); continue; }
    noBad(v, `${where}.${k}`, seen);
  }
}

/** Run the new analyses and the engine on a match; check the engine's invariants. */
function exercise(match, label) {
  const R = {};
  for (const id of NEW) {
    let r;
    try { r = byId[id].compute(match); } catch (e) { check(false, `${label}: ${id} threw ${e.stack}`); continue; }
    check(r && typeof r === "object" && !r.error, `${label}: ${id} returns a result`);
    noBad(r, `${label}:${id}`);
    R[id] = r;
  }
  let rep;
  try { rep = generate(match, { run }); } catch (e) { check(false, `${label}: engine threw ${e.stack}`); return { R }; }
  check(rep.errors.length === 0, `${label}: no rule errors ${JSON.stringify(rep.errors)}`);
  const minOf = Object.fromEntries(rules.map((r) => [r.id, Math.max(r.minN ?? MIN_N, FLOOR_N)]));
  for (const f of rep.findings) {
    const ns = [f.n, f.evidence?.a?.n, f.evidence?.b?.n].filter((x) => x !== undefined);
    check(ns.every((n) => n >= minOf[f.rule]), `${label}: ${f.rule} respects min N (${ns} >= ${minOf[f.rule]})`);
    check(f.headline && /\d/.test(f.headline), `${label}: ${f.rule} headline has numbers: ${f.headline}`);
    check(f.score >= 0 && f.score <= 1, `${label}: score in [0,1]`);
    check(["strength", "weakness", "info"].includes(f.polarity), `${label}: polarity`);
    if (f.evidence?.a && f.evidence.b) check(separated(f.evidence.a, f.evidence.b), `${label}: ${f.rule} evidence separated`);
  }
  check(rep.findings.every((f, i, a) => !i || a[i - 1].score >= f.score), `${label}: ranked by score`);
  check(new Set(rep.findings.map((f) => f.key)).size === rep.findings.length, `${label}: deduped by key`);
  for (const [pid, p] of Object.entries(rep.players)) {
    check(p.strengths.length <= 3 && p.weaknesses.length <= 3, `${label}: ${pid} at most 3 per list`);
    check(p.strengths.every((f) => f.polarity === "strength" && f.players.includes(pid)), `${label}: ${pid} strengths are theirs`);
  }
  try { const S = matchSummary(match, { partnerships: run(match, "partnerships") }); check(S.rallies === (match.rallies ?? []).length, `${label}: summary rallies`); }
  catch (e) { check(false, `${label}: summary threw ${e.stack}`); }
  return { R, rep };
}

// ---------------------------------------------------------------------------
console.log("stats helpers");
{
  const w = wilson(9, 12);
  check(w.lo < 0.75 && w.hi > 0.75 && w.lo > 0.5, `wilson 9/12 (${w.lo.toFixed(2)}–${w.hi.toFixed(2)})`);
  check(wilson(0, 0).p === null, "wilson n=0");
  check(separated({ k: 9, n: 12 }, { k: 4, n: 15 }), "9/12 vs 4/15 separated");
  check(!separated({ k: 3, n: 5 }, { k: 2, n: 5 }), "3/5 vs 2/5 not separated");
  check(excludes({ k: 1, n: 20 }, 0.5) && !excludes({ k: 4, n: 10 }, 0.5), "excludes p0");
  check(formationOf("net", "net") === "bothNet" && formationOf("back", "net") === "split" && formationOf("mid", "back") === "other" && formationOf(null, "net") === null, "formationOf");
  check(quantile([1, 2, 3, 4, 5], 0.5) === 3 && quantile([], 0.5) === null, "quantile");
  const run5 = Array.from({ length: 20 }, (_, i) => ({ t: i * 0.2, x: 0, y: i < 10 ? -8 : -8 + (i - 9) * 0.8 }));   // still, then 4 m/s
  const sp = smoothSpeeds(run5, { maxGap: 1, maxSpeed: 8, k: 3 });
  check(sp.length > 10 && Math.max(...sp.map((s) => s.v)) > 3.5 && sp[0].v < 0.1, "smoothSpeeds sees the run");
  check(sprintsOf(sp, { sprintSpeed: 2.5, sprintMin: 0.6 }, 0.2).length === 1, "one sprint");
  const jump = [{ t: 0, x: 0, y: 0 }, { t: 0.2, x: 0, y: 5 }, { t: 0.4, x: 0, y: 5 }];
  check(smoothSpeeds(jump, { maxGap: 1, maxSpeed: 8, k: 3 }).length === 0, "tracking jumps are not speed");
}

console.log("pressure: score classification");
{
  const c = (points, srv, fmt) => classifyScore({ points }, srv, fmt);
  check(c(["40", "15"], "A").gamePoint === "A" && !c(["40", "15"], "A").breakPoint, "40-15 serving A: game point");
  check(c(["30", "40"], "A").breakPoint === "B", "30-40 serving A: break point");
  check(c(["40", "40"], "A").deuce && !c(["40", "40"], "A").gamePoint, "40-40 advantage: deuce, no game point");
  check(c(["40", "40"], "A", { golden_point: true }).gamePoint === "A" && c(["40", "40"], "A", { golden_point: true }).breakPoint === "B", "golden point: both");
  check(c(["AD", "40"], "B").breakPoint === "A", "AD receivers: break point");
  check(c([6, 5], "A").gamePoint === "A" && c([5, 5], "A").gamePoint === null, "tie-break set point");
  check(c(["x", "0"], "A") === null && classifyScore(null, "A") === null, "bad score -> null");
  check(winsGame(["40", "15"], "A") && !winsGame(["40", "40"], "A") && winsGame(["40", "40"], "A", { golden_point: true }) && winsGame([6, 4], "A"), "winsGame");
}

console.log("engine: admissibility and minimum N");
{
  const rule = { id: "t", minN: 12 };
  const base = { headline: "X won 9/12 (75%)", magnitude: 0.4, confidence: 0.8, n: 12 };
  check(admissible(base, rule), "n = minN admitted");
  check(!admissible({ ...base, n: 11 }, rule), "n < minN rejected");
  check(!admissible({ ...base, n: 7 }, { id: "low", minN: 3 }), "FLOOR_N wins over a lower rule minN");
  check(!admissible({ ...base, evidence: { a: { k: 7, n: 12 }, b: { k: 6, n: 12 } } }, rule), "overlapping intervals rejected");
  check(!admissible({ ...base, evidence: { a: { k: 12, n: 12 }, b: { k: 1, n: 5 } } }, rule), "small comparison group rejected");
  check(!admissible({ ...base, n: undefined }, rule), "no n rejected");
  check(score({ ...base }) > score({ ...base, confidence: 0.4 }), "confidence lowers the score");
  // A rule that always over-claims is filtered; notes pass through; a throwing rule is reported.
  const tiny = { id: "tiny", category: "Shots", needs: [], evaluate: () => [{ ...base, n: 3, players: ["P1"], polarity: "strength" }, { note: "hello" }] };
  const boom = { id: "boom", category: "Shots", needs: [], evaluate: () => { throw new Error("x"); } };
  const ok = { id: "ok", category: "Shots", needs: [], evaluate: () => [{ ...base, n: 40, players: ["P1"], polarity: "strength" }, { ...base, n: 40, players: ["P1"], polarity: "strength", magnitude: 0.1 }] };
  const m = buildModel(load("synthetic").raw);
  const rep = generate(m, { rules: [tiny, boom, ok], run });
  check(rep.findings.length === 1 && rep.findings[0].rule === "ok" && rep.findings[0].magnitude === 0.4, "tiny sample dropped, duplicate key keeps the best");
  check(rep.notes.some((n) => n.note === "hello") && rep.errors.some((e) => e.rule === "boom"), "notes and errors reported");
  check(rep.players.P1.strengths.length === 1, "player card gets the finding");
}

// ---------------------------------------------------------------------------
console.log("synthetic match");
const syn = load("synthetic");
const M = buildModel({ ...syn.raw, tracks: syn.tracks });
const { R } = exercise(M, "synthetic");
{
  const F = R.formations;
  check(F.available, "formations available");
  for (const p of Object.values(F.pairs)) {
    const s = Object.values(p.share).reduce((a, x) => a + (x.v ?? 0), 0);
    check(Math.abs(s - 1) < 1e-6, `${p.id} formation shares sum to 1`);
  }
  const decidedNonServe = M.rallies.filter((r) => r.winner_team && r.shots?.length && r.shots[r.shots.length - 1].type !== "serve").length;
  const counted = Object.values(F.pairs).reduce((a, p) => a + Object.values(p.lastShot).reduce((b, x) => b + x.den, 0) + p.unknownLast, 0);
  check(counted === 2 * decidedNonServe, `every decided point counted for both pairs (${counted} vs ${2 * decidedNonServe})`);
  const N = R["net-gaining"];
  check(N.lobs.length >= M.shots.filter((s) => s.type === "lob").length, "every typed lob considered");
  for (const p of Object.values(N.players)) check(p.netWon.den <= p.lobs.v && (p.netWon.v === null || (p.netWon.v >= 0 && p.netWon.v <= 1)), "net-won within lobs");
  const C = R.chains;
  const nShots = Object.values(C.players).reduce((a, p) => a + Object.values(p.types).reduce((b, t) => b + t.n.v, 0), 0);
  check(nShots > 0 && nShots <= M.shots.length, "chains cover the shots");
  for (const p of Object.values(C.players)) check(p.all.pointWon.num + p.all.pointLost.num === p.all.pointWon.den, "won + lost = decided");
  const E = R["error-map"];
  const errR = M.rallies.filter((r) => ["error", "out_left", "out_right", "out_back", "net"].includes(r.end_reason) && r.last_hitter).length;
  check(E.errors.length === errR, `error map lists every error rally (${E.errors.length} vs ${errR})`);
  check(E.errors.filter((e) => e.norm).every((e) => e.norm[1] <= 0.01), "error contacts mirrored to the near end");
  const P = R.pressure;
  check(P.used + P.skipped <= P.withScore, "pressure: used + skipped <= with score");
  for (const p of Object.values(P.players)) check(p.pressure.den + p.normal.den === P.used, "pressure / other points partition the used points");
  const MV = R.movement;
  for (const [pid, p] of Object.entries(MV.players)) {
    check(p.topSpeed.v === null || (p.topSpeed.v > 0 && p.topSpeed.v < 8), `${pid} top speed sane (${p.topSpeed.v})`);
    check(Object.values(p.bySet).reduce((a, s) => a + s.rallies.v, 0) <= p.perRally.den, `${pid} per-set rallies`);
  }
}

console.log("synthetic with every score confident: pressure counts all points");
{
  const raw = structuredClone(syn.raw);
  for (const r of raw.rallies) if (r.score_before) { r.prov = { ...(r.prov ?? {}), score_before: { source: "manual", confidence: 1 } }; }
  const P = byId.pressure.compute(buildModel(raw));
  check(P.skipped === 0 && P.used === P.withScore, "manual scores never skipped");
  const raw2 = structuredClone(syn.raw);
  for (const r of raw2.rallies) if (r.score_before) r.prov = { ...(r.prov ?? {}), score_before: { source: "fused", confidence: 0.2 } };
  const P2 = byId.pressure.compute(buildModel(raw2));
  check(P2.used === 0 && !P2.available && P2.skipped === P2.withScore, "low-confidence scores all skipped");
  const rep = generate(buildModel(raw2), { run });
  check(rep.findings.every((f) => f.rule !== "pressure-points") && rep.notes.some((n) => n.rule === "pressure-points"), "pressure rule says so instead of guessing");
}

// ---------------------------------------------------------------------------
console.log("degraded: no tracks, nulls, unknown players");
{
  const deg = structuredClone(syn.raw);
  deg.tracks = null; deg.sidecars = {};
  deg.events.forEach((ev, i) => {
    if (i % 3 === 0) ev.court = null;
    if (ev.type === "hit" && i % 7 === 0) ev.player = null;
    if (ev.type === "hit" && i % 11 === 0) ev.player = "P9";
    if (i % 13 === 0) ev.t = null;
  });
  deg.rallies.forEach((r, i) => {
    if (i % 2) r.sides = null;
    if (i % 3 === 0) { r.winner_team = null; r.server = null; r.serving_team = null; r.last_hitter = null; }
    if (i % 4 === 0) r.end_reason = "unknown";
    if (i % 5 === 0) r.score_before = { points: ["??"] };
    if (i % 9 === 0) r.score_before = null;
  });
  deg.shots.forEach((s, i) => { if (i % 4 === 0) s.outcome = null; if (i % 6 === 0) s.type = "unknown"; });
  const { R: D, rep } = exercise(buildModel(deg), "degraded");
  check(D.formations && !D.formations.available, "formations unavailable without tracks");
  check(rep?.findings.every((f) => !["formation-points", "net-presence", "no-mans-land", "lob-follow", "stamina-movement"].includes(f.rule)), "no track findings without tracks");
  exercise(buildModel({ ...structuredClone(syn.raw), rallies: [], shots: [], events: [], segments: [], tracks: null, sidecars: {} }), "empty");
  exercise(buildModel({ ...structuredClone(syn.raw), tracks: null, sidecars: {}, players: syn.raw.players.slice(0, 3) }), "three-players");
  const gappy = structuredClone(syn.tracks);
  for (const sp of gappy.players.spans) { delete sp.data.P4; for (const c of Object.values(sp.data.P1 ?? {})) for (let i = 0; i < c.length; i += 3) c[i] = null; }
  exercise(buildModel({ ...structuredClone(syn.raw), tracks: gappy }), "gappy-tracks");
}

// ---------------------------------------------------------------------------
const REAL = "court7_2026-12-16";
if (existsSync(path.join(root, "data", REAL, "match.json"))) {
  console.log(`real match (${REAL})`);
  const real = load(REAL);
  const RM = buildModel({ ...real.raw, tracks: real.tracks });
  const t0 = Date.now();
  const { rep } = exercise(RM, "real");
  console.log(`  ${rep?.findings.length ?? 0} findings in ${Date.now() - t0} ms`);
  check((rep?.findings.length ?? 0) >= 5, "real match yields findings");
  check(rep?.notes.some((n) => n.rule === "pressure-points"), "real match: low-confidence scores reported");
  check(Date.now() - t0 < 5000, "real match report under 5 s");
} else console.log("real match not present: skipped");

console.log(`\n${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
