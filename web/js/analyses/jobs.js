// Analysis jobs: what the views need, as keys, in the order to compute them, and how to
// compute or store one. Pure; used by the analysis worker (worker-core.js), the main-thread
// client (client.js) and the main-thread fallback (prewarm.js).
//
// A key is
//   "<analysis id>"                  run(match, id) on the whole match
//   "<analysis id>@<line-up key>"    run(sliceMatch(match, lineup), id) (lineups.js)
//   "insights"                       report(match), the Insights report (insights/engine.js)
import { analyses, byId, run, seed, isMemoised } from "./index.js";
import { teamColumns, lineups, sliceMatch } from "./lineups.js";
import { rules } from "../insights/rules/index.js";
import { report, seedReport, hasReport } from "../insights/engine.js";

export const REPORT = "insights";

/** Key of an analysis on one line-up slice (or on the match itself when `slice` is the match). */
export function sliceKey(match, id, slice) {
  return slice === match || !slice?.lineup ? id : `${id}@${slice.lineup.key}`;
}

/**
 * Every key the views use, in priority order: what Insights needs and its report, the Stats
 * table (each line-up slice, then the match), the comparison, then every other analysis.
 */
export function planKeys(match) {
  const out = new Set();
  for (const id of rules.flatMap((r) => r.needs ?? [])) out.add(id);
  out.add(REPORT);
  const sliced = byId.comparison.needs;   // the comparison reads them on every line-up slice too
  for (const c of teamColumns(match)) for (const id of sliced) out.add(sliceKey(match, id, c.slice));
  for (const id of sliced) out.add(id);
  out.add("comparison");
  for (const a of analyses) out.add(a.id);
  return [...out];
}

/** The match (or slice) and analysis id of a key; null when the key names nothing. */
function target(match, key) {
  const at = key.indexOf("@");
  if (at < 0) return { m: match, id: key };
  const lu = lineups(match).find((l) => l.key === key.slice(at + 1));
  return lu ? { m: sliceMatch(match, lu), id: key.slice(0, at) } : null;
}

/** Compute a key (memoised by run / report). The report may throw; run never does. */
export function computeKey(match, key) {
  if (key === REPORT) return report(match);
  const t = target(match, key);
  return t ? run(t.m, t.id) : { error: `unknown key ${key}` };
}

/** Store a result computed elsewhere as the memoised result of its key. */
export function seedKey(match, key, result) {
  if (key === REPORT) return seedReport(match, result);
  const t = target(match, key);
  if (t) seed(t.m, t.id, result);
}

/** Is a key memoised? */
export function isComputed(match, key) {
  if (key === REPORT) return hasReport(match);
  const t = target(match, key);
  return !t || !byId[t.id] || isMemoised(t.m, t.id);   // nothing to wait for: run() answers {error}
}
