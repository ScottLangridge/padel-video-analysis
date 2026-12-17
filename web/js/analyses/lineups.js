// Line-ups and partnerships. Partners may rotate during a match (SCHEMA.md §5: optional
// `rally.teams`), so "Team A" is not one pair of people for the whole match. This module
// finds the line-ups, cuts the match into one slice per line-up (so every analysis can be
// re-run with the right partners). The points each pairing won: partnerships.js.
//
//   lineups(match)          -> [{ key, teams: {A: [P1, P2], B: [P3, P4]}, rallyIds, sets, t0, t1 }]
//   sliceMatch(match, lu)   -> a model with only that line-up's rallies, players[].team = line-up
//   teamColumns(match)      -> the team columns a table should show: one per team when the match
//                              has a single line-up, else one per partnership per line-up
//   pairName(match, pair)   -> "Ann & Bob"
// Pure functions, no DOM.
import { buildIndex } from "../model.js";
import { allRallies, isNum, TEAMS, playerNameOrUndefined } from "./util.js";
import { matchCache } from "./common/cache.js";

// Forgotten with the other per-match caches (analyses/index.js invalidate): the line-ups read
// score_before (their sets), which a corrected result re-tallies, and the slices copy the players.
// Slice keys (line-up keys) stay the same as long as the line-ups do.
const cache = matchCache();   // match -> Map("lineups" -> { lineups, slices: Map(key -> slice) })
const memo = (match) => {
  const m = cache.of(match);
  let c = m.get("lineups");
  if (!c) m.set("lineups", (c = { lineups: null, slices: new Map() }));
  return c;
};

/** The line-up of one rally: its `teams`, or the players' starting teams. Pairs sorted by id. */
export function rallyLineup(match, r) {
  // Memoised per rally (hot: every analysis asks per rally); recomputed when its teams or the
  // match's players change (corrections replace those objects).
  const hit = r && typeof r === "object" ? luMemo.get(r) : null;
  if (hit && hit.teams === r.teams && hit.players === match?.players) return hit.out;
  const out = computeLineup(match, r);
  Object.freeze(out.A); Object.freeze(out.B); Object.freeze(out);
  if (r && typeof r === "object") luMemo.set(r, { teams: r.teams, players: match?.players, out });
  return out;
}
const luMemo = new WeakMap();

function computeLineup(match, r) {
  const out = { A: [], B: [] };
  const given = r?.teams;
  if (given && TEAMS.every((t) => Array.isArray(given[t]) && given[t].length)) {
    for (const t of TEAMS) out[t] = [...given[t]].sort();
    return out;
  }
  for (const p of match?.players ?? []) if (out[p.team]) out[p.team].push(p.id);
  for (const t of TEAMS) out[t].sort();
  return out;
}

export const pairId = (pair) => [...(pair ?? [])].sort().join("+");
export const lineupKey = (lu) => `A:${pairId(lu.A)}|B:${pairId(lu.B)}`;

/** Set number (1-based) of a rally from its score, or null. */
export function setOf(r) {
  const sets = r?.score_before?.sets;
  return Array.isArray(sets) ? sets.length + 1 : null;
}

/** Distinct line-ups in order of first appearance. Cached per match object. */
export function lineups(match) {
  const c = memo(match);
  if (c.lineups) return c.lineups;
  const byKey = new Map();
  for (const r of allRallies(match)) {      // every rally (non-points too): slices keep them, analyses filter
    const lu = rallyLineup(match, r);
    const key = lineupKey(lu);
    let e = byKey.get(key);
    if (!e) byKey.set(key, (e = { key, teams: lu, rallyIds: [], sets: [], t0: r.start_t ?? null, t1: r.end_t ?? null }));
    e.rallyIds.push(r.id);
    const s = setOf(r);
    if (s != null && !e.sets.includes(s)) e.sets.push(s);
    if (isNum(r.end_t)) e.t1 = Math.max(e.t1 ?? r.end_t, r.end_t);
  }
  if (!byKey.size) {                       // no rallies: the starting line-up
    const lu = rallyLineup(match, null);
    byKey.set(lineupKey(lu), { key: lineupKey(lu), teams: lu, rallyIds: [], sets: [], t0: null, t1: null });
  }
  for (const e of byKey.values()) e.sets.sort((a, b) => a - b);
  c.lineups = [...byKey.values()];
  return c.lineups;
}

/** True when partners change during the match. */
export const rotates = (match) => lineups(match).length > 1;

/**
 * The match restricted to one line-up: its rallies, their shots, events and play segments,
 * with players[].team set to the line-up, so team aggregates in every analysis use the
 * right partners. Shares the rally/shot/event objects and the tracks with the full match
 * (analyses never mutate them). Cached per match object.
 */
export function sliceMatch(match, lu) {
  const c = memo(match);
  if (c.slices.has(lu.key)) return c.slices.get(lu.key);
  const ids = new Set(lu.rallyIds);
  const teamOf = new Map(TEAMS.flatMap((t) => lu.teams[t].map((p) => [p, t])));
  const m = {
    ...match,
    players: (match.players ?? []).map((p) => ({ ...p, team: teamOf.get(p.id) ?? p.team })),
    rallies: (match.rallies ?? []).filter((r) => ids.has(r.id)),
    shots: (match.shots ?? []).filter((s) => ids.has(s.rally_id)),
    events: (match.events ?? []).filter((e) => ids.has(e.rally_id)),
    segments: (match.segments ?? []).filter((s) => s.kind === "play" && ids.has(s.rally_id)),
    lineup: lu,
    parent: match,
  };
  m.index = buildIndex(m);
  c.slices.set(lu.key, m);
  return m;
}

/** Display name of a pair: "Ann & Bob". */
export function pairName(match, pair) {
  return (pair ?? []).map((id) => playerNameOrUndefined(match, id) ?? id).join(" & ");
}

/** "Set 3", "Sets 1–2", "Sets 1, 3" or "" */
export function setsLabel(sets) {
  if (!sets?.length) return "";
  if (sets.length === 1) return `Set ${sets[0]}`;
  const contiguous = sets.every((s, i) => !i || s === sets[i - 1] + 1);
  return `Sets ${contiguous ? `${sets[0]}–${sets[sets.length - 1]}` : sets.join(", ")}`;
}

/**
 * Team columns for tables. Single line-up: [{id: "A"}, {id: "B"}] keyed by team letter.
 * Rotating partners: one column per (line-up, team), id = "<pair>@<line-up index>", so a
 * table never lumps different partners together.
 * Each column: { id, team, players, lineup, label (pair or team name), sub ("Sets 1–2"), slice }
 */
export function teamColumns(match) {
  const lus = lineups(match);
  if (lus.length <= 1) {
    const lu = lus[0];
    return TEAMS.map((t) => ({
      id: t, team: t, players: lu?.teams[t] ?? [], lineup: lu ?? null, slice: match,
      label: match?.teams?.[t]?.name ?? `Team ${t}`, sub: lu ? pairName(match, lu.teams[t]) : "",
    }));
  }
  return lus.flatMap((lu, i) => TEAMS.map((t) => ({
    id: `${pairId(lu.teams[t])}@${i + 1}`, team: t, players: lu.teams[t], lineup: lu,
    slice: sliceMatch(match, lu), label: pairName(match, lu.teams[t]), sub: setsLabel(lu.sets) || `Line-up ${i + 1}`,
  })));
}

/** Team label for one rally: the pair's names when partners rotate, else the team name. */
export function rallyTeamLabel(match, r, t) {
  if (!t) return null;
  if (!rotates(match)) return match?.teams?.[t]?.name ?? `Team ${t}`;
  return pairName(match, rallyLineup(match, r)[t]);
}
