// Helpers for insight rules: sample-size statistics (Wilson intervals), plain-English
// number formatting, player / pair names and data confidence. Pure, no DOM.
import { winnerConfidence, isManual } from "../confidence.js";

export const isNum = (x) => typeof x === "number" && Number.isFinite(x);

// Minimum sample sizes. A rule may ask for more (rule.minN), never for less than FLOOR_N.
export const MIN_N = 10;
export const FLOOR_N = 8;
/** z for the Wilson intervals the engine uses to call two rates different (80% two-sided). */
export const Z = 1.28;

/** Wilson score interval of k successes in n: { p, lo, hi } (p null when n = 0). */
export function wilson(k, n, z = Z) {
  if (!(n > 0)) return { p: null, lo: 0, hi: 1 };
  const p = k / n, z2 = z * z;
  const den = 1 + z2 / n;
  const centre = (p + z2 / (2 * n)) / den;
  const half = (z * Math.sqrt((p * (1 - p)) / n + z2 / (4 * n * n))) / den;
  return { p, lo: Math.max(0, centre - half), hi: Math.min(1, centre + half) };
}

/** Do the Wilson intervals of a = {k, n} and b = {k, n} not overlap? */
export function separated(a, b, z = Z) {
  if (!(a?.n > 0 && b?.n > 0)) return false;
  const wa = wilson(a.k, a.n, z), wb = wilson(b.k, b.n, z);
  return wa.lo > wb.hi || wb.lo > wa.hi;
}

/** Does the Wilson interval of a = {k, n} exclude the rate p0? */
export function excludes(a, p0, z = Z) {
  if (!(a?.n > 0) || !isNum(p0)) return false;
  const w = wilson(a.k, a.n, z);
  return w.lo > p0 || w.hi < p0;
}

/** {k, n} from a pct stat cell. */
export const kn = (st) => ({ k: st?.num ?? 0, n: st?.den ?? 0 });

export const pct = (p) => (isNum(p) ? `${Math.round(p * 100)}%` : "n/a");
/** "9/12 (75%)" */
export const frac = (k, n) => `${k}/${n} (${pct(n ? k / n : null)})`;
export const fracOf = (st) => frac(st?.num ?? 0, st?.den ?? 0);
export const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
export const num1 = (x) => (isNum(x) ? x.toFixed(1) : "n/a");

export const name = (match, id) => match?.index?.players?.get?.(id)?.name ?? (match?.players ?? []).find((p) => p.id === id)?.name ?? id ?? "?";
export const pairName = (match, ids) => (ids ?? []).map((id) => name(match, id)).join(" & ");

const TYPE_NAMES = { forehand: "forehand", backhand: "backhand", volley: "volley", smash: "smash", bandeja: "bandeja",
  vibora: "víbora", lob: "lob", serve: "serve", other: "other shot", unknown: "unclassified shot" };
export const typeName = (t, n = 1) => {
  const s = TYPE_NAMES[t] ?? t;
  return n === 1 ? s : s.endsWith("sh") ? `${s}es` : s.endsWith("y") && !s.endsWith("ey") ? `${s.slice(0, -1)}ies` : `${s}s`;
};
/** Shot types the rules talk about (unknown / other are too vague to coach on). */
export const COACHABLE_TYPES = ["forehand", "backhand", "volley", "smash", "bandeja", "vibora", "lob"];

/** Mean winner confidence of the rallies a clip list covers (manual = 1, unknown = 0.5). */
export function clipsConfidence(match, clips) {
  const ids = [...new Set((clips ?? []).map((c) => c?.rally_id).filter(Boolean))];
  if (!ids.length) return 0.5;
  let sum = 0;
  for (const id of ids) {
    const r = match?.index?.rallies?.get?.(id) ?? (match?.rallies ?? []).find((x) => x.id === id);
    const c = isManual(r, "winner_team") ? 1 : winnerConfidence(r);
    sum += isNum(c) ? c : 0.5;
  }
  return sum / ids.length;
}

/** Sort clips by time and drop exact duplicates. */
export function uniqClips(...lists) {
  const seen = new Set(), out = [];
  for (const c of lists.flat()) {
    if (!c || !isNum(c.t0) || !isNum(c.t1) || c.t1 <= c.t0) continue;
    const k = `${c.t0}|${c.t1}`;
    if (seen.has(k)) continue;
    seen.add(k);
    out.push(c);
  }
  return out.sort((a, b) => a.t0 - b.t0);
}

export const clamp01 = (x) => Math.max(0, Math.min(1, x));

/** Note text for findings that rest on the video model's shot types. */
export const TYPE_NOTE = "Shot types come from a low-resolution video model and are often wrong; treat the shot names as a hint.";
export const WINNER_NOTE = "Many rally winners were detected with low confidence; check the clips.";
