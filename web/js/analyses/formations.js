// Team formations with the partners of the moment (rally.teams): for every tracked play
// sample, is each pair both at the net, both back, split or in transition? Time share per
// pair and per line-up, and points won by the formation the pair held when the last shot
// of the point was hit.
import { settings } from "./settings.js";
import { zoneOf } from "../config.js";
import { playerPlaySamples, rallies, rallyById, shotClip, pctStat, ratio, TEAMS, playerIds, hasTracks } from "./util.js";
import { lineups, lineupKey, rallyLineup, pairId } from "./lineups.js";
import { FORMATIONS, FORMATION_IDS, formationOf, formationAt, lastShot, decided } from "./moments.js";

const zeros = () => Object.fromEntries(FORMATION_IDS.map((f) => [f, 0]));
const lists = () => Object.fromEntries(FORMATION_IDS.map((f) => [f, []]));

/** Runs of one formation lasting >= minLen s, as clips. */
function runClips(seq, f, dt, minLen, rally_id, label) {
  const out = [];
  let start = null, prev = null;
  const close = () => { if (start !== null && prev - start + dt >= minLen) out.push({ t0: start - 1, t1: prev + 1, rally_id, label }); start = null; };
  for (const p of seq) {
    if (p.f === f) { if (start === null || p.t - prev > 1.5 * dt) { close(); start = p.t; } prev = p.t; } else close();
  }
  close();
  return out;
}

export default {
  id: "formations",
  title: "Formations",
  description: "Pair formation during play (both at net, split, both back, in transition) with the partners of the moment: time share per pair and per line-up, and points won by the formation held at the last shot of the point.",
  compute(match, opts) {
    const s = settings(opts);
    const zones = s.zones;
    const available = hasTracks(match, s.tracks.group);
    const pairs = new Map();      // pairId -> accumulator
    const pairAcc = (pair) => {
      const id = pairId(pair);
      if (!pairs.has(id)) pairs.set(id, { id, players: [...pair].sort(), secs: zeros(), clips: lists(), won: lists(), lost: lists(), unknownLast: 0 });
      return pairs.get(id);
    };
    const luAcc = new Map(lineups(match).map((lu) => [lu.key, { key: lu.key, sets: lu.sets, teams: lu.teams, secs: { A: zeros(), B: zeros() } }]));

    // --- time share, from tracked play samples
    if (available) {
      const byPlayer = Object.fromEntries(playerIds(match).map((p) => [p, playerPlaySamples(match, p, s)]));
      const rate = Object.values(byPlayer).find(Boolean)?.rate ?? 5;
      const dt = 1 / rate;
      const windowsOf = (p) => new Map((byPlayer[p]?.windows ?? []).map((w) => [`${w.t0}`, w]));
      const wins = Object.fromEntries(playerIds(match).map((p) => [p, windowsOf(p)]));
      const anyP = playerIds(match).find((p) => byPlayer[p]);
      for (const w of byPlayer[anyP]?.windows ?? []) {
        const r = rallyById(match, w.rally_id);
        const lu = rallyLineup(match, r);
        const lk = luAcc.get(lineupKey(lu));
        for (const t of TEAMS) {
          if (lu[t].length !== 2) continue;
          const [wa, wb] = lu[t].map((p) => wins[p]?.get(`${w.t0}`));
          if (!wa || !wb) continue;
          const bt = new Map(wb.samples.map((q) => [Math.round(q.t * 1000), q]));
          const seq = [];
          for (const qa of wa.samples) {
            const qb = bt.get(Math.round(qa.t * 1000));
            if (!qb) continue;
            const f = formationOf(zoneOf(qa.y, zones), zoneOf(qb.y, zones));
            if (!f) continue;
            seq.push({ t: qa.t, f });
          }
          const acc = pairAcc(lu[t]);
          for (const q of seq) { acc.secs[q.f] += dt; if (lk) lk.secs[t][q.f] += dt; }
          for (const f of FORMATION_IDS) {
            acc.clips[f].push(...runClips(seq, f, dt, 1.0, w.rally_id, `${acc.players.join(" & ")}: ${FORMATIONS.find((x) => x.id === f).label}`));
          }
        }
      }
    }

    // --- formation at the last shot of each decided point (serves excluded: aces, double faults)
    const atLast = [];
    for (const r of rallies(match)) {
      if (!decided(r)) continue;
      const last = lastShot(r);
      const lu = rallyLineup(match, r);
      const row = { rally_id: r.id, t: last?.t ?? null, winner_team: r.winner_team, A: null, B: null, pairs: { A: pairId(lu.A), B: pairId(lu.B) } };
      if (!last || last.type === "serve") { atLast.push(row); continue; }
      const clip = shotClip(match, last, { pre: 3.5, post: 1.5 }, `Rally ${r.index ?? r.id}: last shot`);
      for (const t of TEAMS) {
        if (lu[t].length !== 2) continue;
        const acc = pairAcc(lu[t]);
        const f = available ? formationAt(match, r, t, last.t, zones) : null;
        row[t] = f;
        if (!f) { acc.unknownLast++; continue; }
        if (clip) (r.winner_team === t ? acc.won : acc.lost)[f].push(clip);
      }
      atLast.push(row);
    }

    const summarise = (acc) => {
      const total = FORMATION_IDS.reduce((a, f) => a + acc.secs[f], 0);
      const share = Object.fromEntries(FORMATION_IDS.map((f) => [f, { v: ratio(acc.secs[f], total), num: acc.secs[f], den: total, clips: acc.clips[f] }]));
      const lastShotStats = Object.fromEntries(FORMATION_IDS.map((f) => {
        const w = acc.won[f].length, n = w + acc.lost[f].length;
        return [f, { ...pctStat(w, n, acc.won[f]), allClips: [...acc.won[f], ...acc.lost[f]].sort((a, b) => a.t0 - b.t0) }];
      }));
      return { id: acc.id, players: acc.players, time: { v: total || null }, share, lastShot: lastShotStats, unknownLast: acc.unknownLast };
    };
    const pairsOut = Object.fromEntries([...pairs.values()].map((a) => [a.id, summarise(a)]));

    // Per player: the formation of their team at the last shot, over every partner they had.
    const players = Object.fromEntries(playerIds(match).map((pid) => {
      const mine = Object.values(pairsOut).filter((p) => p.players.includes(pid));
      const lastShotStats = Object.fromEntries(FORMATION_IDS.map((f) => {
        const n = mine.reduce((a, p) => a + (p.lastShot[f].den ?? 0), 0), w = mine.reduce((a, p) => a + (p.lastShot[f].num ?? 0), 0);
        return [f, { ...pctStat(w, n, mine.flatMap((p) => p.lastShot[f].clips ?? [])), allClips: mine.flatMap((p) => p.lastShot[f].allClips ?? []) }];
      }));
      return [pid, { pairs: mine.map((p) => p.id), lastShot: lastShotStats }];
    }));

    const lineupsOut = [...luAcc.values()].map((lk) => ({
      key: lk.key, sets: lk.sets, teams: lk.teams,
      share: Object.fromEntries(TEAMS.map((t) => {
        const total = FORMATION_IDS.reduce((a, f) => a + lk.secs[t][f], 0);
        return [t, Object.fromEntries(FORMATION_IDS.map((f) => [f, { v: ratio(lk.secs[t][f], total), num: lk.secs[t][f], den: total }]))];
      })),
    }));
    return { available, formations: FORMATIONS, pairs: pairsOut, lineups: lineupsOut, players, atLast };
  },
};
