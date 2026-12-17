// Registry of analysis plugins. Each plugin is a pure module:
//   export default { id, title, description, compute(match, opts?) -> result }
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

export const analyses = [hits, outcomes, serves, returns, rallies, momentum, zones, movement, partners, heatmap, contact, placement, comparison];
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
    try {
      const results = id === "comparison" ? Object.fromEntries(["hits", "outcomes", "serves", "returns", "zones", "movement", "partners", "contact", "placement"].map((d) => [d, run(match, d, opts)]).filter(([, v]) => !v?.error)) : undefined;
      m.set(key, a.compute(match, results ? { ...(opts ?? {}), results } : opts));
    } catch (e) {
      console.error(`analysis ${id} failed`, e);
      m.set(key, { error: String(e?.message ?? e) });
    }
  }
  return m.get(key);
}

/** Run every analysis: { id: result | {error} }. */
export function runAll(match, opts) {
  return Object.fromEntries(analyses.map((a) => [a.id, run(match, a.id, opts)]));
}
