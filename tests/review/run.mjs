// Review queue tests: queue builders, clip windows, what each answer writes, the override
// layer and server calls an answer produces (and its undo), live score / confidence updates,
// and session persistence. Plain node, no DOM.
//   node tests/review/run.mjs
// Python parity for the new override fields: tests/model/cases.json case "review answers"
// (tests/model/run.mjs) and tests/pipeline/test_review_fields.py (validation).
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

// Browser globals the modules touch: localStorage (override layer, session) and fetch (persist).
const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
const calls = [];
let server = { schema: "padel-overrides/1" };
globalThis.fetch = async (url, o = {}) => {
  const method = o.method ?? "GET";
  calls.push({ method, url, body: o.body ? JSON.parse(o.body) : null });
  if (method === "GET") return { ok: true, status: 200, headers: { get: () => '"e1"' }, json: async () => structuredClone(server) };
  if (method === "PUT") server = JSON.parse(o.body);
  if (method === "PATCH") server = JSON.parse(o.body);   // the layer is the whole local layer here
  return { ok: true, status: 200 };
};

const { buildModel, isPoint } = await import("../../web/js/model.js");
const D = await import("../../web/js/views/review-data.js");
const { writeRallyFields, undoRallyFields } = await import("../../web/js/ui/results.js");
const conf = await import("../../web/js/confidence.js");

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const load = (id) => {
  const dir = path.join(root, "data", id);
  const raw = JSON.parse(readFileSync(path.join(dir, "match.json"), "utf8"));
  raw.tracks = null;
  return buildModel(raw);
};

let fails = 0, passes = 0;
const check = (c, msg) => { if (c) passes++; else { fails++; console.error(`  FAIL ${msg}`); } };
const state = () => { const ev = []; return { ev, emit: (e, x) => ev.push(e), on: () => () => {}, get: () => null }; };
const flush = () => new Promise((r) => setTimeout(r, 0));

// ---------------------------------------------------------------- queue builders
console.log("queues (synthetic)");
{
  const m = load("synthetic");
  const all = D.buildQueue(m, "all");
  check(all.length === m.rallies.length && all.every((x, i, a) => !i || m.index.rallies.get(a[i - 1].id).start_t <= m.index.rallies.get(x.id).start_t), "all: every rally, in time order");
  check(D.buildQueue(m, "lost").length === 0 && D.buildQueue(m, "errors").length === 0, "player queues need a player");
  const lost = D.buildQueue(m, "lost", { player: "P1" });
  check(lost.length > 0 && lost.every(({ id }) => { const r = m.index.rallies.get(id); return isPoint(r) && r.winner_team && r.winner_team !== D.teamOf(m, r, "P1"); }), `lost: only points P1's pair lost (${lost.length})`);
  const errs = D.buildQueue(m, "errors", { player: "P1" });
  check(errs.every(({ id }) => { const r = m.index.rallies.get(id); return r.last_hitter === "P1" && D.ERROR_REASONS.includes(r.end_reason); }), `errors: P1's point-ending errors (${errs.length})`);
  const uns = D.buildQueue(m, "unsure");
  const cs = uns.map(({ id }) => { const r = m.index.rallies.get(id); return r.winner_team ? conf.winnerConfidence(r) ?? 0 : -1; });
  check(cs.every((c, i) => !i || cs[i - 1] <= c) && cs.every((c) => c < D.UNSURE_BELOW), "unsure: below the threshold, lowest confidence first");
  const c = D.clipFor(m, m.rallies[3]);
  const r3 = m.rallies[3];
  check(Math.abs(c.t1 - (r3.end_t + D.CLIP.post)) < 1e-9 && c.t0 >= r3.start_t - D.CLIP.pre && c.t0 >= r3.end_t - D.CLIP.tail - 1e-9, "clip: last 6 s + 1.5 s post-roll");
  const w = D.clipFor(m, r3, { whole: true });
  check(Math.abs(w.t0 - Math.max(0, r3.start_t - D.CLIP.pre)) < 1e-9, "clip: whole rally from its start");
}

const REAL = "court7_2026-12-16";
if (existsSync(path.join(root, "data", REAL, "match.json"))) {
  console.log("queues (real match)");
  const m = load(REAL);
  const fl = D.buildQueue(m, "flagged");
  const ids = new Set(fl.map((x) => x.id));
  const adjudicated = m.rallies.filter((r) => (r.ext?.flags ?? []).includes("adjudicated_not_a_point"));
  check(adjudicated.length > 0 && adjudicated.every((r) => ids.has(r.id)), `flagged: every adjudicated non-point (${adjudicated.length})`);
  check(fl.every((x) => x.why.length), "flagged: each item says why");
  check(m.rallies.filter((r) => /over before its clip/.test(r.ext?.end_trim?.note ?? "")).every((r) => ids.has(r.id)), "flagged: rallies already over when their clip starts");
  for (const p of ["P1", "P2", "P3", "P4"]) {
    const lost = D.buildQueue(m, "lost", { player: p });
    check(lost.every(({ id }) => isPoint(m.index.rallies.get(id))), `lost ${p}: non-points excluded (${lost.length})`);
  }
  const uns = D.buildQueue(m, "unsure");
  check(uns.length > 10 && uns.length < m.rallies.length, `unsure: a subset (${uns.length} of ${m.rallies.length})`);
}

// ---------------------------------------------------------------- answers
console.log("answers");
{
  const m = load("synthetic");
  const r = m.rallies.find((x) => x.last_hitter && x.winner_team && D.ERROR_REASONS.includes(x.end_reason));
  const lhTeam = D.teamOf(m, r, r.last_hitter);
  const other = lhTeam === "A" ? "B" : "A";
  let a = D.answerFields(m, r, "A");
  check(a.set.winner_team === "A" && a.set.verified === true && a.advance, "1: won by A, verified");
  a = D.answerFields(m, r, "unforced");
  check(a.set.winner_team === other && a.set.end_reason === r.end_reason && a.set.error_type === "unforced" && a.set.last_hitter === r.last_hitter, "E: the opponents of the last hitter win, the error kind is kept");
  a = D.answerFields(m, { ...r, end_reason: "winner" }, "forced");
  check(a.set.end_reason === "error" && a.set.error_type === "forced", "F on a 'winner': end reason becomes error");
  a = D.answerFields(m, { ...r, error_type: "forced" }, "winner");
  check(a.set.winner_team === lhTeam && a.set.end_reason === "winner" && a.remove.includes("error_type"), "W: last hitter's pair wins, the error type goes");
  a = D.answerFields(m, r, "not_point");
  check(a.set.not_a_point === true && a.set.winner_team === null && a.set.verified, "X: not a point, no winner");
  a = D.answerFields(m, { ...r, not_a_point: true }, "B");
  check(a.remove.includes("not_a_point"), "1/2 on a not-a-point rally clears not_a_point");
  check(D.answerFields(m, { ...r, last_hitter: null }, "unforced").error, "E without a last hitter asks for H");
  a = D.answerFields(m, r, "hitter", "P4");
  check(a.set.last_hitter === "P4" && !a.set.verified && !a.advance, "H 4: last hitter only, no advance");
  a = D.answerFields(m, r, "skip");
  check(!Object.keys(a.set).length && a.advance, "U: nothing written");
  check(D.inconsistency(m, { ...r, winner_team: lhTeam }) && !D.inconsistency(m, { ...r, winner_team: other }), "inconsistency: an error by the winner's pair");
}

// ---------------------------------------------------------------- writing overrides
console.log("override writing");
{
  const m = load("synthetic");
  const st = state();
  const r = m.rallies.find((x) => x.last_hitter && x.winner_team && D.ERROR_REASONS.includes(x.end_reason));
  const other = D.teamOf(m, r, r.last_hitter) === "A" ? "B" : "A";
  const scoreBefore = JSON.stringify(m.rallies.map((x) => x.score_before));
  calls.length = 0;
  // X: not a point -> PATCH with the fields, applied in place, score re-tallied, "results" signalled.
  const ans = D.answerFields(m, r, "not_point");
  const w = writeRallyFields(m, st, r, ans.set, ans.remove);
  const res = await w.saved;
  check(res.saved === "server" && calls.at(-1).method === "PATCH", "an answer PATCHes overrides.json");
  const body = calls.at(-1).body;
  check(body.rallies[r.id].not_a_point === true && body.rallies[r.id].winner_team === null && body.rallies[r.id].verified === true, "the patch carries not_a_point, winner_team null, verified");
  check(r.not_a_point === true && r.winner_team === null && r.prov.verified?.source === "manual" && !isPoint(r), "applied in place: not a point any more");
  check(st.ev.includes("results"), "state signal results");
  check(JSON.stringify(m.rallies.map((x) => x.score_before)) !== scoreBefore, "the score is re-tallied without the point");
  check(D.changedFields(m, r).includes("not_a_point"), "changed vs the pipeline: not a point");
  check(localStorage.getItem(`padel.overrides.${m.id}`) === null, "local layer cleared after the server took it");

  // Z: undo -> keys removed (GET + PUT If-Match), the pipeline values back.
  calls.length = 0;
  await undoRallyFields(m, st, r, w.before);
  check(calls.map((c) => c.method).join() === "GET,PUT", "undo removes override keys with GET + PUT");
  check(!server.rallies?.[r.id], "undo: no override left for the rally");
  check(r.winner_team === m.pipelineResults.get(r.id).winner_team && !("not_a_point" in r) && !("verified" in r) && isPoint(r), "undo: back to the pipeline's result in place");
  check(JSON.stringify(m.rallies.map((x) => x.score_before)) === scoreBefore, "undo: score back to the pipeline's");

  // E then reload: the layer reproduces the answer through buildModel (what a reload sees).
  const e = D.answerFields(m, r, "unforced");
  await writeRallyFields(m, st, r, e.set, e.remove).saved;
  const raw = JSON.parse(readFileSync(path.join(root, "data/synthetic/match.json"), "utf8"));
  raw.tracks = null;
  const again = buildModel(raw, { overrides: [server] }).index.rallies.get(r.id);
  check(again.winner_team === other && again.error_type === "unforced" && again.verified === true && again.last_hitter === r.last_hitter, "reload: the answer survives through overrides.json");
  check(conf.fieldConfidence(again, "winner_team") === 1 && conf.fieldConfidence(again, "end_reason") === 1 && !conf.isTentative(again), "verified fields count as confidence 1");
  // H: a manual last hitter survives a reload too (normalise keeps manual summaries).
  const before = r.last_hitter;
  const hp = m.players.find((p) => p.id !== before).id;
  await writeRallyFields(m, st, r, { last_hitter: hp }).saved;
  check(buildModel(raw, { overrides: [server] }).index.rallies.get(r.id).last_hitter === hp, "H: the last hitter override beats the shots after a reload");

  // progress counts
  const ids = m.rallies.slice(0, 10).map((x) => x.id);
  if (!ids.includes(r.id)) ids[0] = r.id;
  const pg = D.progress(m, ids, new Set([ids[1]]));
  check(pg.total === 10 && pg.verified === 1 && pg.skipped === (ids[1] === r.id ? 0 : 1), `progress counts (${JSON.stringify(pg)})`);
  await flush();
}

// ---------------------------------------------------------------- confidence
console.log("confidence");
{
  const r = { winner_team: "A", confidence: 0.3, prov: { winner_team: { confidence: 0.3 }, score_before: { confidence: 0.4 } } };
  check(conf.isTentative(r) && conf.fieldConfidence(r, "winner_team") === 0.3, "unverified: tentative");
  r.verified = true;
  check(!conf.isTentative(r) && conf.fieldConfidence(r, "winner_team") === 1 && conf.fieldConfidence(r, "last_hitter") === 1, "verified: confidence 1");
  check(conf.fieldConfidence(r, "score_before") === 0.4, "verified does not vouch for the derived score");
}

// ---------------------------------------------------------------- session
console.log("session");
{
  const m = load("synthetic");
  const mem = new Map();
  const st = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) };
  const s = D.loadSession(m.id, st);
  check(s.kind === "unsure" && s.whole === false, "default session");
  const ids = D.buildQueue(m, "all").map((x) => x.id);
  s.kind = "all";
  s.sessions[D.sessionId("all", null)] = { ids, pos: 5, at: ids[5], skipped: [ids[2]] };
  D.saveSession(m.id, s, st);
  const back = D.restoreQueue(m, D.loadSession(m.id, st), "all", null);
  check(back.pos === 5 && back.ids.length === ids.length && back.skipped.has(ids[2]), "position and skips restored");
  const s2 = D.loadSession(m.id, st);
  s2.sessions.all.ids = ["R-gone", ...ids];
  s2.sessions.all.pos = 99;
  const b2 = D.restoreQueue(m, s2, "all", null);
  check(b2.ids[0] === ids[0] && b2.pos === 5, "stale ids dropped, position follows the rally id");
  check(D.sessionId("lost", "P2") === "lost:P2" && D.sessionId("unsure", "P2") === "unsure", "session ids per queue (and player)");
  check(D.nextOpen(m, ids, 0, new Set([ids[0]])) === 1, "nextOpen skips skipped items");
  st.setItem(`padel.review.v1.${m.id}`, "{not json");
  check(D.loadSession(m.id, st).kind === "unsure", "a corrupt session falls back to the default");
}

console.log(`\n${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
