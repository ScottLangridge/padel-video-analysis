// Helpers for insight rules: each player against the others pooled, plain-English number
// formatting, player / pair names and data confidence. Pure, no DOM. The statistics
// (wilson, kn, pooled, rate, tests) are in analyses/common/stats.js.
import { winnerConfidence, isManual } from "../confidence.js";
import { isNum } from "../analyses/util.js";
import { pooled, kn } from "../analyses/common/stats.js";

export { isNum };

/** Each id's {k, n} (from pct stat cells) against the other ids' pooled {k, n}. */
export function vsOthers(stats) {
  const ids = Object.keys(stats);
  return ids.map((id) => ({ id, pid: id, a: kn(stats[id]), b: pooled(ids.filter((q) => q !== id).map((q) => kn(stats[q]))), st: stats[id] }));
}

export const pct = (p) => (isNum(p) ? `${Math.round(p * 100)}%` : "n/a");
/** "9/12 (75%)" */
export const frac = (k, n) => `${k}/${n} (${pct(n ? k / n : null)})`;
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

// When a finding carries a data note. These cut-offs are not engine.lowConfidence (0.6, the ⚠
// on any finding whose overall confidence is low): they look at one input (the winners of the
// clips, or the shot types) and add a sentence explaining it.
/** Mean winner confidence of the clips (clipsConfidence) below this: WINNER_NOTE. */
export const WINNER_NOTE_BELOW = 0.5;
/** Shot-type confidence below this: TYPE_NOTE. */
export const TYPE_NOTE_BELOW = 0.7;
export const winnerNote = (c) => (c < WINNER_NOTE_BELOW ? WINNER_NOTE : undefined);
export const typeNote = (c) => (c < TYPE_NOTE_BELOW ? TYPE_NOTE : undefined);

/**
 * Confidence of a finding from the winner confidence of its clips c: weight * c + floor (a
 * floor because the counts behind it do not depend on the winners alone).
 */
export const CLIP_BLEND = { zone: [0.85, 0.1], errors: [0.75, 0.2] };
export const blendConfidence = ([weight, floor], c) => weight * c + floor;

/** Both sides of a comparison have at least minN. */
export const bothBig = (a, b, minN) => a.n >= minN && b.n >= minN;
/** n (the smaller side) and evidence of a counts-against-counts candidate (Fisher in the engine). */
export const versus = (a, b) => ({ n: Math.min(a.n, b.n), evidence: { a, b } });
