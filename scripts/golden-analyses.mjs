// Golden regression check, web half (scripts/golden.sh drives it; docs/PIPELINE.md "Golden
// regression check"). Loads one match folder through the same path the analysis worker uses
// (worker-core.js createWorkerHandler: model.js fetchMatch -> prepareModel -> finishModel ->
// every jobs.js planKeys key, the Insights report included) and dumps canonical JSON:
//
//   <out>/model.json        the prepared model, as the worker posts it ("model-part" messages)
//   <out>/keys/<key>.json   each planKeys result, as the worker sends it ("result" messages)
//   <out>/score.json        score.js: buildPlan + tally on the pipeline snapshot, and the re-tally
//                           after flipping the first decided scored rally (corrections.js applyResult
//                           + rescore, as ui/results.js does)
//
//   node scripts/golden-analyses.mjs --dir <match folder> --id <match id> --out <dir> [--no-overrides]
//
// Canonical form: object keys sorted; Map -> {"__map": [[k, v], ...]} (insertion order), Set ->
// {"__set": [...]}, typed arrays -> {"__typed", "n", "sha256"} of their bytes, NaN / Infinity /
// undefined -> {"__num": "NaN"} etc., a cycle -> "__cycle". Numbers are written as JS prints them.
import { readFileSync, existsSync, mkdirSync, writeFileSync, rmSync } from "node:fs";
import { createHash } from "node:crypto";
import path from "node:path";

const args = process.argv.slice(2);
const opt = (name, dflt = null) => { const i = args.indexOf(name); return i >= 0 ? args[i + 1] : dflt; };
const dir = path.resolve(opt("--dir"));
const id = opt("--id") ?? path.basename(dir);
const out = path.resolve(opt("--out"));
const overrides = !args.includes("--no-overrides");

globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };

const BASE = "/golden-data";
/** model.js fetchJson replacement: serves <dir>/<file> for BASE/<id>/<file>; null on a missing file. */
async function fileGet(url) {
  const pre = `${BASE}/${id}/`;
  if (!url.startsWith(pre)) throw new Error(`golden: unexpected url ${url}`);
  const f = path.join(dir, url.slice(pre.length));
  return existsSync(f) ? JSON.parse(readFileSync(f, "utf8")) : null;
}

const { fetchMatch, buildModel } = await import("../web/js/model.js");
const { createWorkerHandler } = await import("../web/js/analyses/worker-core.js");
const { buildPlan, tally, tallyAct, isScored, rescore } = await import("../web/js/score.js");
const { applyResult } = await import("../web/js/corrections.js");

// ------------------------------------------------------------------ canonical JSON
function canon(x, stack = []) {
  if (x === undefined) return { __undefined: true };
  if (x === null || typeof x === "boolean" || typeof x === "string") return x;
  if (typeof x === "number") return Number.isFinite(x) ? x : { __num: String(x) };
  if (typeof x === "bigint") return { __bigint: String(x) };
  if (typeof x === "function") return { __function: x.name || "anonymous" };
  if (typeof x !== "object") return { __unknown: String(x) };
  if (stack.includes(x)) return "__cycle";
  if (ArrayBuffer.isView(x)) {
    const bytes = Buffer.from(x.buffer, x.byteOffset, x.byteLength);
    return { __typed: x.constructor.name, n: x.length, sha256: createHash("sha256").update(bytes).digest("hex") };
  }
  stack.push(x);
  let r;
  if (Array.isArray(x)) r = x.map((v) => canon(v, stack));
  else if (x instanceof Map) r = { __map: [...x.entries()].map(([k, v]) => [canon(k, stack), canon(v, stack)]) };
  else if (x instanceof Set) r = { __set: [...x].map((v) => canon(v, stack)) };
  else if (x instanceof Date) r = { __date: x.toISOString() };
  else {
    r = {};
    for (const k of Object.keys(x).sort()) r[k] = canon(x[k], stack);
  }
  stack.pop();
  return r;
}
const write = (rel, obj) => {
  const f = path.join(out, rel);
  mkdirSync(path.dirname(f), { recursive: true });
  writeFileSync(f, JSON.stringify(canon(obj)) + "\n");
};
const safe = (key) => key.replace(/[^A-Za-z0-9._@+-]/g, "_");

// ------------------------------------------------------------------ the worker path
const fetchImpl = (matchId, o) => fetchMatch(matchId, { ...o, fetchJson: fileGet, overrides });
const msgs = [];
let computedAll;
const allComputed = new Promise((res) => { computedAll = res; });
let nKeys = Infinity, nComputed = 0, failed = null;
const handle = createWorkerHandler((msg) => {
  msgs.push(structuredClone(msg));          // what postMessage would deliver
  if (msg.type === "error") { failed = msg.error; computedAll(); }
  if (msg.type === "computed" && ++nComputed >= nKeys) computedAll();
}, { fetch: fetchImpl });

const t0 = Date.now();
// planKeys is what the worker computes; ask jobs.js for the list on an identical model
const { planKeys } = await import("../web/js/analyses/jobs.js");
const fetched = await fetchImpl(id, { base: BASE, localLayer: null });
const S = buildModel(fetched.raw, { overrides: fetched.layers, warnings: fetched.warnings });
const keys = planKeys(S);
nKeys = keys.length;
await handle({ type: "load", matchId: id, base: BASE, localLayer: null, prefetched: [] });
await allComputed;
if (failed) { console.error(`golden-analyses: worker load failed: ${failed}`); process.exit(1); }
await handle({ type: "get", gen: 0, keys });

rmSync(out, { recursive: true, force: true });
const parts = {};
for (const m of msgs) if (m.type === "model-part") parts[m.name] = m.data;
write("model.json", parts);
const results = new Map();
for (const m of msgs) if (m.type === "result") results.set(m.key, "error" in m ? { __worker_error: m.error } : m.result);
const order = msgs.filter((m) => m.type === "computed").map((m) => ({ key: m.key, failed: !!m.failed }));
write("keys/_plan.json", { keys, computed_order: order });
for (const k of keys) write(`keys/${safe(k)}.json`, results.has(k) ? results.get(k) : { __missing: true });

// ------------------------------------------------------------------ score.js
const snap = S.pipelineScore;
const plan = buildPlan(snap.rallies, { format: S.format, setFinals: snap.setFinals });
const pipeAct = new Map(snap.rallies.map((r) => [r.id, r.act]));
const scored = (S.rallies ?? []).filter(isScored);
const t = tally(plan, scored.map((r) => ({ id: r.id, act: tallyAct(r, pipeAct.get(r.id)) })));
const flipR = scored.find((r) => r.winner_team === "A" || r.winner_team === "B");
let flip = null;
if (flipR) {
  const to = flipR.winner_team === "A" ? "B" : "A";
  applyResult(flipR, { winner_team: to, error_type: "forced" });
  const res = rescore(S, S.pipelineScore);
  flip = { rally: flipR.id, to, tally: res,
           rallies: S.rallies.map((r) => ({ id: r.id, score_before: r.score_before ?? null, prov_score_before: r.prov?.score_before ?? null })) };
}
write("score.json", { plan, tally: t, flip, warnings: S.warnings });
console.log(`golden-analyses: ${id}${overrides ? "" : " (no overrides)"}: ${keys.length} keys, ${Date.now() - t0} ms -> ${out}`);
