// Partner coordination, per pair of the moment (rally.teams, so rotating partners count with
// the right partner): lateral spacing, "moving together" (correlation of the partners'
// sideways and forward/back movement over 1 s steps, and how often a real move up or back
// by one partner, >= 1 m in 1 s, is matched by the other moving the same way >= 0.5 m), how often the pair leaves a big
// middle gap (lateral distance >= gapMin), points won with the gap open or closed when
// the point-ending shot was hit, and winners the opponents hit through the middle lane.
import { settings } from "./settings.js";
import { rallies, isNum, mean, median, pctStat, countStat, rallyClip, playerIds, lastShot, endingShot, decided, hasTracks } from "./util.js";
import { rallyLineup, pairId } from "./lineups.js";
import { positionAt, pairRows } from "./common/formation.js";
import { runClips } from "./common/clips.js";
import placement from "./placement.js";

/** Pearson correlation of paired numbers, or null (fewer than 10 pairs or no variance). */
export function correlation(a, b) {
  const n = Math.min(a.length, b.length);
  if (n < 10) return null;
  let sa = 0, sb = 0;
  for (let i = 0; i < n; i++) { sa += a[i]; sb += b[i]; }
  const ma = sa / n, mb = sb / n;
  let cov = 0, va = 0, vb = 0;
  for (let i = 0; i < n; i++) { const da = a[i] - ma, db = b[i] - mb; cov += da * db; va += da * da; vb += db * db; }
  return va > 0 && vb > 0 ? cov / Math.sqrt(va * vb) : null;
}

/** At most one event per 4 s (overlapping steps of one move collapse to one clip), max 40. */
function thin(events) {
  const out = [];
  for (const e of events) if (!out.length || e.t - out[out.length - 1].t >= 4 || e.rally_id !== out[out.length - 1].rally_id) out.push(e);
  return out.slice(0, 40);
}

export default {
  id: "coordination",
  title: "Partner coordination",
  needs: ["placement"],
  description: "Per pair: lateral spacing, moving together (correlation of the partners' sideways and forward/back movement over 1 s, and how often one partner's move up or back is followed by the other), share of play with a big middle gap (lateral distance >= 6 m), points won with that gap open or closed at the point-ending shot, and opponents' winners through the middle lane.",
  compute(match, opts, ctx) {
    const s = settings(opts);
    const c = { gapMin: 6.0, lag: 5, minRun: 1.0, moveMin: 1.0, followMin: 0.5, ...(s.coordination ?? {}) };
    const laneEdge = s.court.width / 6;
    const acc = new Map();   // pair id -> accumulator
    const get = (pair) => {
      const id = pairId(pair);
      if (!acc.has(id)) acc.set(id, { id, players: [...pair].sort(), lat: [], gap: 0, n: 0, dxa: [], dxb: [], dya: [], dyb: [], moves: 0, follows: 0, apart: [], gapClips: [], rallies: new Set() });
      return acc.get(id);
    };

    // --- tracks: joined partner samples per play window (common/formation.js pairRows), both
    // partners in the same half
    const available = hasTracks(match, s.tracks.group);
    let rate = 5;
    for (const e of available ? pairRows(match, s) : []) {
      rate = e.rate;
      const rows = e.rows.filter((q) => Math.sign(q.a.y) === Math.sign(q.b.y)).map((q) => ({ t: q.t, a: q.a, b: q.b, lat: Math.abs(q.a.x - q.b.x) }));
      if (!rows.length) continue;
      const pair = e.pair, A = get(pair);
      const r = match.index?.rallies?.get?.(e.rally_id);
      A.rallies.add(e.rally_id);
      for (const q of rows) { A.n++; A.lat.push(q.lat); if (q.lat >= c.gapMin) A.gap++; }
      // Movement over `lag` samples, only across contiguous samples (no gap) and no tracking jumps.
      const step = c.lag / rate;
      for (let i = c.lag; i < rows.length; i++) {
        const p = rows[i - c.lag], q = rows[i];
        if (Math.abs(q.t - p.t - step) > 0.5 / rate) continue;
        const dxa = q.a.x - p.a.x, dxb = q.b.x - p.b.x, dya = q.a.y - p.a.y, dyb = q.b.y - p.b.y;
        if (Math.hypot(dxa, dya) / step > s.tracks.maxSpeed || Math.hypot(dxb, dyb) / step > s.tracks.maxSpeed) continue;
        A.dxa.push(dxa); A.dxb.push(dxb); A.dya.push(dya); A.dyb.push(dyb);
        // A move up or back by the pair (once per step, by the partner who moved more): did the other follow?
        const [m1, m2] = Math.abs(dya) >= Math.abs(dyb) ? [dya, dyb] : [dyb, dya];
        if (Math.abs(m1) >= c.moveMin) {
          A.moves++;
          if (Math.sign(m2) === Math.sign(m1) && Math.abs(m2) >= c.followMin) A.follows++;
          else if (A.apart.length < 400) A.apart.push({ t: q.t, rally_id: e.rally_id });
        }
      }
      A.gapClips.push(...runClips(rows, (q) => q.lat >= c.gapMin, { dt: 1 / rate, minLen: c.minRun, rally_id: e.rally_id,
        label: `${pair.join("+")}: middle gap (rally ${r?.index ?? "?"})` }));
    }

    // --- points: gap at the point-ending shot, and winners against through the middle
    const P = ctx?.deps?.placement ?? placement.compute(match, opts);
    const landing = new Map(P.bounces.map((b) => [b.shot_id, b]));
    const pts = new Map();   // pair id -> { open: {won, n, clips}, closed, wa: winners against located, wm: through the middle }
    const getP = (pair) => {
      const id = pairId(pair);
      if (!pts.has(id)) pts.set(id, { open: [], closed: [], against: [], middle: [] });
      return pts.get(id);
    };
    for (const r of rallies(match)) {
      if (!decided(r)) continue;
      const lu = rallyLineup(match, r);
      const last = lastShot(r);
      for (const t of ["A", "B"]) {
        const pair = lu[t];
        if (pair.length !== 2) continue;
        const rec = getP(pair), won = r.winner_team === t, clip = rallyClip(r);
        if (last && isNum(last.t) && available) {
          const [a, b] = pair.map((p) => positionAt(match, p, last.t));
          if (a && b && Math.sign(a.y) === Math.sign(b.y)) (Math.abs(a.x - b.x) >= c.gapMin ? rec.open : rec.closed).push({ won, clip });
        }
        // Winner hit by the other pair: where did it land in our half?
        if (!won && r.end_reason === "winner" && r.last_hitter && !pair.includes(r.last_hitter)) {
          const shot = endingShot(r);   // a rally shot: aces are serve stats
          const L = shot && landing.get(shot.id);
          if (L?.norm && L.norm[1] > 0) {
            rec.against.push(clip);
            if (Math.abs(L.norm[0]) <= laneEdge) rec.middle.push(clip);
          }
        }
      }
    }

    const pairs = {};
    for (const id of new Set([...acc.keys(), ...pts.keys()])) {
      const A = acc.get(id), Q = pts.get(id) ?? { open: [], closed: [], against: [], middle: [] };
      const players = A?.players ?? id.split("+");
      const wonOf = (l) => pctStat(l.filter((e) => e.won).length, l.length, l.map((e) => e.clip).filter(Boolean));
      pairs[id] = {
        id, players,
        rallies: { v: A ? A.rallies.size : 0 },
        time: { v: A ? A.n / rate : null },
        lateral: { v: A ? mean(A.lat) : null }, lateralMedian: { v: A ? median(A.lat) : null },
        gapShare: A?.n ? { v: A.gap / A.n, num: A.gap / rate, den: A.n / rate, clips: A.gapClips } : { v: null },
        gapRuns: countStat(A?.gapClips ?? []),
        gapRallies: A ? pctStat(new Set(A.gapClips.map((g) => g.rally_id)).size, A.rallies.size, A.gapClips) : { v: null },
        corrX: { v: A ? correlation(A.dxa, A.dxb) : null, n: A?.dxa.length ?? 0 },
        corrY: { v: A ? correlation(A.dya, A.dyb) : null, n: A?.dya.length ?? 0 },
        // Steps overlap (one per sample), so k/n counts sample steps, not independent moves:
        // divide by the lag for a conservative sample size (what the insight rules use).
        depthSync: A?.moves ? { v: A.follows / A.moves, num: A.follows, den: A.moves, moves: Math.round(A.moves / c.lag),
          clips: thin(A.apart).map((e) => ({ t0: Math.max(0, e.t - 2.5), t1: e.t + 1, rally_id: e.rally_id, label: `${players.join("+")}: moved apart` })) } : { v: null },
        gapOpenWon: wonOf(Q.open), gapClosedWon: wonOf(Q.closed),
        middleWinnersAgainst: pctStat(Q.middle.length, Q.against.length, Q.middle.filter(Boolean)),
      };
    }
    const players = Object.fromEntries(playerIds(match).map((p) => [p, { pairs: Object.keys(pairs).filter((id) => pairs[id].players.includes(p)) }]));
    return { available, gapMin: c.gapMin, laneEdge, pairs, players };
  },
};
