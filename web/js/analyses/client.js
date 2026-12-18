// Main-thread side of the analyses: load the match and get analysis results without blocking
// the page.
//
// With module workers (every current browser) a worker (worker.js, logic and protocol in
// worker-core.js) fetches and prepares the match and posts it here in parts (put together with
// model.js finishModel: the same model as loadMatch), then computes every jobs.js key. A view
// declares the keys it reads (`needs`); `analyses.ready(keys)` asks the worker for them and
// stores each as the memoised result of run(match, id) / report(match), so views keep calling
// those synchronously. Only what a view asks for crosses to the main thread, one key per task.
//
// Without module workers (or when the worker fails) the match loads here and the keys are
// computed here (one key per task in ready(), plus prewarm.js in idle time): the same results
// from the same functions.
//
//   const { match, analyses } = await openMatch(id);
//   analyses.bind(state, { canRun });          // renames to the worker; prewarm (fallback)
//   await analyses.ready(["comparison", "insights"]);
//   rallyChanged(match, r);                    // after an in-place correction (ui/results.js)
//
// Light on purpose: app.js imports it statically; the analysis modules load lazily.
import { loadMatch, finishModel, readLocalOverrides, matchUrls } from "../model.js";
import { snapshotResult, REVIEW_FIELDS } from "../corrections.js";
import { DATA_BASE } from "../config.js";

const clients = new WeakMap();   // match -> Client
const tick = () => new Promise((res) => setTimeout(res, 0));

/**
 * Load a match: resolves to { match, analyses }. opts.worker: false loads and computes on the
 * main thread (the app's `?worker=0`, a QA aid).
 */
export async function openMatch(matchId, { worker = true } = {}) {
  if (worker && typeof Worker === "function") {
    try { return await openInWorker(matchId); }
    catch (e) { console.warn(`analysis worker: ${e?.message ?? e}; loading and computing on the main thread`); }
  }
  const match = await loadMatch(matchId);
  return register(match, new Client(match, null));
}

/**
 * A rally of `match` was changed in place (ui/results.js, after rescore): drop the memoised
 * results and have them recomputed (in the worker when there is one). Without a client (node
 * tests) the analysis caches are just invalidated.
 */
export async function rallyChanged(match, r) {
  const c = clients.get(match);
  if (c) return c.rallyChanged(r);
  (await import("./index.js")).invalidate(match);
}

function register(match, client) {
  clients.set(match, client);
  return { match, analyses: client };
}

function openInWorker(matchId) {
  const w = new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
  const conn = connect(matchId, { post: (msg, transfer) => w.postMessage(msg, transfer ?? []), terminate: () => w.terminate() });
  w.addEventListener("message", (e) => conn.onMessage(e.data));
  w.addEventListener("error", (e) => { e.preventDefault?.(); conn.onError(e.message || "the worker failed to start"); });
  w.addEventListener("messageerror", () => conn.onError("a message could not be read"));
  return conn.opened;
}

/**
 * The main-thread end of the worker protocol over any port (a Worker, or worker-core.js called
 * directly in tests): port = { post(msg, transfer?), terminate() }. Feed it the worker's messages
 * with onMessage(msg) and failures with onError(why). `opened` resolves to { match, analyses }.
 * The match files are fetched here at once and their bytes transferred to the worker (which is
 * still loading its modules); it parses them.
 */
export function connect(matchId, port) {
  const warnings = [];
  const localLayer = readLocalOverrides(matchId, warnings);
  const parts = {};
  let client = null, resolve, reject;
  const opened = new Promise((res, rej) => { resolve = res; reject = rej; });
  const onError = (why) => {
    if (client) { client.workerFailed(why); return; }
    port.terminate();
    reject(new Error(why));
  };
  const onMessage = (msg) => {
    if (client) { client.onMessage(msg); return; }
    if (msg?.type === "error") { onError(msg.error); return; }
    if (msg?.type !== "model-part") return;
    if (msg.name !== "rest") { parts[msg.name] = msg.data; return; }
    // The parts were posted before the worker linked its records: link ours the same way.
    const match = finishModel({ ...msg.data, ...parts });
    match.warnings.push(...warnings);
    client = new Client(match, port);
    resolve(register(match, client));
  };
  const base = new URL(DATA_BASE, globalThis.location?.href ?? "http://localhost/").href.replace(/\/$/, "");
  const urls = matchUrls(matchId, base);
  port.post({ type: "load", matchId, base, localLayer, prefetched: Object.values(urls) });
  for (const [name, url] of Object.entries(urls)) {
    fetch(url, name === "overrides" ? { cache: "no-store" } : undefined)
      .then(async (res) => {
        if (!res.ok) { port.post({ type: "bytes", url, status: res.status }); return; }
        const buffer = await res.arrayBuffer();
        port.post({ type: "bytes", url, status: res.status, buffer }, [buffer]);
      })
      .catch((e) => port.post({ type: "bytes", url, error: String(e?.message ?? e) }));
  }
  return { opened, onMessage, onError };
}

const namesOf = (match) => Object.fromEntries((match.players ?? []).map((p) => [p.id, p.name]));
const isDeepStrictEqualNames = (a, b) => Object.keys(a).length === Object.keys(b).length && Object.entries(a).every(([k, v]) => b[k] === v);

class Client {
  constructor(match, worker) {   // worker: a port { post, terminate } or null (main thread)
    this.match = match;
    this.worker = worker;
    this.mode = worker ? "worker" : "main";   // "main" also after the worker failed
    this.gen = 0;                 // generation of the results (+1 per correction that recomputes)
    this.waiters = new Set();     // { keys, resolve }
    this.asked = new Set();       // keys asked from the worker in this generation
    this.failed = new Set();      // keys whose computation threw in the worker (this generation)
    this.timing = {};             // key -> ms in the worker (console: padel.analyses.timing)
    this.jobs = null;             // jobs.js, loaded on the first ready() (it imports every analysis)
    this.loading = null;
    this.index = null;            // index.js once loaded (invalidate, synchronously on a rename)
    this.names = namesOf(match);  // the names the results were computed with
  }

  load() {
    this.loading ??= Promise.all([import("./jobs.js"), import("./index.js")]).then(([j, index]) => {
      this.jobs = j;
      this.index = index;
      this.planned = new Set(j.planKeys(this.match));
      if (this.mode !== "worker") return;
      // A view that calls run() for something it did not declare gets it computed here: correct,
      // but on the main thread. Say so: the view's `needs` is incomplete.
      return import("./index.js").then(({ onCompute }) => onCompute((m, id, opts) => {
        if (this.mode === "worker" && !this.computingHere && (m === this.match || m?.parent === this.match)) console.warn(`analysis ${id}${opts ? " (with options)" : ""} computed on the main thread: add it to the view's needs`);
      }));
    });
    return this.loading;
  }

  /** Renames recompute the results (names are in some); on the main thread, prewarm while canRun() (e.g. video paused). */
  bind(state, { canRun = () => true } = {}) {
    this.canRun = canRun;
    state.on("players", () => this.namesChanged());
    if (this.mode === "main") this.startPrewarm();
  }

  /**
   * A player was renamed in place (ui/players.js, state "players"): memoised results and line-up
   * slices hold names (playlist labels, insight texts, slice player copies), so they are dropped
   * and recomputed, in the worker when there is one. Synchronous when index.js is loaded, so a
   * view's ready() in the same "players" signal waits for the new results. A rename signals
   * twice (before and after the save): only a real change of names recomputes.
   */
  namesChanged() {
    const names = namesOf(this.match);
    if (isDeepStrictEqualNames(names, this.names)) return;
    this.names = names;
    const msg = { type: "players", names };
    if (this.index) this.restart(this.index, msg);
    else import("./index.js").then((index) => this.restart(index, msg));
  }

  startPrewarm() {
    import("./prewarm.js").then(({ prewarm }) => {
      this.cancelPrewarm?.();
      if (this.mode === "main") this.cancelPrewarm = prewarm(this.match, { canRun: this.canRun ?? (() => true) });
    }).catch((e) => console.warn("prewarm:", e));
  }

  /** Are these keys memoised (or failed in the worker: the view then calls it and says why)? */
  isReady(keys = []) {
    return !keys.length || (!!this.jobs && keys.every((k) => this.failed.has(k) || this.jobs.isComputed(this.match, k)));
  }

  /** Resolves when every key is memoised: run / report then answer at once. */
  async ready(keys = []) {
    if (!keys.length) return;
    await this.load();
    while (!this.isReady(keys)) {
      if (this.mode === "worker") {
        // Keys the worker never computes: here, one per task.
        for (const k of keys.filter((k) => !this.planned.has(k) && !this.jobs.isComputed(this.match, k))) { await tick(); this.computeHere(k); }
        if (this.isReady(keys)) return;
        await new Promise((resolve) => { this.waiters.add({ keys, resolve }); this.ask(keys); });
        continue;   // woken: ready, or a correction / worker failure changed things
      }
      if (this.mode === "disposed") return;
      for (const k of keys) {
        if (this.jobs.isComputed(this.match, k)) continue;
        await tick();
        this.computeHere(k);
      }
      return;
    }
  }

  ask(keys) {
    const fresh = keys.filter((k) => this.planned.has(k) && !this.asked.has(k) && !this.jobs.isComputed(this.match, k));
    if (!fresh.length) return;
    for (const k of fresh) this.asked.add(k);
    this.worker.post({ type: "get", gen: this.gen, keys: fresh });
  }

  computeHere(key) {
    this.computingHere = true;
    try { this.jobs.computeKey(this.match, key); } catch { /* the view calls it again and says why */ }
    finally { this.computingHere = false; }
  }

  wake(all = false) {
    for (const w of this.waiters) if (all || this.isReady(w.keys)) { this.waiters.delete(w); w.resolve(); }
  }

  onMessage(msg) {
    if (msg?.type === "error") { this.workerFailed(msg.error); return; }
    if (msg?.type === "computed") { this.timing[msg.key] = msg.ms; return; }
    if (msg?.type !== "result" || msg.gen !== this.gen || !this.jobs) return;
    if ("result" in msg) this.jobs.seedKey(this.match, msg.key, msg.result);
    else this.failed.add(msg.key);
    this.wake();
  }

  async rallyChanged(r) {
    this.restart(await import("./index.js"), { type: "rally", rallyId: r.id, snap: snapshotResult(r, REVIEW_FIELDS) });
  }

  /** The match changed in place: forget its caches, then recompute (msg tells the worker what changed). */
  restart(index, msg) {
    index.invalidate(this.match);
    if (this.mode === "worker") {
      this.gen++;
      this.asked = new Set();
      this.failed = new Set();
      this.worker.post({ ...msg, gen: this.gen });
      this.wake(true);   // waiting ready() calls ask again, in the new generation
    } else if (this.mode === "main") this.startPrewarm();
  }

  /** The worker died after the load: compute here from now on. */
  workerFailed(why) {
    if (this.mode !== "worker") return;
    console.warn(`analysis worker failed (${why}); computing on the main thread`);
    this.mode = "main";
    try { this.worker.terminate(); } catch { /* gone */ }
    this.wake(true);
    this.startPrewarm();
  }

  /** Stop the worker (a match that is not used after all). */
  dispose() {
    this.cancelPrewarm?.();
    this.mode = "disposed";
    try { this.worker?.terminate(); } catch { /* gone */ }
    this.wake(true);
  }
}
