// The analysis worker gives exactly what the main thread would compute (docs/ANALYSES.md "Where
// the analyses run"). Plain node: node tests/analyses/worker.mjs
//
// worker-core.js is driven directly, wired to the main-thread client (client.js connect) with
// every message structured-cloned (buffers transferred), as postMessage does. Fetches are served
// from data/ (the page's prefetched bytes path). Checked
// on the synthetic match and the real one when present:
//   * the model put together from the worker's parts equals loadMatch's (deep, cycles included)
//   * every jobs.js key: the result the client stores equals run() / report() on the main thread
//   * after a correction (in place + rescore, as ui/results.js does), the recomputed results
//     equal the main thread's after the same correction
//   * a verified-only verdict (on rallies no one corrected: verified feeds confidence.js) is
//     recomputed too, and equals the main thread's
import { readFileSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { isDeepStrictEqual } from "node:util";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
globalThis.fetch = async (url) => {
  const rel = decodeURIComponent(new URL(url, "http://localhost/").pathname).replace(/^\/data\//, "");
  const file = path.join(root, "data", rel);
  if (!existsSync(file)) return { status: 404, ok: false, json: async () => null };
  const buf = readFileSync(file);
  return { status: 200, ok: true, json: async () => JSON.parse(buf.toString("utf8")), arrayBuffer: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) };
};

const { loadMatch } = await import("../../web/js/model.js");
const { connect, rallyChanged } = await import("../../web/js/analyses/client.js");
const { createWorkerHandler } = await import("../../web/js/analyses/worker-core.js");
const { planKeys, computeKey } = await import("../../web/js/analyses/jobs.js");
const { run, invalidate } = await import("../../web/js/analyses/index.js");
const { report } = await import("../../web/js/insights/engine.js");
const { applyResult } = await import("../../web/js/corrections.js");
const { rescore } = await import("../../web/js/score.js");

let failures = 0, passes = 0;
function check(cond, msg) { if (cond) passes++; else { failures++; console.error(`  FAIL ${msg}`); } }

/** Open a match through the worker logic; returns { match, analyses, sent } (sent: messages to the worker). */
async function openViaWorker(id) {
  const sent = [];
  let conn = null;
  const handle = createWorkerHandler((msg) => { const c = structuredClone(msg); setTimeout(() => conn.onMessage(c), 0); });
  conn = connect(id, { post: (msg, transfer) => { sent.push(msg.type); handle(structuredClone(msg, { transfer })); }, terminate: () => {} });
  return { ...(await conn.opened), sent };
}

/** What the client stores for a key on the main thread (after ready). */
const stored = (m, key) => (key === "insights" ? report(m) : computeKey(m, key));

function compareAll(label, W, S, keys) {
  let same = 0;
  for (const key of keys) {
    const a = stored(W, key), b = computeKey(S, key);
    if (isDeepStrictEqual(a, b)) same++;
    else check(false, `${label}: ${key} differs between the worker and the main thread`);
  }
  check(same === keys.length, `${label}: all ${keys.length} keys identical (${same})`);
}

async function suite(id, { local = null } = {}) {
  store.clear();
  if (local) store.set(`padel.overrides.${id}`, JSON.stringify(local));
  const label = local ? `${id} (local layer)` : id;

  const { match: W, analyses, sent } = await openViaWorker(id);
  const S = await loadMatch(id);
  check(analyses.mode === "worker", `${label}: client in worker mode`);
  check(isDeepStrictEqual(W, S), `${label}: the model from the worker's parts equals loadMatch's`);
  check(W.rallies[0]?.shots?.[0] === W.index.shots.get(W.rallies[0]?.shots?.[0]?.id), `${label}: records are linked (rally.shots are the indexed shots)`);

  const keys = planKeys(S);
  check(keys.includes("insights") && keys.includes("comparison"), `${label}: plan has the report and the comparison (${keys.length} keys)`);
  await analyses.ready(keys);
  check(analyses.isReady(keys), `${label}: ready(all keys)`);
  check(sent.filter((t) => t === "get").length >= 1, `${label}: results were asked for`);
  let computedHere = 0;
  const { onCompute } = await import("../../web/js/analyses/index.js");
  onCompute((m) => { if (m === W || m?.parent === W) computedHere++; });
  compareAll(label, W, S, keys);
  check(computedHere === 0, `${label}: nothing computed on the main thread after ready (${computedHere})`);

  // A correction: the same in-place change on both, then the client recomputes in the worker.
  const r = W.rallies.find((x) => x.winner_team === "A" || x.winner_team === "B");
  if (r) {
    const flip = r.winner_team === "A" ? "B" : "A";
    const change = applyResult(r, { winner_team: flip, error_type: "forced" });
    rescore(W, W.pipelineScore);
    await rallyChanged(W, r, change);
    check(!analyses.isReady(["insights"]), `${label}: results dropped after a correction`);
    const rs = S.index.rallies.get(r.id);
    applyResult(rs, { winner_team: flip, error_type: "forced" });
    rescore(S, S.pipelineScore);
    invalidate(S);
    await analyses.ready(keys);
    check(isDeepStrictEqual(W.rallies, S.rallies), `${label}: rallies equal after the correction (score re-tallied the same)`);
    compareAll(`${label} after a correction`, W, S, keys);
    check(computedHere === 0, `${label}: nothing computed on the main thread after the correction (${computedHere})`);

    // Verified only, on rallies with no manual result (verified raises their confidence).
    const plain = W.rallies.filter((x) => x !== r && !x.prov?.winner_team?.source?.includes?.("manual")).slice(0, 5);
    for (const x of plain) {
      const v = applyResult(x, { verified: true });
      await rallyChanged(W, x, v);
      applyResult(S.index.rallies.get(x.id), { verified: true });
    }
    invalidate(S);
    await analyses.ready(keys);
    compareAll(`${label} after verified verdicts`, W, S, keys);
    check(computedHere === 0, `${label}: nothing computed on the main thread after the verdicts (${computedHere})`);
  }
  onCompute(null);
}

await suite("synthetic");
const real = "court7_2026-12-16";
if (existsSync(path.join(root, "data", real, "match.json"))) {
  const m = JSON.parse(readFileSync(path.join(root, "data", real, "match.json"), "utf8"));
  const rid = m.rallies?.[3]?.id;
  await suite(real, { local: rid ? { schema: "padel-overrides/1", match_id: real, rallies: { [rid]: { not_a_point: true } } } : null });
} else console.log(`(no ${real}: real-data checks skipped)`);

console.log(`${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
