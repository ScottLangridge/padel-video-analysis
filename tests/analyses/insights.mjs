// Tests for the coaching analyses (formations, net-gaining, chains, pressure, error map,
// movement intensity) and the insights engine + rules. Plain node:
//   node tests/analyses/insights.mjs
// Synthetic match, degraded copies (no tracks, nulls, empty), and the real match when its
// data is present: nothing may throw, numbers must be sane, and no finding may be stated
// from a sample below its rule's minimum.
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { buildModel, isPoint } from "../../web/js/model.js";
import { shotBeforeEnd } from "../../web/js/analyses/formations.js";
import { endingShot } from "../../web/js/analyses/util.js";
import { byId, run } from "../../web/js/analyses/index.js";
import { classifyScore } from "../../web/js/analyses/pressure.js";
import { windowSpeeds, cleanRuns, sprintsOf, topSpeedOf, quantile } from "../../web/js/analyses/movement.js";
import { formationOf } from "../../web/js/analyses/common/formation.js";
import { returnOf, returnDepth } from "../../web/js/analyses/returns.js";
import { correlation } from "../../web/js/analyses/coordination.js";
import { comebackIn, bestScore, gamesOf, resolvePlaylist } from "../../web/js/analyses/highlights.js";
import { generate, admissible, score, minNOf, pValue } from "../../web/js/insights/engine.js";
import { fisher, binomialTest, benjaminiHochberg, signFlipTest, permutationTest, wilson } from "../../web/js/analyses/common/stats.js";
import { insightSettings } from "../../web/js/insights/settings.js";
import { rules } from "../../web/js/insights/rules/index.js";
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
const NEW = ["formations", "net-gaining", "chains", "pressure", "error-map", "movement", "returns", "coordination", "highlights", "reaction"];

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
  const minOf = Object.fromEntries(rules.map((r) => [r.id, minNOf(r)]));
  for (const f of [...rep.findings, ...rep.observations]) {
    const ns = [f.n, f.evidence?.a?.n, f.evidence?.b?.n].filter((x) => x !== undefined);
    check(ns.every((n) => n >= minOf[f.rule]), `${label}: ${f.rule} respects min N (${ns} >= ${minOf[f.rule]})`);
    check(f.headline && /\d/.test(f.headline), `${label}: ${f.rule} headline has numbers: ${f.headline}`);
    check(f.score >= 0 && f.score <= 1, `${label}: score in [0,1]`);
    check(["strength", "weakness", "info"].includes(f.polarity), `${label}: polarity`);
    if (!f.descriptive) check(isNum(f.p) && isNum(f.q) && f.q <= rep.q + 1e-12, `${label}: ${f.rule} passed the false-discovery control (q ${f.q})`);
  }
  check(rep.findings.every((f) => !f.descriptive && f.players.length), `${label}: ranked findings are tested and about players`);
  check(rep.tested >= rep.findings.length && rep.rejected === rep.tested - rep.findings.length - rep.observations.filter((f) => !f.descriptive).reduce((a, f) => a + (f.mergedFrom?.length ?? 1), 0), `${label}: tested = kept + rejected`);
  // No rule states the same personal finding for every player (H2): that is a match pattern.
  const ids = (match.players ?? []).map((p) => p.id);
  for (const rid of new Set(rep.findings.map((f) => f.rule))) {
    for (const pol of ["strength", "weakness"]) {
      const covered = new Set(rep.findings.filter((f) => f.rule === rid && f.polarity === pol && f.players.length === 1).map((f) => f.players[0]));
      check(!(ids.length >= 2 && ids.every((p) => covered.has(p))), `${label}: ${rid} ${pol} is not stated for every player`);
    }
  }
  check(rep.findings.every((f, i, a) => !i || a[i - 1].score >= f.score), `${label}: ranked by score`);
  check(new Set(rep.findings.map((f) => f.key)).size === rep.findings.length, `${label}: deduped by key`);
  for (const [pid, p] of Object.entries(rep.players)) {
    check(p.strengths.length <= 3 && p.weaknesses.length <= 3, `${label}: ${pid} at most 3 per list`);
    check(p.strengths.every((f) => f.polarity === "strength" && f.players.length === 1 && f.players[0] === pid), `${label}: ${pid} strengths are theirs alone`);
    check(p.partner.every((f) => f.players.length >= 2 && f.players.includes(pid)), `${label}: ${pid} partner findings include them`);
  }
  try { const S = matchSummary(match, { partnerships: run(match, "partnerships") }); check(S.rallies === (match.rallies ?? []).filter(isPoint).length, `${label}: summary counts points`); }
  catch (e) { check(false, `${label}: summary threw ${e.stack}`); }
  return { R, rep };
}

// ---------------------------------------------------------------------------
console.log("stats helpers");
{
  const w = wilson(9, 12);
  check(w.lo < 0.75 && w.hi > 0.75 && w.lo > 0.4, `wilson 9/12 (95%) (${w.lo.toFixed(2)}–${w.hi.toFixed(2)})`);
  check(wilson(0, 0).p === null, "wilson n=0");
  check(Math.abs(fisher({ k: 3, n: 4 }, { k: 1, n: 4 }) - 0.4857) < 1e-3, `Fisher: the tea-tasting table (${fisher({ k: 3, n: 4 }, { k: 1, n: 4 }).toFixed(4)})`);
  check(Math.abs(fisher({ k: 9, n: 12 }, { k: 4, n: 15 }) - fisher({ k: 4, n: 15 }, { k: 9, n: 12 })) < 1e-12 && fisher({ k: 9, n: 12 }, { k: 4, n: 15 }) < 0.05, "Fisher: symmetric, 9/12 vs 4/15 significant");
  check(Math.abs(fisher({ k: 3, n: 5 }, { k: 2, n: 5 }) - 1) < 1e-9 && fisher({ k: 0, n: 0 }, { k: 2, n: 5 }) === 1, "Fisher: 3/5 vs 2/5 = 1; empty side = 1");
  check(binomialTest({ k: 1, n: 20 }, 0.5) < 1e-3 && binomialTest({ k: 4, n: 10 }, 0.5) > 0.5, "binomial test against p0");
  const bh = benjaminiHochberg([0.01, 0.04, 0.03, 0.2], 0.1);
  check(bh.pass.join() === "true,true,true,false" && Math.abs(bh.adjusted[0] - 0.04) < 1e-12, "Benjamini–Hochberg step-up");
  check(benjaminiHochberg([0.04, 0.5, 0.6, 0.7, 0.8], 0.1).pass.every((x) => !x), "BH: one p = 0.04 among 5 does not survive");
  check(signFlipTest(Array.from({ length: 20 }, (_, i) => 0.1 + i * 0.01)).p < 0.01 && signFlipTest([0.1, -0.1, 0.2, -0.2, 0.05, -0.05]).p > 0.5, "sign-flip test");
  check(permutationTest([1, 2, 3, 2, 1, 2, 3, 2], [5, 6, 7, 6, 5, 6, 7, 6]).p < 0.01 && permutationTest([1, 2, 3, 4], [1, 2, 3, 4]).p > 0.9, "permutation test");
  check(signFlipTest([1, 2, 3, 4, 5, 6], { seed: 3 }).p === signFlipTest([1, 2, 3, 4, 5, 6], { seed: 3 }).p, "permutation tests are deterministic");
  check(formationOf("net", "net") === "bothNet" && formationOf("back", "net") === "split" && formationOf("mid", "back") === "other" && formationOf(null, "net") === null, "formationOf");
  check(quantile([1, 2, 3, 4, 5], 0.5) === 3 && quantile([], 0.5) === null, "quantile");
  const run5 = Array.from({ length: 20 }, (_, i) => ({ t: i * 0.2, x: 0, y: i < 10 ? -8 : -8 + (i - 9) * 0.8 }));   // still, then 4 m/s
  const sp = windowSpeeds(run5, { maxGap: 1, maxSpeed: 8 });
  check(sp.length > 10 && Math.abs(Math.max(...sp.map((s) => s.v)) - 4) < 0.05 && sp[0].v < 0.1, "windowSpeeds sees the run at full speed (no smoothing loss)");
  check(sprintsOf(sp, { sprintSpeed: 3, sprintMin: 0.6 }).length === 1, "one sprint");
  check(sprintsOf(sp, { sprintSpeed: 4.5, sprintMin: 0.6 }).length === 0, "no sprint above the true speed");
  const jump = [{ t: 0, x: 0, y: 0 }, { t: 0.2, x: 0, y: 5 }, { t: 0.4, x: 0, y: 5 }];
  check(windowSpeeds(jump, { maxGap: 1, maxSpeed: 8 }).length === 0, "tracking jumps are not speed");
  // An identity switch of 1.4 m (7 m/s over one step, under maxSpeed) between still samples is cut out.
  const swap = Array.from({ length: 12 }, (_, i) => ({ t: i * 0.2, x: i < 6 ? 0 : 1.4, y: -8 }));
  check(windowSpeeds(swap, { maxGap: 1, maxSpeed: 8 }).every((s) => s.v < 0.5), "isolated jump step rejected");
  // A one-sample spike is removed by the median filter.
  const spike = Array.from({ length: 12 }, (_, i) => ({ t: i * 0.2, x: i === 5 ? 0.9 : 0, y: -8 }));
  check(windowSpeeds(spike, { maxGap: 1, maxSpeed: 8 }).every((s) => s.v < 0.1), "one-sample spike filtered");
  // Jitter of the real tracks (sigma ~0.04 m per axis) on a still player stays near the noise floor.
  let seed = 7; const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 - 0.5; };
  const still = Array.from({ length: 500 }, (_, i) => ({ t: i * 0.2, x: rnd() * 0.14, y: -8 + rnd() * 0.14 }));
  check(quantile(windowSpeeds(still, { maxGap: 1, maxSpeed: 8 }).map((s) => s.v), 0.95) < 0.6, "jitter stays below the sprint threshold");
  check(cleanRuns([{ t: 0, x: 0, y: 0 }, { t: 2, x: 0, y: 0 }], { maxGap: 1, maxSpeed: 8 }).length === 0, "gaps split runs");
  const peaks = [5, 4, 3, 9, 2, 1, 1, 1, 1, 1, 1].map((v) => ({ v }));
  check(topSpeedOf(peaks, { topN: 5, minRallies: 10 }).v === 4 && topSpeedOf(peaks.slice(0, 5), { topN: 5, minRallies: 10 }).v === null, "top speed = median of the 5 best peaks (one glitch does not set it)");
}

console.log("returns and coordination helpers");
{
  const sv = { type: "serve", player: "P1", team: "A" };
  const ret = { type: "forehand", player: "P3", team: "B", contact_court: [-3, 8] };
  const third = { type: "volley", player: "P2", team: "A", contact_court: [1, -3] };
  const o = returnOf({ shots: [{ ...sv, outcome: "fault" }, sv, ret, third] });
  check(o && o.ret === ret && o.serve === sv && o.next === third, "returnOf: the shot after the last serve");
  check(returnOf({ shots: [sv] }) === null && returnOf(null) === null, "returnOf: no return");
  check(returnDepth(o)?.m === 3 && returnDepth(o).source === "next", "depth from the next contact");
  check(returnDepth({ ret: { ...ret, bounce: { court: [0, -8.5] } }, next: third })?.source === "bounce", "depth from the bounce first");
  check(returnDepth({ ret: { ...ret, bounce: { court: [0, 6] } }, next: null }) === null, "a bounce on the returner's own half is not a landing");
  check(returnDepth({ ret, next: { ...third, team: "B" } }) === null, "the returner's partner is not the next contact");
  const xs = Array.from({ length: 20 }, (_, i) => i);
  check(Math.abs(correlation(xs, xs.map((x) => 2 * x + 1)) - 1) < 1e-9 && Math.abs(correlation(xs, xs.map((x) => -x)) + 1) < 1e-9, "correlation ±1");
  check(correlation([1, 2], [1, 2]) === null && correlation(xs, xs.map(() => 3)) === null, "correlation: too few / no variance -> null");
}

console.log("highlights helpers");
{
  const R = (w, i) => ({ id: `R${i}`, winner_team: w });
  const game = (ws) => ({ key: "1|2-2", rallies: ws.split("").map((w, i) => R(w === "-" ? null : w, i)) });
  const c = comebackIn(game("BBBAAAAA"), 2, { golden: false });
  check(c && c.team === "A" && c.deficit === 3 && c.rallies.length === 5, "0-40 to game: comeback from 3 down");
  check(comebackIn(game("ABAB-AA")) === null, "never 2 down: no comeback");
  check(comebackIn(game("BBAAAA"))?.rallies[0].id === "R2", "the reel starts at the low point");
  check(comebackIn(game("BBBBBAAAAAA")) === null, "a deficit above 3 in a normal game means mixed games: skipped");
  check(comebackIn({ key: "1|6-6", rallies: game("BBBBAAAAAAA").rallies }, 2)?.deficit === 4, "tie-breaks can be 4 down");
  check(comebackIn(game("BBAAAAAA"), 2, { golden: true }) === null, "more than 7 points with golden point: skipped");
  check(comebackIn(game("BBA")) === null && comebackIn(game("AABBBAB")) === null, "rally winners that do not add up to a won game: skipped");
  check(comebackIn(game("ABBBAAA"), 2, { golden: true })?.deficit === 2 && comebackIn(game("ABBBAAA")) === null, "4-3 wins only with golden point");
  check(comebackIn(game("AABBA")) === null, "the low point is never the winning point itself");
  const shots = (n, hitters) => Array.from({ length: n }, (_, i) => ({ type: i ? ["forehand", "volley", "lob", "smash"][i % 4] : "serve", player: `P${(i % hitters) + 1}` }));
  const a = bestScore({ winner_team: "A", rally_length: 20, shots: shots(20, 4), prov: { winner_team: { source: "manual" } } }, 20);
  const b = bestScore({ winner_team: "A", rally_length: 20, shots: shots(20, 2).map((x) => ({ ...x, type: x.type === "serve" ? "serve" : "unknown" })), prov: { winner_team: { confidence: 0.4 } } }, 20);
  check(Math.abs(a.score - 1) < 1e-9 && b.score < a.score && b.variety >= 0.25, `best score: length × confidence × variety (${a.score.toFixed(2)} > ${b.score.toFixed(2)})`);
  check(gamesOf({ rallies: [{ start_t: 1, score_before: { games: [0, 0] } }, { start_t: 2, score_before: { games: [0, 0] } }, { start_t: 3, score_before: { games: [1, 0] } }, { start_t: 4 }] }).length === 2, "games grouped by score");
  const HL = { byId: { best: { id: "best", title: "Best points", rallyIds: ["R1", "R2"] }, "winners-P1": { id: "winners-P1", player: "P1", rallyIds: ["R3"] }, comebacks: { id: "comebacks", rallyIds: [] } } };
  const pm = { players: [{ id: "P1", name: "Ann" }] };
  const rp = resolvePlaylist(pm, "best", HL), rw = resolvePlaylist(pm, "winners-P1", HL);
  check(rp?.id === "best" && rp.rallyIds.join() === "R1,R2" && rp.label === "Best points" && rw?.label === "Ann: winners", "resolvePlaylist: rallies and banner label");
  check(resolvePlaylist(pm, "comebacks", HL) === null && resolvePlaylist(pm, "nope", HL) === null, "resolvePlaylist: empty or unknown playlist -> null");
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

console.log("engine: admissibility, tests, false-discovery control, merging");
{
  const rule = { id: "t", minN: 12 };
  const strong = { a: { k: 35, n: 40 }, b: { k: 10, n: 40 } };
  const base = { headline: "X won 9/12 (75%)", magnitude: 0.4, confidence: 0.8, n: 12, evidence: { a: { k: 9, n: 12 }, b: { k: 4, n: 15 } } };
  check(admissible(base, rule), "n = minN admitted");
  check(!admissible({ ...base, n: 11 }, rule), "n < minN rejected");
  check(!admissible({ ...base, n: 7 }, { id: "low", minN: 3 }), "the floor wins over a lower rule minN");
  check(!admissible({ ...base, evidence: { a: { k: 12, n: 12 }, b: { k: 1, n: 5 } } }, rule), "small comparison group rejected");
  check(!admissible({ ...base, n: undefined, evidence: { descriptive: true } }, rule), "no n rejected");
  check(!admissible({ ...base, evidence: undefined }, rule), "no evidence rejected");
  check(pValue({ descriptive: true }) === null && pValue({ p: 0.02 }) === 0.02 && pValue(strong) < 1e-5, "pValue per evidence kind");
  check(score({ ...base }) > score({ ...base, confidence: 0.4 }), "confidence lowers the score");
  const S = insightSettings();
  check(S.engine.q === 0.1 && S.rules["lob-follow"].minN >= 8, "settings: defaults");
  const mk = (pid, extra = {}) => ({ ...base, n: 40, players: [pid], polarity: "strength", evidence: strong, ...extra });
  const tiny = { id: "tiny", category: "Shots", needs: [], evaluate: () => [{ ...mk("P1"), n: 3 }, { note: "hello" }] };
  const boom = { id: "boom", category: "Shots", needs: [], evaluate: () => { throw new Error("x"); } };
  const ok = { id: "ok", category: "Shots", needs: [], evaluate: () => [mk("P1"), mk("P1", { magnitude: 0.1 })] };
  const weak = { id: "weak", category: "Shots", needs: [], evaluate: () => [mk("P2", { evidence: { a: { k: 21, n: 40 }, b: { k: 19, n: 40 } } })] };
  const untested = { id: "untested", category: "Shots", needs: [], evaluate: () => [mk("P3", { evidence: { foo: 1 } })] };
  const descr = { id: "descr", category: "Net play", needs: [], evaluate: () => [mk("P1", { players: [], polarity: "info", evidence: { descriptive: true } })] };
  const everyone = { id: "everyone", category: "Net play", title: "Everyone", needs: [], evaluate: () => ["P1", "P2", "P3", "P4"].map((p) => mk(p, { polarity: "weakness" })) };
  const m = buildModel(load("synthetic").raw);
  const rep = generate(m, { rules: [tiny, boom, ok, weak, untested, descr], run });
  check(rep.findings.length === 1 && rep.findings[0].rule === "ok" && rep.findings[0].magnitude === 0.4, "tiny sample dropped, duplicate key keeps the best");
  check(rep.small === 1 && rep.tested === 3 && rep.rejected === 1, `counts: small ${rep.small}, tested ${rep.tested}, rejected ${rep.rejected}`);
  check(rep.notes.some((n) => n.note === "hello") && rep.errors.some((e) => e.rule === "boom") && rep.errors.some((e) => e.rule === "untested"), "notes, rule errors and untested candidates reported");
  check(rep.observations.length === 1 && rep.observations[0].descriptive && rep.observations[0].rule === "descr", "descriptive candidates are observations, not tested");
  check(rep.players.P1.strengths.length === 1, "player card gets the finding");
  const rep2 = generate(m, { rules: [everyone], run });
  check(rep2.findings.length === 0 && rep2.observations.length === 1 && rep2.observations[0].players.length === 0 && rep2.observations[0].mergedFrom.length === 4,
    "a finding for every player becomes one match observation");
  check(Object.values(rep2.players).every((p) => !p.weaknesses.length), "...and no player card lists it");
  // Many weak comparisons: individually p < 0.05 now and then, BH keeps (almost) none.
  const noise = { id: "noise", category: "Shots", needs: [], evaluate: () => Array.from({ length: 100 }, (_, i) => mk("P1", { key: `n${i}`, evidence: { a: { k: 20 + (i % 7) - 3, n: 40 }, b: { k: 20, n: 40 } } })) };
  check(generate(m, { rules: [noise], run }).findings.length === 0, "BH: 100 noise comparisons give no finding");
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
    const s = ["bothNet", "split", "bothBack", "other"].reduce((a, k) => a + (p.share[k].v ?? 0), 0);
    check(Math.abs(s - 1) < 1e-6, `${p.id} formation shares sum to 1`);
  }
  const withBefore = M.rallies.filter((r) => isPoint(r) && r.winner_team && shotBeforeEnd(r)).length;
  const counted = Object.values(F.pairs).reduce((a, p) => a + Object.values(p.beforeEnd).reduce((b, x) => b + x.den, 0) + p.unknownLast, 0);
  check(counted === 2 * withBefore, `every decided point with a shot before the end counted for both pairs (${counted} vs ${2 * withBefore})`);
  const N = R["net-gaining"];
  check(N.lobs.length >= M.shots.filter((s) => s.type === "lob").length, "every typed lob considered");
  for (const p of Object.values(N.players)) check(p.netWon.den <= p.lobs.v && (p.netWon.v === null || (p.netWon.v >= 0 && p.netWon.v <= 1)), "net-won within lobs");
  const C = R.chains;
  const nShots = Object.values(C.players).reduce((a, p) => a + Object.values(p.types).reduce((b, t) => b + t.n.v, 0), 0);
  check(nShots > 0 && nShots <= M.shots.length, "chains cover the shots");
  for (const p of Object.values(C.players)) check(p.all.pointWon.num + p.all.pointLost.num === p.all.pointWon.den, "won + lost = decided");
  const E = R["error-map"];
  const errR = M.rallies.filter((r) => isPoint(r) && ["error", "out_left", "out_right", "out_back", "net"].includes(r.end_reason) && r.last_hitter && endingShot(r)).length;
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

{
  const RT = R.returns;
  for (const [pid, p] of Object.entries(RT.players)) {
    check(p.sides.deuce.returns.v + p.sides.ad.returns.v <= p.returns.v, `${pid} returns: sides partition`);
    check(Object.values(p.depthZones).reduce((a, z) => a + z.num, 0) === p.depth.num, `${pid} returns: depth zones add up`);
    check(p.errors.num <= p.returns.v && p.inPct.num + p.errors.num <= p.returns.v + 0, `${pid} returns: errors and ins within returns`);
    check(p.pointsWon.num + p.pointsLost.num === p.pointsWon.den, `${pid} returns: won + lost = decided`);
  }
  check(RT.returns.length === Object.values(RT.players).reduce((a, p) => a + p.returns.v, 0) + RT.returns.filter((e) => !RT.players[e.player]).length, "every return attributed or unknown");
  const HL = R.highlights;
  check(["longest", "most-hits", "best", "comebacks"].every((id) => HL.byId[id]), "highlight reels present");
  for (const pl of HL.playlists) {
    check(pl.rallyIds.every((id) => M.index.rallies.has(id)), `${pl.id}: rallies exist`);
    check(new Set(pl.rallyIds).size === pl.rallyIds.length, `${pl.id}: no rally twice`);
    check(pl.rallyIds.length <= (["longest", "most-hits", "best"].includes(pl.id) ? 10 : Infinity), `${pl.id}: top 10`);
  }
  for (const p of M.players) check(HL.byId[`winners-${p.id}`].items.length === M.rallies.filter((r) => isPoint(r) && r.end_reason === "winner" && r.last_hitter === p.id).length, `${p.id}: every winner in the reel`);
  const CO = R.coordination;
  check(CO.available, "coordination available with tracks");
  for (const [id, P] of Object.entries(CO.pairs)) {
    check(P.players.length === 2 && id === [...P.players].sort().join("+"), `${id}: pair id`);
    check(P.gapShare.v === null || (P.gapShare.v >= 0 && P.gapShare.v <= 1), `${id}: gap share in [0,1]`);
    for (const k of ["corrX", "corrY"]) check(P[k].v === null || Math.abs(P[k].v) <= 1 + 1e-9, `${id}: ${k} in [-1,1]`);
    check(P.lateral.v === null || (P.lateral.v >= 0 && P.lateral.v <= 10.5), `${id}: lateral spacing on court`);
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
  console.log(`  tested ${rep?.tested}, kept ${rep?.findings.length}, rejected ${rep?.rejected}, observations ${rep?.observations.length}`);
  for (const f of rep?.findings ?? []) console.log(`    ${f.rule} ${f.polarity} p=${f.p.toExponential(1)} ${f.headline}`);
  check((rep?.findings.length ?? 0) >= 1, "real match yields findings");
  check(rep?.notes.some((n) => n.rule === "pressure-points"), "real match: low-confidence scores reported");
  check(Date.now() - t0 < 5000, "real match report under 5 s");
  const MV = run(RM, "movement");
  for (const [pid, p] of Object.entries(MV.players)) check(p.topSpeed.v > 3 && p.topSpeed.v < 7, `real ${pid}: top speed in the plausible padel range (${p.topSpeed.v?.toFixed(2)} m/s)`);
  const CO = run(RM, "coordination");
  // one pairing per partnership that played points (practice rallies are not points)
  const partnerships = new Set(RM.rallies.filter(isPoint).flatMap((r) => Object.values(r.teams ?? {}).map((ps) => [...ps].sort().join("+"))));
  check(Object.keys(CO.pairs).length === partnerships.size, `real: one pairing per partnership that played points (${Object.keys(CO.pairs).length} vs ${partnerships.size})`);
  const RT = run(RM, "returns");
  check(Object.values(RT.players).every((p) => p.returns.v > 20 && p.depth.num > 20), "real: returns and depths per player");
} else console.log("real match not present: skipped");

console.log(`\n${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
