// Player playlist regression tests (review 2026-12-17: H3 empty playlist, M7 skip loop).
// Plain node, no DOM: the Player gets a stub <video>, a stub store and a fake clock.
//   node tests/viewer/run.mjs
import { readFileSync } from "node:fs";
import path from "node:path";
import { buildModel } from "../../web/js/model.js";
import { check, done, readMatch, root } from "../lib/harness.mjs";

globalThis.requestAnimationFrame = () => 0;
globalThis.cancelAnimationFrame = () => {};
const { Player } = await import("../../web/js/viewer/player.js");

const raw = readMatch("synthetic");


function store(init) {
  const s = { ...init }, subs = {};
  return { get: (k) => s[k], set(k, v) { s[k] = v; (subs[k] ?? []).forEach((f) => f(v)); },
           on(k, f) { (subs[k] ??= []).push(f); }, emit() {} };
}
const FILTERS = { winner: "all", server: "all", endReason: "all", minShots: 0 };
function makePlayer(match, extra = {}) {
  const state = store({ condensed: true, filters: { ...FILTERS }, padBefore: 1, padAfter: 1, rate: 1, ...extra });
  const p = new Player({ addEventListener() {} }, match, state);
  const clock = { t: p.clock.t, paused: true, seeking: false, duration: match.video.source.duration, seeks: [],
    seek(t) { this.t = t; this.seeks.push(t); }, play() { this.paused = false; }, pause() { this.paused = true; } };
  p.clock = clock;
  return { p, state, clock };
}

const match = buildModel(raw);

// H3: filters that exclude every rally -> no empty clip list, playback runs, banner reason.
{
  const { p, state, clock } = makePlayer(match);
  state.set("filters", { ...FILTERS, minShots: 9999 });
  check(p.clips === null, "no matching rally: clips is null, not []");
  check(p.empty === "No rallies match the filters", "empty reason set");
  clock.t = 100; p.play(); p._loop();
  check(!clock.paused, "play keeps playing with no matching rally");
}
// H3: a match with zero rallies in condensed mode.
{
  const empty = buildModel({ ...raw, rallies: [], shots: [], events: [], segments: [] });
  const { p, clock } = makePlayer(empty);
  check(p.clips === null && p.empty === "No rallies detected yet", "zero rallies: plays everything");
  p.play(); p._loop();
  check(!clock.paused, "zero rallies: not paused");
}
// H3: custom playlist of stale ids is refused and leaves the current playlist alone.
{
  const { p } = makePlayer(match);
  const before = p.clips;
  let notice = null; p.on("notice", (t) => (notice = t));
  check(p.playlist(["R999"], { label: "Old" }) === false, "stale playlist refused");
  check(p.clips === before && p.custom === null && notice, "stale playlist: state unchanged, notice emitted");
}
// H3: end of playlist pauses, marks ended, and play restarts at the first clip.
{
  const { p, clock } = makePlayer(match);
  const last = p.clips[p.clips.length - 1];
  clock.t = last.t1 + 1; clock.paused = false; p._loop();
  check(clock.paused && p.ended, "end of playlist: paused and ended");
  p.play();
  check(!p.ended && clock.t === p.clips[0].t0, "play after end restarts at clip 0");
}
// M7: the browser reports a time just before the clip start after a skip seek.
{
  const { p, clock } = makePlayer(match);
  const c = p.clips[1];
  clock.t = c.t0 - 2; clock.paused = false; p._loop();      // in a gap: skip to c
  check(clock.seeks.at(-1) === c.t0, "gap skips to the next clip");
  const n = clock.seeks.length;
  for (let i = 0; i < 5; i++) { clock.t = c.t0 - 0.04; p._loop(); }   // snapped a frame early
  check(clock.seeks.length === n, "no re-seek loop when the seek lands a frame early");
  clock.t = c.t0 + 0.1; p._loop();
  check(p._skipTarget === null, "target cleared once inside the clip");
}

// ---------------------------------------------------------------------------
// Confidence, result corrections, the "Result" filter, ball-track detection.
const mem = new Map();
globalThis.localStorage = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, String(v)), removeItem: (k) => mem.delete(k) };
const conf = await import("../../web/js/confidence.js");
const corr = await import("../../web/js/corrections.js");
const { rallyPasses, filtersActive } = await import("../../web/js/ui/rallyfilter.js");
const { hasBallTrack } = await import("../../web/js/viewer/balltrack.js");
const { scoreLine } = await import("../../web/js/ui/rallytext.js");
const { shortPair } = await import("../../web/js/ui/names.js");
const { readLocalOverrides } = await import("../../web/js/model.js");
{
  const r = { id: "R1", winner_team: "A", end_reason: "net", confidence: 0.9,
              prov: { winner_team: { source: "fused", confidence: 0.3, rule: "rule", candidates: { rule: "A", astra: "B", game_fit: null } } } };
  check(conf.winnerConfidence(r) === 0.3, "field confidence beats the record confidence");
  check(conf.isTentative(r) && !conf.isTentative({ ...r, prov: {} }), "tentative below the threshold only");
  check(conf.isTentative({ winner_team: null, end_reason: "net" }) && !conf.isTentative({ winner_team: null, end_reason: "let" }), "no winner is tentative unless a let");
  const c = conf.winnerCandidates(r);
  check(c.length === 2 && c[0].chosen && conf.candidatesDisagree(r), "candidates: null skipped, chosen marked, disagreement");
  check(!conf.scoreSure({ prov: { score_before: { confidence: 0.5 } } }) && conf.scoreSure({ prov: { score_before: { confidence: 0.9 } } }), "score confidence threshold");
  check(conf.confText(0.354) === "35%" && conf.confText(null) === "?", "confText");

  // resultFields keeps winner / end reason consistent.
  const f = (rr, ch) => JSON.stringify(corr.resultFields(rr, ch));
  check(f(r, { winner: "B" }) === '{"winner_team":"B"}', "winner only");
  check(f(r, { winner: "let" }) === '{"winner_team":null,"end_reason":"let"}', "let clears the winner");
  check(f({ ...r, end_reason: "let", winner_team: null }, { winner: "A" }) === '{"winner_team":"A","end_reason":"unknown"}', "a winner replaces a let end reason");
  check(f(r, { endReason: "let" }) === '{"winner_team":null,"end_reason":"let"}', "end reason let clears the winner");
  check(f(r, { endReason: "out_back" }) === '{"end_reason":"out_back"}', "end reason only");

  // apply -> manual, no longer tentative; restore / revert give the change to save.
  const m = { pipelineResults: new Map([["R1", { winner_team: "A", end_reason: "net", prov: { winner_team: r.prov.winner_team, end_reason: null } }]]) };
  const rr = structuredClone(r);
  const snap = corr.snapshotResult(rr);
  const ch = corr.applyResult(rr, corr.resultFields(rr, { winner: "B" }));
  check(rr.winner_team === "B" && rr.prov.winner_team.source === "manual" && !conf.isTentative(rr) && conf.isCorrected(rr), "applied in place, manual");
  check(ch.rallyId === "R1" && ch.set.winner_team === "B" && !ch.remove.length, "apply returns a set change");
  const back = corr.restoreResult(rr, snap);
  check(rr.winner_team === "A" && rr.prov.winner_team.source === "fused" && back.remove.join() === "winner_team,end_reason", "restore removes override keys (never writes null)");
  corr.applyResult(rr, { end_reason: "winner" });
  const rv = corr.revertResult(m, rr);
  check(rr.end_reason === "net" && !rr.prov.end_reason && rv.remove.join() === "end_reason", "revert to the pipeline value");

  // applyChange on an override layer.
  const layer = corr.applyChange({ rallies: { R1: { winner_team: "A", end_reason: "net" }, R2: { winner_team: "B" } } },
                                 { rallyId: "R1", set: {}, remove: ["winner_team", "end_reason"] });
  check(!("R1" in layer.rallies) && layer.rallies.R2.winner_team === "B", "removal drops an emptied record and keeps others");
  check(corr.applyChange({}, { rallyId: "R9", set: { winner_team: null }, remove: [] }).rallies.R9.winner_team === null, "a set null (unknown winner) is kept");

  // persist: PATCH when only setting, GET + PUT If-Match when removing; local layer cleared on success.
  const calls = [];
  let server = { schema: "padel-overrides/1", rallies: { R1: { winner_team: "B" }, R5: { end_reason: "net" } } };
  const fake = async (url, o = {}) => {
    calls.push(`${o.method ?? "GET"} ${o.headers?.["If-Match"] ?? ""}`.trim());
    if ((o.method ?? "GET") === "GET") return { ok: true, status: 200, headers: { get: () => '"e1"' }, json: async () => structuredClone(server) };
    if (o.method === "PUT") { server = JSON.parse(o.body); return { ok: true, status: 200 }; }
    return { ok: true, status: 200 };
  };
  let res = await corr.persist("mx", { rallyId: "R1", set: { winner_team: "B" }, remove: [] }, { fetchImpl: fake });
  check(res.saved === "server" && calls.join() === "PATCH" && readLocalOverrides("mx") === null, "set: one PATCH, local layer cleared");
  calls.length = 0;
  res = await corr.persist("mx", { rallyId: "R1", set: {}, remove: ["winner_team"] }, { fetchImpl: fake });
  check(res.saved === "server" && calls.join() === 'GET,PUT "e1"', `remove: GET then PUT If-Match (${calls})`);
  check(!server.rallies.R1 && server.rallies.R5.end_reason === "net", "remove: key gone on the server, other edits kept");
  res = await corr.persist("mx", { rallyId: "R2", set: { winner_team: "A" }, remove: [] }, { fetchImpl: async () => { throw new Error("down"); } });
  check(res.saved === "local" && readLocalOverrides("mx")?.rallies?.R2?.winner_team === "A", "server down: kept in the local layer");
  // A removal the server never saw stays pending in the local layer and is replayed later.
  server = { schema: "padel-overrides/1", rallies: { R5: { end_reason: "net" } } };
  res = await corr.persist("mx", { rallyId: "R5", set: {}, remove: ["end_reason"] }, { fetchImpl: async () => { throw new Error("down"); } });
  check(res.saved === "local" && readLocalOverrides("mx")?._pending_remove?.R5?.join() === "end_reason", "failed removal kept as pending");
  calls.length = 0;
  res = await corr.persist("mx", { rallyId: "R7", set: { winner_team: "B" }, remove: [] }, { fetchImpl: fake });
  check(res.saved === "server" && calls.join() === 'GET,PUT "e1"' && !server.rallies.R5 && server.rallies.R2.winner_team === "A" && server.rallies.R7.winner_team === "B",
        `pending removal replayed with the next save, earlier local edit too (${calls}, ${JSON.stringify(server)})`);
  check(readLocalOverrides("mx") === null && !("_pending_remove" in server), "local layer cleared, no annotation on the server");
  // Only a fetch that fails is "server not reachable"; any other error is reported as itself.
  {
    const badJson = async (url, o = {}) => ((o.method ?? "GET") === "GET"
      ? { ok: true, status: 200, headers: { get: () => '"e1"' }, json: async () => { throw new SyntaxError("Unexpected token <"); } }
      : { ok: true, status: 200 });
    const err = console.error; console.error = () => {};
    const r1 = await corr.persist("mz", { rallyId: "R1", set: {}, remove: ["winner_team"] }, { fetchImpl: badJson });
    console.error = err;
    check(r1.saved === "local" && /Unexpected token/.test(r1.why) && !/not reachable/.test(r1.why), `a bad answer is not called a network problem (${r1.why})`);
    const r2 = await corr.persist("mz", { rallyId: "R2", set: { winner_team: "A" } }, { fetchImpl: async () => { throw new TypeError("Failed to fetch"); } });
    check(r2.saved === "local" && r2.why === "server not reachable", "a failed fetch is server not reachable");
  }
  // W-1: a rename saves through persist. A revert the server never got stays pending (even
  // with nothing else in the local layer), and a later rename replays it instead of writing a
  // "_pending_remove" key into overrides.json and dropping the removal.
  {
    const { rename } = await import("../../web/js/ui/players.js");
    let srv = { schema: "padel-overrides/1", rallies: { R3: { winner_team: "A" } } };
    const sent = [];
    const ok = async (url, o = {}) => {
      sent.push(o.method ?? "GET");
      if ((o.method ?? "GET") === "GET") return { ok: true, status: 200, headers: { get: () => '"e1"' }, json: async () => structuredClone(srv) };
      const body = JSON.parse(o.body);
      srv = o.method === "PUT" ? body : { ...srv, ...body };
      return { ok: true, status: 200 };
    };
    const down = async () => { throw new TypeError("Failed to fetch"); };
    const res0 = await corr.persist("mr", { rallyId: "R3", set: {}, remove: ["winner_team"] }, { fetchImpl: down });
    check(res0.saved === "local" && readLocalOverrides("mr")?._pending_remove?.R3?.join() === "winner_team", "a lone failed revert stays pending in the local layer");
    const emitted = [], toasts = [];
    const state = { emit: (e) => emitted.push(e) };
    const pl = { id: "P2", name: "Old" };
    const res = await rename({ id: "mr" }, state, pl, "Bea", { save: (id, ch) => corr.persist(id, ch, { fetchImpl: ok }), notify: (t) => toasts.push(t) });
    check(res.saved === "server" && pl.name === "Bea" && srv.players?.P2?.name === "Bea", "rename saved to the server");
    check(!srv.rallies?.R3 && !("_pending_remove" in srv) && sent.join() === "GET,PUT", `rename replays the pending revert, no annotation written (${sent}, ${JSON.stringify(srv)})`);
    check(readLocalOverrides("mr") === null && emitted.join() === "players,players" && toasts.join() === "Renamed to Bea", "local layer cleared, labels redrawn, toast");
    // A rename waits for a result save of the same match that is still in flight.
    const seq = [];
    const slow2 = async (url, o = {}) => { const b = JSON.parse(o.body ?? "{}"); seq.push(b.players ? "rename" : "result"); await new Promise((r) => setTimeout(r, 20)); return { ok: true, status: 200 }; };
    const p1 = corr.persist("ms", { rallyId: "R1", set: { winner_team: "A" } }, { fetchImpl: slow2 });
    const p2 = rename({ id: "ms" }, state, { id: "P1", name: "x" }, "Al", { save: (id, ch) => corr.persist(id, ch, { fetchImpl: slow2 }), notify: () => {} });
    await Promise.all([p1, p2]);
    check(seq.join() === "result,rename", `rename queued behind the result save (${seq})`);
    const warn = [];
    await rename({ id: "mt" }, state, { id: "P1", name: "x" }, "Al", { save: (id, ch) => corr.persist(id, ch, { fetchImpl: down }), notify: (t, o) => warn.push([t, o?.kind]) });
    check(warn[0][0] === "Renamed to Al in this browser only (server not reachable)" && warn[0][1] === "warn" && readLocalOverrides("mt")?.players?.P1?.name === "Al", "rename with the server down: kept locally, warned");
  }
  // No overrides.json yet (the server answers 204): a removal PUTs a new file with If-Match "none".
  {
    const seen = [];
    const fresh = async (url, o = {}) => {
      seen.push(`${o.method ?? "GET"} ${o.headers?.["If-Match"] ?? ""}`.trim());
      return (o.method ?? "GET") === "GET" ? { ok: true, status: 204, headers: { get: () => null }, json: async () => { throw new SyntaxError("no body"); } } : { ok: true, status: 200 };
    };
    const r = await corr.persist("mn", { rallyId: "R1", set: {}, remove: ["winner_team"] }, { fetchImpl: fresh });
    check(r.saved === "server" && seen.join() === 'GET,PUT "none"', `204 means no file yet (${seen}, ${r.why ?? ""})`);
  }
  // Saves of one match are serialised: two quick saves never clear each other's edits.
  const order = [];
  const slow = async (url, o = {}) => { order.push(JSON.parse(o.body ?? "{}").rallies ? Object.keys(JSON.parse(o.body).rallies).join("+") : "?"); await new Promise((r) => setTimeout(r, 20)); return { ok: true, status: 200 }; };
  await Promise.all([corr.persist("my", { rallyId: "R1", set: { winner_team: "A" }, remove: [] }, { fetchImpl: slow }),
                     corr.persist("my", { rallyId: "R2", set: { winner_team: "B" }, remove: [] }, { fetchImpl: slow })]);
  check(order.join() === "R1,R2", `persist calls run one after the other (${order})`);
  // A set cancels a pending removal of the same key.
  const lay = corr.applyChange(corr.applyChange({}, { rallyId: "R1", remove: ["winner_team"] }, { track: true }), { rallyId: "R1", set: { winner_team: "A" } }, { track: true });
  check(!lay._pending_remove && lay.rallies.R1.winner_team === "A", "set cancels the pending removal");

  // Filter bar "Result".
  const fixed = structuredClone(r);
  corr.applyResult(fixed, { winner_team: "A" });
  check(rallyPasses(r, { confidence: "unsure" }) && !rallyPasses(fixed, { confidence: "unsure" }), "unsure filter");
  check(!rallyPasses(r, { confidence: "checked" }) && rallyPasses(fixed, { confidence: "checked" }), "checked filter");
  check(filtersActive({ ...FILTERS, confidence: "unsure" }) && !filtersActive({ ...FILTERS, confidence: "all" }), "confidence makes filters active");

  // Ball track per rally: synthetic has ball samples for some rallies only if any; a rally outside every span has none.
  const far = { id: "Rx", start_t: 1e6, end_t: 1e6 + 5 };
  check(hasBallTrack(match, far) === false, "no ball track outside the spans");
  const g = match.tracks.ball;
  if (g?.spans?.length) {
    const sp = g.spans[0];
    check(hasBallTrack(match, { id: "Ry", start_t: sp.t0, end_t: sp.t1 }) === true, "ball track inside a span");
  }

  check(scoreLine({ sets: [[6, 4]], games: [2, 1], points: ["30", "15"] }) === "6–4 · 2–1 · 30–15", "scoreLine");
  // One rally text for card, tooltip, toasts and review (W-5): same edge-case output everywhere.
  {
    const rt = await import("../../web/js/ui/rallytext.js");
    const tm = { teams: { A: { name: "Reds" }, B: { name: "Blues" } }, players: [{ id: "P1", name: "Ann", team: "A" }, { id: "P3", name: "Cy", team: "B" }], rallies: [] };
    check(rt.endedText(tm, { end_reason: "error", last_hitter: "P1" }) === "Error, Ann", "endedText: reason and hitter");
    check(rt.endedText(tm, { end_reason: "error", last_hitter: "P9" }) === "Error", "endedText: unknown hitter id left out");
    check(rt.endedText(tm, { last_hitter: "P1" }) === "?, Ann" && rt.endedText(tm, {}) === "?", "endedText: missing end reason is ?");
    check(rt.endedText(tm, { end_reason: "let", last_hitter: "P1" }) === "Let (point replayed)", "endedText: no hitter on a let");
    check(rt.resultSummary(tm, { winner_team: "A", end_reason: "error", error_type: "unforced", last_hitter: "P3" }) === "Reds won (unforced error, Cy)", "resultSummary: error with hitter");
    check(rt.resultSummary(tm, { winner_team: "B", end_reason: "net", last_hitter: "P9" }) === "Blues won (net)", "resultSummary: unknown hitter left out");
    check(rt.resultSummary(tm, { winner_team: null, end_reason: "let" }) === "let, point replayed", "resultSummary: let");
    check(rt.resultSummary(tm, { winner_team: null, end_reason: "net" }) === "result unknown (net)" && rt.resultSummary(tm, { winner_team: null }) === "result unknown", "resultSummary: unknown winner");
    check(rt.resultSummary(tm, { not_a_point: true, winner_team: "A" }) === "not a point", "resultSummary: not a point");
    check(rt.endReasonLabel(undefined) === "?" && rt.endReasonLabel("out_back") === "Out back", "endReasonLabel");
  }
  const sm = { players: [{ id: "P1", name: "Ann Lee" }, { id: "P2", name: "Bob Ray" }, { id: "P3", name: "Cy" }, { id: "P4", name: "Di" }] };
  sm.index = { players: new Map(sm.players.map((p) => [p.id, p])) };
  check(shortPair(sm, ["P1", "P2"]) === "Ann & Bob", "shortPair uses first names when unique");
  sm.players[1].name = "Ann Ray";
  check(shortPair(sm, ["P1", "P2"]) === "Ann Lee & Ann Ray", "shortPair falls back to full names on a clash");
}

// index.html preloads exactly the Viewer's static import graph (no waterfall, no stale entries).
{
  const { readFileSync: rf } = await import("node:fs");
  const web = path.join(root, "web");
  const seen = new Set();
  const walk = (f) => {
    if (seen.has(f)) return;
    seen.add(f);
    for (const m of rf(f, "utf8").matchAll(/^\s*import\s[^;]*?from\s+"([^"]+)"/gms)) walk(path.resolve(path.dirname(f), m[1]));
  };
  walk(path.join(web, "js/app.js"));
  const graph = [...seen].map((f) => "/" + path.relative(web, f)).filter((f) => f !== "/js/app.js").sort();
  const html = rf(path.join(web, "index.html"), "utf8");
  const pre = [...html.matchAll(/rel="modulepreload" href="([^"]+)"/g)].map((m) => m[1]).sort();
  const missing = graph.filter((f) => !pre.includes(f)), extra = pre.filter((f) => !graph.includes(f));
  check(!missing.length && !extra.length, `modulepreload list matches the import graph (missing ${missing}, extra ${extra})`);
}

// stackLabels (visual QA 2026-12-17: the far pair's name labels hid each other).
{
  const { stackLabels } = await import("../../web/js/ui/dom.js");
  const ys = stackLabels([{ x: 100, y: 50, w: 60, h: 18 }, { x: 120, y: 52, w: 60, h: 18 }, { x: 300, y: 50, w: 60, h: 18 }], 2);
  check(ys[1] === 52 && ys[0] === 52 - 18 - 2 && ys[2] === 50, `stackLabels lifts the covered label only (${ys})`);
  const three = stackLabels([0, 1, 2].map((i) => ({ x: 100 + i, y: 50, w: 60, h: 18 })), 2);
  check(new Set(three).size === 3 && Math.min(...three) === 50 - 40, `stackLabels stacks three overlapping labels (${three})`);
}

// Speed steps and slow motion (S): 0.25× and back to the rate it replaced.
{
  const { stepSpeed, toggleSlowMo, SLOW_MO } = await import("../../web/js/ui/speed.js");
  const d = { rate: 1.5 }, st = { get: (k) => d[k], set: (k, v) => { d[k] = v; } };
  toggleSlowMo(st); const slow = d.rate; toggleSlowMo(st);
  check(slow === SLOW_MO && SLOW_MO === 0.25 && d.rate === 1.5, `slow motion toggles 1.5 -> ${slow} -> ${d.rate}`);
  d.rate = 0.5; stepSpeed(st, -1); const low = d.rate; stepSpeed(st, -1);
  check(low === 0.25 && d.rate === 0.25, "↓ reaches 0.25× and stops there");
  d.rate = 3; stepSpeed(st, 1);
  check(d.rate === 1.25, `an unlisted rate steps from 1× (${d.rate})`);
}

done({ blankLine: false });
