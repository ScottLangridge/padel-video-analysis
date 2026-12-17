// Insights engine: runs every rule over the analysis results and ranks what they found.
//
// A rule (web/js/insights/rules/*.js):
//   { id, category, needs: ["chains", ...], minN?, evaluate(results, match) -> Finding[] }
// A Finding:
//   { headline, detail?, magnitude (0..1, effect size), confidence (0..1, data quality),
//     clips: [{t0, t1, rally_id, label}], players: ["P1", ...],
//     polarity: "strength" | "weakness" | "info",
//     n: smallest sample behind it,
//     evidence?: { a: {k, n}, b?: {k, n}, p0? }   // a rate vs another rate or vs a baseline p0
//     key?, dataNote? }
//   or a data note { note: "..." } (shown, never ranked).
//
// The engine drops findings whose sample is below max(rule.minN ?? MIN_N, FLOOR_N), and those
// whose evidence does not hold up (Wilson intervals overlapping, or containing p0). It scores
// score = magnitude × confidence × n / (n + 10), dedupes by key, and returns the ranking,
// the top findings overall and each player's top strengths and things to work on.
import { run as runAnalysis } from "../analyses/index.js";
import { rules as defaultRules } from "./rules/index.js";
import { MIN_N, FLOOR_N, separated, excludes, isNum, clamp01 } from "./util.js";

export const LOW_CONFIDENCE = 0.6;   // findings below this carry a data-confidence note
export const CATEGORIES = ["Partnership", "Serve & return", "Formation", "Net play", "Shots", "Errors", "Pressure", "Movement & stamina"];

/** Does a finding pass the sample-size and evidence checks for its rule? */
export function admissible(f, rule) {
  const minN = Math.max(rule?.minN ?? MIN_N, FLOOR_N);
  if (!f || typeof f.headline !== "string" || !f.headline) return false;
  const ns = [f.n, f.evidence?.a?.n, f.evidence?.b?.n].filter((x) => x !== undefined);
  if (!ns.length || ns.some((x) => !isNum(x) || x < minN)) return false;
  if (!isNum(f.magnitude) || !isNum(f.confidence) || f.magnitude <= 0) return false;
  const ev = f.evidence;
  if (ev?.a && ev.b && !separated(ev.a, ev.b)) return false;
  if (ev?.a && !ev.b && isNum(ev.p0) && !excludes(ev.a, ev.p0)) return false;
  return true;
}

export const score = (f) => clamp01(f.magnitude) * clamp01(f.confidence) * (f.n / (f.n + 10));

/**
 * Run the rules on a match.
 * opts: { rules, run (analysis runner, default analyses/index.js run), perPlayer = 3, top = 6, perRuleTop = 2 }
 * Returns { findings (ranked), top, players: {P1: {strengths, weaknesses}}, notes: [{rule, note}], errors: [{rule, error}] }
 */
export function generate(match, opts = {}) {
  const rules = opts.rules ?? defaultRules;
  const runner = opts.run ?? runAnalysis;
  const perPlayer = opts.perPlayer ?? 3, top = opts.top ?? 6, perRuleTop = opts.perRuleTop ?? 2;
  const cache = new Map();
  const resultsFor = (needs) => {
    const out = {};
    for (const id of needs ?? []) {
      if (!cache.has(id)) cache.set(id, runner(match, id));
      const r = cache.get(id);
      if (r && !r.error) out[id] = r;
    }
    return out;
  };

  const found = [], notes = [], errors = [];
  let rejected = 0;
  for (const rule of rules) {
    let items;
    try {
      const res = resultsFor(rule.needs);
      if ((rule.needs ?? []).some((id) => !res[id])) { notes.push({ rule: rule.id, note: `${rule.title ?? rule.id}: analysis unavailable.` }); continue; }
      items = rule.evaluate(res, match) ?? [];
    } catch (e) {
      errors.push({ rule: rule.id, error: String(e?.message ?? e) });
      continue;
    }
    for (const f of items) {
      if (f?.note) { notes.push({ rule: rule.id, note: f.note }); continue; }
      if (!admissible(f, rule)) { rejected++; continue; }
      const g = {
        ...f, rule: rule.id, category: f.category ?? rule.category, polarity: f.polarity ?? "info",
        players: [...new Set(f.players ?? [])], clips: (f.clips ?? []).filter((c) => c && isNum(c.t0) && isNum(c.t1) && c.t1 > c.t0),
        confidence: clamp01(f.confidence), magnitude: clamp01(f.magnitude),
      };
      g.key = f.key ?? `${rule.id}|${[...g.players].sort().join("+")}|${g.polarity}`;
      g.score = score(g);
      g.lowConfidence = g.confidence < LOW_CONFIDENCE;
      found.push(g);
    }
  }

  // Dedupe: one finding per key (the best scoring).
  const byKey = new Map();
  for (const f of found) if (!byKey.has(f.key) || byKey.get(f.key).score < f.score) byKey.set(f.key, f);
  const findings = [...byKey.values()].sort((a, b) => b.score - a.score || a.headline.localeCompare(b.headline));

  const pick = (list, n, maxPerRule) => {
    const out = [], perRule = new Map();
    for (const f of list) {
      if ((perRule.get(f.rule) ?? 0) >= maxPerRule) continue;
      out.push(f);
      perRule.set(f.rule, (perRule.get(f.rule) ?? 0) + 1);
      if (out.length >= n) return out;
    }
    for (const f of list) { if (out.length >= n) break; if (!out.includes(f)) out.push(f); }   // fill when rules are few
    return out;
  };
  const ids = (match?.players ?? []).map((p) => p.id);
  const players = Object.fromEntries(ids.map((pid) => {
    const mine = findings.filter((f) => f.players.includes(pid));
    return [pid, {
      strengths: pick(mine.filter((f) => f.polarity === "strength"), perPlayer, 1),
      weaknesses: pick(mine.filter((f) => f.polarity === "weakness"), perPlayer, 1),
    }];
  }));
  return { findings, top: pick(findings, top, perRuleTop), players, notes, errors, rejected };
}
