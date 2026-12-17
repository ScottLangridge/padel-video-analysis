// Points, definitions and missing data across the analyses (review 2026-12-17-web-2):
//   H1  no analysis counts a rally that is not a point; a lone serve fault is not a rally error
//   H4  "points won on serve / on return" have one definition in every table
//   M2  without shot data, shot stats are n/a (null), never 0
// Plain node: node tests/analyses/points.mjs
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { buildModel, isPoint } from "../../web/js/model.js";
import { analyses, run, runAll, invalidate } from "../../web/js/analyses/index.js";
import { endingShot, rallies, shots } from "../../web/js/analyses/util.js";
import { teamColumns } from "../../web/js/analyses/lineups.js";
import { generate } from "../../web/js/insights/engine.js";
import { matchSummary } from "../../web/js/insights/summary.js";
import { describePlayer } from "../../web/js/insights/descriptive.js";
import { winnerConfidence as confWinner } from "../../web/js/confidence.js";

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

/** Paths in a result that mention one of the rally ids or shot ids (rally_id / shot_id / id fields). */
function mentions(obj, rallyIds, shotIds, where = "", seen = new Set(), out = []) {
  if (!obj || typeof obj !== "object" || seen.has(obj)) return out;
  seen.add(obj);
  if (rallyIds.has(obj.rally_id) || shotIds.has(obj.shot_id) || shotIds.has(obj.id) || (obj.rally && rallyIds.has(obj.rally.id))) out.push(where);
  for (const [k, v] of Object.entries(obj)) {
    if (k === "rallyIds" && Array.isArray(v) && v.some((id) => rallyIds.has(id))) out.push(`${where}.rallyIds`);
    if (k === "x" && v && typeof v === "object") continue;   // chains rows keep the shot object itself
    mentions(v, rallyIds, shotIds, `${where}.${k}`, seen, out);
  }
  return out;
}

/** Every analysis and the insights report on a match: no trace of the non-point rallies. */
function noTraceOfNonPoints(match, label) {
  const np = match.rallies.filter((r) => !isPoint(r));
  check(np.length > 0, `${label}: the fixture has non-points (${np.length})`);
  const rallyIds = new Set(np.map((r) => r.id)), shotIds = new Set(np.flatMap((r) => (r.shots ?? []).map((x) => x.id)));
  const all = runAll(match);
  for (const a of analyses) {
    const res = all[a.id];
    check(!res?.error, `${label}: ${a.id} runs (${res?.error ?? ""})`);
    // The Rallies table lists every rally on purpose (marked point: false); its stats do not.
    const scan = a.id === "rallies" ? { ...res, rows: res.rows.filter((r) => r.point) } : res;
    const hits = mentions(scan, rallyIds, shotIds, a.id);
    check(!hits.length, `${label}: ${a.id} counts no non-point (${hits.slice(0, 3).join(", ")})`);
  }
  if (all.rallies?.rows) check(all.rallies.rows.filter((r) => !r.point).length === np.length, `${label}: the Rallies table still lists the non-points, marked`);
  const rep = generate(match, { run });
  const hits = mentions([...rep.findings, ...rep.observations].map((f) => ({ clips: f.clips })), rallyIds, shotIds, "insights");
  check(!hits.length, `${label}: no insight plays a non-point (${hits.slice(0, 3).join(", ")})`);
  check(shots(match).every((x) => !rallyIds.has(x.rally_id)) && rallies(match).every((r) => !rallyIds.has(r.id)), `${label}: accessors filter them`);
}

// ---------------------------------------------------------------------------
console.log("isPoint");
{
  const r = (o) => ({ winner_team: "A", end_reason: "winner", ...o });
  check(isPoint(r({})), "a decided rally is a point");
  check(!isPoint(r({ ext: { flags: ["adjudicated_not_a_point"] } })), "adjudicated not a point");
  check(!isPoint(r({ winner_team: null, ext: { score: { map_winner: null, map_not_a_point: true } } })), "skipped by the score path");
  check(!isPoint(r({ winner_team: null, end_reason: "let" })), "a let is not a point");
  check(isPoint(r({ winner_team: null, end_reason: "unknown" })), "an unknown result without a score model still counts");
  check(isPoint(r({ ext: { flags: ["adjudicated_not_a_point"] }, prov: { winner_team: { source: "manual" } } })), "a manual winner overrides the pipeline");
  check(!isPoint(r({ winner_team: null, prov: { winner_team: { source: "manual" } } })), "a manual 'no winner' is not a point");
  check(!isPoint(r({ not_a_point: true, prov: { winner_team: { source: "manual" } } })), "a person's 'not a point' wins over everything");
  const serveOnly = { last_hitter: "P1", end_reason: "net", shots: [{ type: "serve", player: "P1", outcome: "fault" }] };
  check(endingShot(serveOnly) === null, "endingShot: a lone serve fault has no ending rally shot");
  check(endingShot({ last_hitter: "P1", shots: [{ type: "serve", player: "P1" }, { type: "lob", player: "P3" }, { type: "volley", player: "P1", id: "v" }] })?.id === "v", "endingShot: the last hitter's shot");
}

// ---------------------------------------------------------------------------
console.log("synthetic: one rally adjudicated not a point, one lone serve fault");
{
  const raw = structuredClone(load("synthetic").raw);
  const target = raw.rallies.find((r) => r.winner_team && r.end_reason === "winner") ?? raw.rallies[3];
  target.ext = { ...(target.ext ?? {}), flags: ["adjudicated_not_a_point"] };
  const syn = load("synthetic");
  const M = buildModel({ ...raw, tracks: syn.tracks });
  noTraceOfNonPoints(M, "synthetic");
  // A lone serve fault ending a point: a serve fault, never a rally error (H1b, M6).
  const r = M.rallies.find((x) => isPoint(x) && x.shots?.length > 2 && x.server);
  r.shots = [{ ...r.shots[0], outcome: "fault", type: "serve" }];
  r.end_reason = "net"; r.last_hitter = r.server;
  invalidate(M);
  const O = run(M, "outcomes"), S = run(M, "serves");
  check(!Object.values(O.players).some((p) => p.errors.clips.some((c) => c.rally_id === r.id)), "lone serve fault: not a rally error");
  check(S.players[r.server].faults.clips.some((c) => c.rally_id === r.id), "lone serve fault: a serve fault");
}

// ---------------------------------------------------------------------------
console.log("Review-queue fields: error_type and a hand-set last_hitter");
{
  const syn = load("synthetic");
  const raw = structuredClone(syn.raw);
  const M0 = buildModel(structuredClone(raw));
  const ERR = ["error", "out_left", "out_right", "out_back", "net"];
  // An error point whose last two rally shots are by players of different teams.
  const pick = M0.rallies.find((r) => isPoint(r) && ERR.includes(r.end_reason) && r.shots?.length >= 3 &&
    r.shots.at(-1).type !== "serve" && r.shots.at(-2).type !== "serve" && r.shots.at(-1).team !== r.shots.at(-2).team);
  check(!!pick, "fixture: an error point with two rally shots by different teams");
  const derived = pick.last_hitter, other = pick.shots.at(-2).player;
  const O0 = run(M0, "outcomes");
  const proxyUnforced = O0.players[derived].unforced.clips.some((c) => c.rally_id === pick.id);
  const rr = raw.rallies.find((r) => r.id === pick.id);
  rr.last_hitter = other; rr.prov = { ...(rr.prov ?? {}), last_hitter: { source: "manual" } };
  rr.error_type = proxyUnforced ? "forced" : "unforced";   // the opposite of the estimate
  rr.verified = true;
  // A second error point, only re-typed (hitter from the data).
  const pick2 = M0.rallies.find((r) => r !== pick && isPoint(r) && ERR.includes(r.end_reason) && r.shots?.at(-1)?.type !== "serve" && r.last_hitter);
  const raw2 = raw.rallies.find((r) => r.id === pick2.id);
  const proxy2 = O0.players[pick2.last_hitter].unforced.clips.some((c) => c.rally_id === pick2.id);
  raw2.error_type = proxy2 ? "forced" : "unforced";
  const M = buildModel({ ...raw, tracks: syn.tracks });
  const r = M.index.rallies.get(pick.id);
  check(r.last_hitter === other, "model keeps the hand-set last hitter");
  check(endingShot(r)?.player === other, "endingShot: the hand-set last hitter's own last shot");
  const O = run(M, "outcomes");
  const has = (st, id) => st.clips.some((c) => c.rally_id === id);
  check(has(O.players[other].errors, pick.id) && !has(O.players[derived].errors, pick.id), "outcomes: the error moves to the hand-set last hitter");
  check(has(O.players[other][rr.error_type], pick.id) && !has(O.players[other][rr.error_type === "forced" ? "unforced" : "forced"], pick.id), `outcomes: error_type "${rr.error_type}" wins over the estimate`);
  check(has(O.players[pick2.last_hitter][raw2.error_type], pick2.id) && !has(O.players[pick2.last_hitter][raw2.error_type === "forced" ? "unforced" : "forced"], pick2.id), "outcomes: error_type alone re-types the error");
  check(has(O.players[other].errorsChecked, pick.id) && O.players[pick2.last_hitter].errorsChecked.v >= 1, "outcomes: hand-typed errors counted");
  const E = run(M, "error-map");
  const e = E.errors.find((x) => x.rally_id === pick.id);
  check(e?.player === other && e.errorType === rr.error_type, "error map: hand-set hitter and error type");
  const C = run(M, "chains");
  check(Object.values(C.players[derived].types).every((t) => !has(t.error ?? { clips: [] }, pick.id)), "chains: the data's last shot no longer ends the point with an error");
  check(Object.values(C.players[other].types).some((t) => has(t.error ?? { clips: [] }, pick.id)), "chains: the hand-set last hitter's shot ends it");
  check(confWinner(r) === 1, "a verified rally counts as confidence 1");
  // A hand-set last hitter with no shot in the rally: the error is still theirs (rally clip).
  const raw3 = structuredClone(raw);
  const r3 = raw3.rallies.find((x) => x.id === pick2.id);
  const noShot = M.players.map((p) => p.id).find((p) => !pick2.shots.some((x) => x.player === p));
  if (noShot) {
    r3.last_hitter = noShot; r3.prov = { ...(r3.prov ?? {}), last_hitter: { source: "manual" } };
    const O3 = run(buildModel({ ...raw3, tracks: syn.tracks }), "outcomes");
    check(has(O3.players[noShot].errors, pick2.id), "a hand-set last hitter without a shot still gets the error");
  }
  // Player card descriptive list: rates with a direction and n >= minN, against the pooled average.
  const D = describePlayer(run(M, "comparison"), "P1", { minN: 15, top: 6 });
  check(D.length > 0 && D.length <= 6 && D.every((d) => d.den >= 15 && d.better && Math.abs(d.diff - (d.v - d.avg)) < 1e-12), "descriptive profile: directed rates, n >= 15");
  check(D.every((d, i) => !i || Math.abs(D[i - 1].diff) >= Math.abs(d.diff)), "descriptive profile: sorted by distance from the average");
}

// ---------------------------------------------------------------------------
const REAL = "court7_2026-12-16";
if (existsSync(path.join(root, "data", REAL, "match.json"))) {
  console.log(`real match (${REAL})`);
  const real = load(REAL);
  const M = buildModel({ ...real.raw, tracks: real.tracks });
  noTraceOfNonPoints(M, "real");
  // H4: one definition of points won on serve / on return in both Stats tables.
  const P = run(M, "partnerships"), C = run(M, "comparison");
  const row = (id) => C.rows.find((x) => x.id === id);
  for (const col of teamColumns(M)) {
    const pair = P.pairs.find((p) => p.id === [...col.players].sort().join("+"));
    const sv = row("servePts").teams[col.id], rt = row("returnPtsPair").teams[col.id];
    // The partnership is merged over line-ups: compare only when it played a single line-up.
    if (P.pairs.filter((p) => p.id === pair?.id).length !== 1 || teamColumns(M).filter((c) => [...c.players].sort().join("+") === pair.id).length !== 1) continue;
    check(sv?.num === pair.servePts.num && sv?.den === pair.servePts.den, `${col.id}: on serve ${sv?.num}/${sv?.den} = partnerships ${pair.servePts.num}/${pair.servePts.den}`);
    check(rt?.num === pair.returnPts.num && rt?.den === pair.returnPts.den, `${col.id}: on return ${rt?.num}/${rt?.den} = partnerships ${pair.returnPts.num}/${pair.returnPts.den}`);
  }
  // M8: pair distance is per player, on the player scale.
  for (const col of teamColumns(M)) {
    const mv = run(col.slice, "movement");
    const mean = col.players.map((p) => mv.players[p].perRally.v).reduce((x, y) => x + y, 0) / col.players.length;
    check(Math.abs(row("distRally").teams[col.id].v - mean) < 1e-9, `${col.id}: pair distance per rally is the partners' mean`);
  }
  // H5: counts never carry a best mark.
  check(["winners", "errors", "faults", "aces"].every((id) => !row(id).best.length), "no best mark on counts");

  // M2: what --no-astra produces: no shots, events, winners, end reasons, servers, scores or teams.
  const raw = structuredClone(real.raw);
  raw.shots = []; raw.events = [];
  for (const r of raw.rallies) {
    for (const k of ["winner_team", "end_reason", "server", "serving_team", "last_hitter", "score_before", "teams"]) delete r[k];
    r.ext = {}; r.prov = {};
  }
  const N = buildModel({ ...raw, tracks: real.tracks });
  const all = runAll(N);
  for (const a of analyses) check(!all[a.id]?.error, `no-astra: ${a.id} runs (${all[a.id]?.error ?? ""})`);
  for (const [pid, p] of Object.entries(all.outcomes.players)) check(p.winners.v === null && p.errors.v === null && p.shots.v === null, `no-astra: ${pid} winners / errors are n/a`);
  for (const [pid, p] of Object.entries(all.serves.players)) check(p.serves.v === null && p.faults.v === null, `no-astra: ${pid} serves / faults are n/a`);
  check(all.hits.players.P1.hits.v === null, "no-astra: hits n/a");
  check(all.rallies.summary.meanShots.v === null && all.rallies.byShots === null, "no-astra: rally length in shots is n/a");
  check(all.partnerships.pairs.every((p) => p.won.v === null), "no-astra: points won n/a");
  check(matchSummary(N, { partnerships: all.partnerships }).longest === null, "no-astra: no 'longest rally 0 shots'");
  check(C.rows.length === all.comparison.rows.length && ["winners", "errors", "serves", "faults"].every((id) => Object.values(all.comparison.rows.find((x) => x.id === id).players).every((s) => s?.v === null)),
    "no-astra: Stats rows show n/a, so 'hide rows with no data' hides them");
  check(isNum(all.movement.players.P1.distance.v), "no-astra: tracks still give movement");
} else console.log("real match not present: skipped");

console.log(`\n${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
