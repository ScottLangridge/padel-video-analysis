// Team formations with the partners of the moment (rally.teams): for every tracked play
// sample, is each pair both at the net, both back, split or in transition? Time share per
// pair and per line-up (from `formation.settle` s after the serve, when both pairs have
// moved into position), the share with at least one partner in the net zone, per-rally
// seconds (for tests over rallies), and points won by the formation held one shot before
// the end of the point.
import { settings } from "./settings.js";
import { rallies, shotClip, pctStat, ratio, TEAMS, playerIds, hasTracks, decided, isNum } from "./util.js";
import { lineups, lineupKey, rallyLineup, pairId } from "./lineups.js";
import { FORMATIONS, FORMATION_IDS, formationAt, formationLabel, pairRows } from "./common/formation.js";
import { runClips } from "./common/clips.js";

const KEYS = [...FORMATION_IDS, "anyNet"];
const zeros = () => Object.fromEntries(KEYS.map((f) => [f, 0]));
const lists = () => Object.fromEntries(FORMATION_IDS.map((f) => [f, []]));

/**
 * The shot whose moment decides "the formation before the end": the shot one before the
 * last rally shot (so the formation is not just the result of the final shot), when the
 * point had at least 3 shots and that shot is not a serve. Null otherwise.
 */
export function shotBeforeEnd(r) {
  const list = (r?.shots ?? []).filter((x) => isNum(x?.t) && !x.fault && !x.let);
  if (list.length < 3) return null;
  const x = list[list.length - 2];
  return x.type === "serve" ? null : x;
}

export default {
  id: "formations",
  title: "Formations",
  description: "Pair formation during play (both at net, split, both back, in transition) with the partners of the moment: time share per pair and per line-up from 1.5 s after the serve, the share with at least one partner at the net, and points won by the formation held one shot before the end of the point.",
  compute(match, opts) {
    const s = settings(opts);
    const zones = s.zones;
    const available = hasTracks(match, s.tracks.group);
    const pairs = new Map();      // pairId -> accumulator
    const pairAcc = (pair) => {
      const id = pairId(pair);
      if (!pairs.has(id)) pairs.set(id, { id, players: [...pair].sort(), secs: zeros(), clips: lists(), won: lists(), lost: lists(), unknownLast: 0, byRally: new Map() });
      return pairs.get(id);
    };
    const luAcc = new Map(lineups(match).map((lu) => [lu.key, { key: lu.key, sets: lu.sets, teams: lu.teams, secs: { A: zeros(), B: zeros() }, byRally: new Map() }]));
    const pointIds = new Set(rallies(match).map((r) => r.id));

    // --- time share, from the joined partner samples (common/formation.js pairRows)
    for (const e of available ? pairRows(match, s) : []) {
      if (!pointIds.has(e.rally_id)) continue;
      const dt = 1 / e.rate;
      const r = match.index?.rallies?.get?.(e.rally_id);
      const lk = luAcc.get(lineupKey(rallyLineup(match, r)));
      const acc = pairAcc(e.pair);
      const mine = zeros();
      const settled = e.rows.filter((q) => q.settled);
      for (const q of settled) { mine[q.f] += dt; if (q.anyNet) mine.anyNet += dt; }
      for (const k of KEYS) { acc.secs[k] += mine[k]; if (lk) lk.secs[e.team][k] += mine[k]; }
      const total = FORMATION_IDS.reduce((a, f) => a + mine[f], 0);
      if (total > 0) {
        acc.byRally.set(e.rally_id, { rally_id: e.rally_id, total, ...mine });
        if (lk) {
          const row = lk.byRally.get(e.rally_id) ?? { rally_id: e.rally_id, A: null, B: null };
          row[e.team] = { total, ...mine };
          lk.byRally.set(e.rally_id, row);
        }
      }
      for (const f of FORMATION_IDS) {
        acc.clips[f].push(...runClips(settled, (q) => q.f === f, { dt, minLen: 1.0, rally_id: e.rally_id, label: `${acc.players.join(" & ")}: ${formationLabel(f)}` }));
      }
    }

    // --- formation one shot before the end of each decided point (shotBeforeEnd)
    const atLast = [];
    for (const r of rallies(match)) {
      if (!decided(r)) continue;
      const x = shotBeforeEnd(r);
      const lu = rallyLineup(match, r);
      const row = { rally_id: r.id, t: x?.t ?? null, winner_team: r.winner_team, A: null, B: null, pairs: { A: pairId(lu.A), B: pairId(lu.B) } };
      if (!x) { atLast.push(row); continue; }
      const clip = shotClip(match, x, { pre: 2.5, post: 3 }, `Rally ${r.index ?? r.id}: before the last shot`);
      if (clip && isNum(r.end_t)) clip.t1 = Math.max(clip.t1, r.end_t + 1);
      for (const t of TEAMS) {
        if (lu[t].length !== 2) continue;
        const acc = pairAcc(lu[t]);
        const f = available ? formationAt(match, r, t, x.t, zones) : null;
        row[t] = f;
        if (!f) { acc.unknownLast++; continue; }
        if (clip) (r.winner_team === t ? acc.won : acc.lost)[f].push(clip);
      }
      atLast.push(row);
    }

    const shareOf = (secs, clips) => {
      const total = FORMATION_IDS.reduce((a, f) => a + secs[f], 0);
      const out = Object.fromEntries(FORMATION_IDS.map((f) => [f, { v: ratio(secs[f], total), num: secs[f], den: total, ...(clips ? { clips: clips[f] } : {}) }]));
      out.anyNet = { v: ratio(secs.anyNet, total), num: secs.anyNet, den: total };
      return { total, share: out };
    };
    const summarise = (acc) => {
      const { total, share } = shareOf(acc.secs, acc.clips);
      const beforeEnd = Object.fromEntries(FORMATION_IDS.map((f) => {
        const w = acc.won[f].length, n = w + acc.lost[f].length;
        return [f, { ...pctStat(w, n, acc.won[f]), allClips: [...acc.won[f], ...acc.lost[f]].sort((a, b) => a.t0 - b.t0), lostClips: acc.lost[f] }];
      }));
      return { id: acc.id, players: acc.players, time: { v: total || null }, share, beforeEnd, unknownLast: acc.unknownLast, rallies: [...acc.byRally.values()] };
    };
    const pairsOut = Object.fromEntries([...pairs.values()].map((a) => [a.id, summarise(a)]));

    // Per player: the formation of their team before the end, over every partner they had.
    const players = Object.fromEntries(playerIds(match).map((pid) => {
      const mine = Object.values(pairsOut).filter((p) => p.players.includes(pid));
      const beforeEnd = Object.fromEntries(FORMATION_IDS.map((f) => {
        const n = mine.reduce((a, p) => a + (p.beforeEnd[f].den ?? 0), 0), w = mine.reduce((a, p) => a + (p.beforeEnd[f].num ?? 0), 0);
        return [f, { ...pctStat(w, n, mine.flatMap((p) => p.beforeEnd[f].clips ?? [])), allClips: mine.flatMap((p) => p.beforeEnd[f].allClips ?? []) }];
      }));
      return [pid, { pairs: mine.map((p) => p.id), beforeEnd }];
    }));

    const lineupsOut = [...luAcc.values()].map((lk) => ({
      key: lk.key, sets: lk.sets, teams: lk.teams,
      share: Object.fromEntries(TEAMS.map((t) => [t, shareOf(lk.secs[t]).share])),
      rallies: [...lk.byRally.values()].filter((x) => x.A && x.B),   // rallies with both pairs tracked
    }));
    return { available, settle: s.formation.settle, formations: FORMATIONS, pairs: pairsOut, lineups: lineupsOut, players, atLast };
  },
};
