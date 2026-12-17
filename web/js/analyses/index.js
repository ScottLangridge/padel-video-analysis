// Registry of analysis plugins. Each plugin is a pure module:
//   export default { id, title, description, needs?: [ids], compute(match, opts?, ctx?) -> result }
// run() passes ctx = { deps, depsOf }: the memoised results of the plugin's `needs` on the match
// (deps) and on any line-up slice (depsOf(slice)). A plugin called directly (tests) gets no ctx
// and computes what it needs itself.
// Add a plugin: create web/js/analyses/<id>.js and list it here (docs/ANALYSES.md).
import hits from "./hits.js";
import outcomes from "./outcomes.js";
import serves from "./serves.js";
import returns from "./returns.js";
import rallies from "./rallies.js";
import momentum from "./momentum.js";
import zones from "./zones.js";
import movement from "./movement.js";
import partners from "./partners.js";
import heatmap from "./heatmap.js";
import contact from "./contact.js";
import placement from "./placement.js";
import comparison from "./comparison.js";
import partnerships from "./partnerships.js";
import formations from "./formations.js";
import netGaining from "./netgain.js";
import chains from "./chains.js";
import pressure from "./pressure.js";
import errorMap from "./errors.js";
import coordination from "./coordination.js";
import highlights from "./highlights.js";
import reaction from "./reaction.js";
import { lineups, sliceMatch } from "./lineups.js";
import { invalidateSamples } from "./util.js";
import { invalidatePairRows } from "./common/formation.js";

export const analyses = [hits, outcomes, serves, returns, rallies, momentum, zones, movement, partners, heatmap, contact, placement, comparison, partnerships,
  formations, netGaining, chains, pressure, errorMap, coordination, highlights, reaction];
export const byId = Object.fromEntries(analyses.map((a) => [a.id, a]));

const cache = new WeakMap();   // match object -> Map(key -> result)

/**
 * Run one analysis, memoised per match object (and opts). Never throws: on failure the
 * result is { error: message } so a view can show "n/a" instead of breaking the page.
 */
export function run(match, id, opts) {
  const a = byId[id];
  if (!a) return { error: `unknown analysis ${id}` };
  if (!match || typeof match !== "object") return { error: "no match" };
  let m = cache.get(match);
  if (!m) cache.set(match, (m = new Map()));
  const key = `${id}|${opts ? JSON.stringify(opts) : ""}`;
  if (!m.has(key)) {
    computeHook?.(match, id, opts);
    try {
      // The memoised results of the plugin's `needs` (failed ones left out), on a match or slice.
      const depsOf = (mm) => Object.fromEntries((a.needs ?? []).map((d) => [d, run(mm, d, opts)]).filter(([, v]) => !v?.error));
      const deps = a.needs?.length ? depsOf(match) : undefined;
      m.set(key, a.compute(match, opts, { deps, depsOf }));
    } catch (e) {
      console.error(`analysis ${id} failed`, e);
      m.set(key, { error: String(e?.message ?? e) });
    }
  }
  return m.get(key);
}

/**
 * Store a result computed elsewhere (the analysis worker, analyses/client.js) as the memoised
 * result of run(match, id): it must be what run(match, id) would return.
 */
export function seed(match, id, result) {
  if (!match || typeof match !== "object" || !byId[id]) return;
  let m = cache.get(match);
  if (!m) cache.set(match, (m = new Map()));
  m.set(`${id}|`, result);
}

/** Is run(match, id) memoised (no opts)? */
export const isMemoised = (match, id) => !!cache.get(match)?.has(`${id}|`);

let computeHook = null;
/** Call fn(match, id, opts) whenever run() computes instead of returning a memoised result (null: none). */
export function onCompute(fn) { computeHook = fn; }

/**
 * Forget memoised results for a match (and its line-up slices) after its data changed in
 * place, e.g. a rally result corrected in the UI.
 */
export function invalidate(match) {
  if (!match || typeof match !== "object") return;
  const all = [match, ...lineups(match).map((lu) => sliceMatch(match, lu))];
  for (const m of all) { cache.delete(m); invalidateSamples(m); invalidatePairRows(m); }
  for (const fn of listeners) { try { fn(match); } catch (e) { console.error(e); } }
}

const listeners = new Set();
/** Call fn(match) after invalidate(match) (e.g. the insights report cache). Returns an unsubscribe function. */
export function onInvalidate(fn) { listeners.add(fn); return () => listeners.delete(fn); }

/** Run every analysis: { id: result | {error} }. */
export function runAll(match, opts) {
  return Object.fromEntries(analyses.map((a) => [a.id, run(match, a.id, opts)]));
}
