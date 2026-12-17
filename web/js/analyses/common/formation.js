// Pair formations shared by the analyses (formations, partners, coordination, net-gaining):
// where the players stood at one instant, the formation of a pair from the two depth zones,
// and the joined partner samples of every play window ("pair rows"). Pure, no DOM.
import { upperBound } from "../../model.js";
import { zoneOf } from "../../config.js";
import { isNum, playerIds, playerPlaySamples, rallyById, allRallies } from "../util.js";
import { rallyLineup, pairId } from "../lineups.js";

export const FORMATIONS = [
  { id: "bothNet", label: "both at the net" },
  { id: "split", label: "split (one up, one back)" },
  { id: "bothBack", label: "both back" },
  { id: "other", label: "in transition (someone in no-man's land)" },
];
export const FORMATION_IDS = FORMATIONS.map((f) => f.id);
export const formationLabel = (f) => FORMATIONS.find((x) => x.id === f)?.label ?? f;

/** Formation of a pair from the two depth zones (net / mid / back), or null. */
export function formationOf(za, zb) {
  if (!za || !zb) return null;
  if (za === "net" && zb === "net") return "bothNet";
  if (za === "back" && zb === "back") return "bothBack";
  if ((za === "net" && zb === "back") || (za === "back" && zb === "net")) return "split";
  return "other";
}

/**
 * Court position {x, y} of a player at time t from the tracks, or null. The same value as
 * model.js sampleTrack (linear interpolation, a NaN neighbour falls back to the other one),
 * read straight from the decoded columns: formations, net-gaining and coordination call
 * this tens of thousands of times.
 */
export function positionAt(match, pid, t, group = "players") {
  const g = match?.tracks?.[group];
  if (!isNum(t) || !g?.spans?.length) return null;
  const sp = g.spans[upperBound(g.spans, t, (q) => q.t0) - 1];
  const cols = sp && t <= sp.t1 ? sp.data[pid] : null;
  if (!cols?.x || !cols?.y) return null;
  const f = (t - sp.t0) * g.rate_hz;
  const i0 = Math.min(sp.n - 1, Math.max(0, Math.floor(f))), i1 = Math.min(sp.n - 1, i0 + 1), w = f - i0;
  const at = (arr) => { const a = arr[i0], b = arr[i1]; return a !== a ? b : b !== b ? a : a + (b - a) * w; };
  const x = at(cols.x), y = at(cols.y);
  return isNum(x) && isNum(y) ? { x, y } : null;
}

/** Formation of `team` in rally r at time t, or null (untracked partner, unknown pair). */
export function formationAt(match, r, team, t, zones) {
  const pair = rallyLineup(match, r)[team] ?? [];
  if (pair.length !== 2) return null;
  const [a, b] = pair.map((p) => positionAt(match, p, t));
  if (!a || !b) return null;
  return formationOf(zoneOf(a.y, zones), zoneOf(b.y, zones));
}

const cache = new WeakMap();   // match -> Map(key -> pair rows)
export function invalidatePairRows(match) { if (match && typeof match === "object") cache.delete(match); }

/**
 * Joined partner samples of every tracked play window, with the partners of the moment
 * (rally.teams): [{ rally_id, team, pair: [a, b], id: "a+b", rate, rows }], one entry per
 * window and team where both partners have samples. A row is
 *   { t, a: {x, y}, b: {x, y}, za, zb, f (formation), anyNet, settled }
 * where `settled` is false during the first `settle` s after the serve (both pairs are still
 * moving into position: server and returner pass through no-man's land on every point).
 * Cached per match object (a line-up slice reuses its parent's rows); callers must not mutate.
 */
export function pairRows(match, s) {
  if (!match || typeof match !== "object") return [];
  const settle = s?.formation?.settle ?? 1.5;
  const key = `${s?.tracks?.group ?? "players"}|${s?.tracks?.minConf ?? 0}|${settle}|${(s?.zones ?? []).map((z) => z.max).join(",")}`;
  let c = cache.get(match);
  if (!c) cache.set(match, (c = new Map()));
  if (c.has(key)) return c.get(key);
  let out;
  if (match.lineup && match.parent) {
    const ids = new Set(allRallies(match).map((r) => r.id));
    out = pairRows(match.parent, s).filter((e) => ids.has(e.rally_id));
  } else out = computePairRows(match, s, settle);
  c.set(key, out);
  return out;
}

function computePairRows(match, s, settle) {
  const zones = s?.zones;
  const byPlayer = new Map(playerIds(match).map((p) => [p, playerPlaySamples(match, p, s)]));
  const any = [...byPlayer.values()].find((d) => d?.windows?.length);
  if (!any) return [];
  const rate = any.rate, out = [];
  const winIndex = new Map([...byPlayer].map(([p, d]) => [p, new Map((d?.windows ?? []).map((w) => [`${w.t0}`, w]))]));
  for (const w of any.windows) {
    const r = rallyById(match, w.rally_id);
    const lu = rallyLineup(match, r);
    const settledFrom = isNum(r?.serve_t) ? r.serve_t + settle : -Infinity;
    for (const team of ["A", "B"]) {
      const pair = lu[team];
      if (pair.length !== 2) continue;
      const [wa, wb] = pair.map((p) => winIndex.get(p)?.get(`${w.t0}`));
      if (!wa?.samples?.length || !wb?.samples?.length) continue;
      const bt = new Map(wb.samples.map((q) => [Math.round(q.t * 1000), q]));
      const rows = [];
      for (const qa of wa.samples) {
        const qb = bt.get(Math.round(qa.t * 1000));
        if (!qb) continue;
        const za = zoneOf(qa.y, zones), zb = zoneOf(qb.y, zones);
        const f = formationOf(za, zb);
        if (!f) continue;
        rows.push({ t: qa.t, a: qa, b: qb, za, zb, f, anyNet: za === "net" || zb === "net", settled: qa.t >= settledFrom });
      }
      if (rows.length) out.push({ rally_id: w.rally_id, team, pair, id: pairId(pair), rate, rows });
    }
  }
  return out;
}
