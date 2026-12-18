// The analysis worker's logic, as a plain function so node tests can drive it directly
// (worker.js only wires it to postMessage). Protocol (main thread <-> worker):
//
//   -> { type: "load", matchId, base, localLayer, prefetched: [url] }
//        load the match (model.js fetchMatch, with the main thread's localStorage layer),
//        prepareModel, hand it over, finishModel here, then compute every jobs.js key
//   -> { type: "bytes", url, status, buffer? | error }
//        the page fetches the `prefetched` files itself as soon as it starts (the worker's own
//        modules are still loading then) and transfers each body; parsed here
//   <- { type: "model-part", name, data }   the prepared match, one message per part (the
//        records are plain data before finishModel, so each part is a separate, short task to
//        read on the main thread): "rallies", "shots", "events", "segments", "tracks", then
//        "rest" (every other field) last; the main thread puts them together and runs
//        finishModel, which gives the same model as loadMatch
//   <- { type: "error", error }             the load failed (or, after the model, the analyses
//                                            could not load: the client then computes itself)
//   <- { type: "computed", gen, key, ms, failed? }
//        a key is computed (in planKeys order); `failed` when report() threw. No payload:
//        results stay here until the main thread asks, so it only reads what a view uses.
//   -> { type: "get", gen, keys }           send these keys (computed first if not yet)
//   <- { type: "result", gen, key, result } one message per key
//   <- { type: "result", gen, key, error }  report() threw (the view calls it and says why)
//   -> { type: "rally", gen, rallyId, snap }
//        a rally was corrected on the main thread: snap = corrections.js snapshotResult(r,
//        REVIEW_FIELDS) after the change. Applied in place and the score re-tallied (score.js
//        rescore), as on the main thread; then every key is recomputed as generation `gen`
//        (the client asks again for what it waits for).
//   -> { type: "players", gen, names: {P1: "Ann"} }
//        a player was renamed: the names are set, the caches forgotten (names are in some results
//        and in the line-up slices' player copies) and every key recomputed as generation `gen`.
//
// One key per macrotask, so a "get" or a correction that arrives mid-run is handled at once.
// The analysis modules are imported while the match is fetched, not before (static imports
// would hold the fetch back until all of them have loaded).
import { fetchMatch, fetchJson, prepareModel, finishModel } from "../model.js";
import { restoreResult } from "../corrections.js";
import { rescore } from "../score.js";

export const MODEL_PARTS = ["rallies", "shots", "events", "segments", "tracks"];

/**
 * post(msg): send a message to the main thread. Returns onMessage(msg) (a promise for "load").
 * opts.schedule(fn): run fn in a later macrotask (default setTimeout 0).
 * opts.fetch(matchId, opts): model.js fetchMatch by default.
 */
export function createWorkerHandler(post, { schedule = (fn) => setTimeout(fn, 0), fetch: fetchImpl = fetchMatch } = {}) {
  let match = null, gen = 0, queue = [], running = false;
  let planKeys, computeKey, invalidate;   // jobs.js / index.js, loaded with the match
  let early = null;                        // messages that came while the match was being set up
  const bytes = new Map();                 // prefetched url -> { promise, resolve }

  /** fetchJson for fetchMatch: a prefetched url waits for the page's bytes. */
  async function getJson(url, init) {
    const b = bytes.get(url);
    if (!b) return fetchJson(url, init);
    const msg = await b.promise;
    if (msg.error) throw new Error(`${url}: ${msg.error}`);
    if (msg.status === 404 || msg.status === 204) return null;
    if (!(msg.status >= 200 && msg.status < 300)) throw new Error(`${url}: HTTP ${msg.status}`);
    return JSON.parse(new TextDecoder().decode(msg.buffer));
  }
  let done = new Map();      // key -> { result } | { error }   (current generation)
  let wanted = new Set();    // keys the main thread asked for and has not got
  const now = () => globalThis.performance?.now?.() ?? Date.now();

  function start(g) {
    gen = g;
    done = new Map();
    wanted = new Set();
    queue = planKeys(match);
    kick();
  }
  function kick() { if (!running && queue.length) { running = true; schedule(step); } }

  function send(key) {
    const d = done.get(key);
    try { post({ type: "result", gen, key, ...d }); }
    catch (e) { post({ type: "result", gen, key, error: `result not transferable: ${e?.message ?? e}` }); }
    wanted.delete(key);
  }

  function step() {
    running = false;
    const key = queue.shift();
    if (key === undefined) return;
    if (!done.has(key)) {
      const t0 = now();
      let d;
      try { d = { result: computeKey(match, key) }; }
      catch (e) { d = { error: String(e?.message ?? e) }; }
      done.set(key, d);
      post({ type: "computed", gen, key, ms: Math.round(now() - t0), ...(d.error ? { failed: true } : {}) });
      if (wanted.has(key)) send(key);
    }
    kick();
  }

  async function load(msg) {
    early = [];
    for (const url of msg.prefetched ?? []) {
      let resolve;
      const promise = new Promise((res) => { resolve = res; });
      bytes.set(url, { promise, resolve });
    }
    const modules = Promise.all([import("./jobs.js"), import("./index.js")]);
    let raw, layers, warnings;
    try { ({ raw, layers, warnings } = await fetchImpl(msg.matchId, { base: msg.base, localLayer: msg.localLayer ?? null, fetchJson: getJson })); }
    catch (e) { post({ type: "error", error: String(e?.message ?? e) }); return; }
    const m = prepareModel(raw, { overrides: layers, warnings });
    const rest = { ...m };
    for (const name of MODEL_PARTS) delete rest[name];
    // Posted before finishModel links the records: plain data, cloned at once by postMessage.
    for (const name of MODEL_PARTS) post({ type: "model-part", name, data: m[name] });
    post({ type: "model-part", name: "rest", data: rest });
    let jobs, index;
    try { [jobs, index] = await modules; }
    catch (e) { post({ type: "error", error: `analysis modules: ${e?.message ?? e}` }); return; }   // the client computes on the main thread
    ({ planKeys, computeKey } = jobs);
    ({ invalidate } = index);
    match = finishModel(m);
    start(0);
    for (const q of early.splice(0)) onMessage(q);
  }

  async function onMessage(msg) {
    if (msg?.type === "load") return load(msg);
    if (msg?.type === "bytes") { bytes.get(msg.url)?.resolve(msg); return; }
    if (!match) { early?.push(msg); return; }
    if (msg.type === "get") {
      if (msg.gen !== gen) return;   // asked before a correction it has not seen yet: it asks again
      const front = [];
      for (const key of msg.keys ?? []) {
        if (done.has(key)) send(key);
        else { wanted.add(key); front.push(key); }
      }
      queue = [...front, ...queue.filter((k) => !front.includes(k))];
      kick();
    } else if (msg.type === "rally") {
      // Whatever happens here, the new generation starts: the page already waits for it.
      try {
        const r = match.index.rallies.get(msg.rallyId);
        if (r) { restoreResult(r, msg.snap); rescore(match, match.pipelineScore); }
      } catch (e) { console.error("analysis worker: applying a correction failed", e); }
      finally { invalidate(match); start(msg.gen); }
    } else if (msg.type === "players") {
      // A rename: names are in some results and in the line-up slices' player copies.
      try {
        for (const [id, name] of Object.entries(msg.names ?? {})) {
          const p = match.index.players.get(id);
          if (p) p.name = name;
        }
      } finally { invalidate(match); start(msg.gen); }
    }
  }
  return onMessage;
}
