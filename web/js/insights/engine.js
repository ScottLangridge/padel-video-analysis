// Insights engine: runs every rule over the analysis results, tests what they found, controls
// the false discovery rate over all of it, and ranks what survives.
//
// A rule (web/js/insights/rules/*.js):
//   { id, category, title, needs: ["chains", ...], evaluate(results, match, cfg) -> Candidate[] }
//   cfg = the rule's settings (insights/settings.js: minN and its own constants).
// A Candidate:
//   { headline, detail?, magnitude (0..1, effect size), confidence (0..1, data quality),
//     clips: [{t0, t1, rally_id, label}], players: ["P1", ...] (one = personal, two = a pair,
//     none = the match), polarity: "strength" | "weakness" | "info", n (smallest sample),
//     evidence, key?, dataNote? }
//   evidence (exactly one of):
//     { a: {k, n}, b: {k, n} }     counts against counts: two-sided Fisher exact test
//     { a: {k, n}, p0 }            counts against a fixed rate: exact binomial test
//     { p, test: "…" }             a p-value the rule computed (a permutation test over rallies)
//     { descriptive: true }        not a comparison: shown under "Match observations", never
//                                  as a strength or weakness, and not counted as tested
//   or a data note { note: "..." } (shown, never ranked).
//
// Rules return every candidate that has the minimum sample; they do not filter on
// significance. The engine:
//   1. drops candidates below max(cfg.minN, engine.floorN) (`small`), or malformed (`errors`);
//   2. computes a p-value for every comparative candidate (`tested`);
//   3. keeps those that survive Benjamini–Hochberg at q (engine.q) over all tested candidates
//      of the match together (`rejected` = the rest);
//   4. turns one rule's same-direction personal findings that cover every player into one
//      match-level observation (a pattern of the match, not four personal weaknesses);
//   5. scores magnitude × confidence × n / (n + 10), dedupes by key, and ranks.
import { run as runAnalysis } from "../analyses/index.js";
import { matchCache } from "../analyses/common/cache.js";
import { rules as defaultRules } from "./rules/index.js";
import { insightSettings } from "./settings.js";
import { isNum, clamp01, uniqClips } from "./util.js";
import { fisher, binomialTest, benjaminiHochberg } from "../analyses/common/stats.js";

export const CATEGORIES = ["Partnership", "Serve & return", "Formation", "Net play", "Shots", "Errors", "Pressure", "Movement & stamina"];

/** Minimum sample for a rule. */
export const minNOf = (rule, S = insightSettings()) => Math.max(S.rules[rule?.id]?.minN ?? rule?.minN ?? S.engine.minN, S.engine.floorN);

/** Is a candidate well formed and big enough for its rule? (Significance is decided later.) */
export function admissible(f, rule, S = insightSettings()) {
  if (!f || typeof f.headline !== "string" || !f.headline) return false;
  const minN = minNOf(rule, S);
  const ns = [f.n, f.evidence?.a?.n, f.evidence?.b?.n].filter((x) => x !== undefined);
  if (!ns.length || ns.some((x) => !isNum(x) || x < minN)) return false;
  if (!isNum(f.magnitude) || !isNum(f.confidence) || f.magnitude <= 0) return false;
  return !!f.evidence;
}

/** The p-value of a candidate's evidence, or null when it is descriptive / malformed. */
export function pValue(ev) {
  if (!ev || ev.descriptive) return null;
  if (isNum(ev.p)) return ev.p;
  if (ev.a && ev.b) return fisher(ev.a, ev.b);
  if (ev.a && isNum(ev.p0)) return binomialTest(ev.a, ev.p0);
  return null;
}

export const score = (f) => clamp01(f.magnitude) * clamp01(f.confidence) * (f.n / (f.n + 10));

/** One match-level observation from a rule's personal findings that cover every player. */
function mergeAll(rule, list, match) {
  const names = (pid) => match?.index?.players?.get?.(pid)?.name ?? pid;
  const pol = list[0].polarity;
  return {
    ...list[0],
    headline: rule.allPlayersHeadline?.(list, match)
      ?? `${rule.title ?? rule.id}: the same for all ${list.length} players, so it is a pattern of this match, not a personal ${pol === "strength" ? "strength" : "weakness"}.`,
    detail: list.map((f) => f.headline).join(" "),
    players: [], polarity: "info", key: `${rule.id}|all|${pol}`,
    n: Math.min(...list.map((f) => f.n)), magnitude: Math.max(...list.map((f) => f.magnitude)),
    confidence: Math.min(...list.map((f) => f.confidence)), p: Math.max(...list.map((f) => f.p ?? 0)),
    clips: uniqClips(...list.map((f) => f.clips)).slice(0, 60), mergedFrom: list.map((f) => f.players[0]).map(names),
  };
}

/**
 * Run the rules on a match.
 * opts: { rules, run (analysis runner), settings (override of insights/settings.js) }
 * Returns { findings (ranked, tested and kept), observations (descriptive), top,
 *   players: {P1: {strengths, weaknesses, partner}}, notes, errors,
 *   tested, rejected, small, q }
 */
export function generate(match, opts = {}) {
  const rules = opts.rules ?? defaultRules;
  const runner = opts.run ?? runAnalysis;
  const S = insightSettings(opts.settings);
  const E = S.engine;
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

  const cands = [], notes = [], errors = [];
  let small = 0;
  for (const rule of rules) {
    let items;
    const cfg = { ...(S.rules[rule.id] ?? {}), minN: minNOf(rule, S), permutations: E.permutations };
    try {
      const res = resultsFor(rule.needs);
      if ((rule.needs ?? []).some((id) => !res[id])) { notes.push({ rule: rule.id, note: `${rule.title ?? rule.id}: analysis unavailable.` }); continue; }
      items = rule.evaluate(res, match, cfg) ?? [];
    } catch (e) {
      errors.push({ rule: rule.id, error: String(e?.message ?? e) });
      continue;
    }
    for (const f of items) {
      if (f?.note) { notes.push({ rule: rule.id, note: f.note }); continue; }
      if (!admissible(f, rule, S)) { small++; continue; }
      const g = {
        ...f, rule: rule.id, category: f.category ?? rule.category, polarity: f.polarity ?? "info",
        players: [...new Set(f.players ?? [])], clips: (f.clips ?? []).filter((c) => c && isNum(c.t0) && isNum(c.t1) && c.t1 > c.t0),
        confidence: clamp01(f.confidence), magnitude: clamp01(f.magnitude),
        descriptive: !!f.evidence.descriptive, p: pValue(f.evidence),
      };
      if (!g.descriptive && g.p === null) { errors.push({ rule: rule.id, error: `candidate without a test: ${g.headline}` }); continue; }
      g.key = f.key ?? `${rule.id}|${[...g.players].sort().join("+")}|${g.polarity}`;
      g.score = score(g);
      g.lowConfidence = g.confidence < E.lowConfidence;
      cands.push(g);
    }
  }

  // Multiple-comparison control over every tested candidate of the match.
  const tested = cands.filter((f) => !f.descriptive);
  const bh = benjaminiHochberg(tested.map((f) => f.p), E.q);
  tested.forEach((f, i) => { f.q = bh.adjusted[i]; });
  const kept = tested.filter((_, i) => bh.pass[i]);
  const observations = cands.filter((f) => f.descriptive);

  // A rule whose personal findings point the same way for every player describes the match.
  const ids = (match?.players ?? []).map((p) => p.id);
  const merge = (list) => {
    const out = [...list];
    const groups = new Map();
    for (const f of list) {
      if (f.players.length !== 1) continue;
      const k = `${f.rule}|${f.polarity}`;
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(f);
    }
    for (const [, g] of groups) {
      const covered = new Set(g.map((f) => f.players[0]));
      if (ids.length >= 2 && ids.every((p) => covered.has(p))) {
        const rule = rules.find((r) => r.id === g[0].rule);
        for (const f of g) out.splice(out.indexOf(f), 1);
        out.push({ ...mergeAll(rule, g, match), score: Math.max(...g.map((f) => f.score)), descriptive: g[0].descriptive });
      }
    }
    return out;
  };
  const dedupe = (list) => {
    const byKey = new Map();
    for (const f of list) if (!byKey.has(f.key) || byKey.get(f.key).score < f.score) byKey.set(f.key, f);
    return [...byKey.values()].sort((a, b) => b.score - a.score || a.headline.localeCompare(b.headline));
  };
  const merged = merge(kept);
  const findings = dedupe(merged.filter((f) => !f.descriptive && f.players.length));
  const matchLevel = merged.filter((f) => !f.players.length);
  const obs = dedupe([...matchLevel, ...merge(observations)]);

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
  // Player cards: personal findings in the top lists, pair findings in "with your partner".
  const players = Object.fromEntries(ids.map((pid) => {
    const solo = findings.filter((f) => f.players.length === 1 && f.players[0] === pid);
    return [pid, {
      strengths: pick(solo.filter((f) => f.polarity === "strength"), E.perPlayer, 1),
      weaknesses: pick(solo.filter((f) => f.polarity === "weakness"), E.perPlayer, 1),
      partner: findings.filter((f) => f.players.length >= 2 && f.players.includes(pid)).slice(0, E.perPlayer),
    }];
  }));
  return {
    findings, observations: obs, top: pick(findings, E.top, E.perRuleTop), players, notes, errors,
    tested: tested.length, rejected: tested.length - kept.length, small, q: E.q,
  };
}

// ---------------------------------------------------------------------------
// Report cache: one report per match object, dropped when its analyses are invalidated
// (a corrected result). The Insights tab and the Player card share it.
// ---------------------------------------------------------------------------
const reports = matchCache();   // match -> Map("report" -> report)

/** Store a report computed elsewhere (the analysis worker) as report(match). */
export function seedReport(match, rep) { if (match && typeof match === "object") reports.of(match).set("report", rep); }
export const hasReport = (match) => !!reports.peek(match)?.has("report");

/** generate(match, { run }) memoised per match object. */
export function report(match) {
  if (!match || typeof match !== "object") return generate(match, { run: runAnalysis });
  const memo = reports.of(match);
  if (!memo.has("report")) memo.set("report", generate(match, { run: runAnalysis }));
  return memo.get("report");
}
