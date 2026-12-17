// Net-gaining after lobs: after each lob (shot type "lob", or any rally shot whose ball
// track rises above `netGain.lobHeight`), did the lobbing pair get both players into the
// net zone within `netGain.window` seconds, and how long did it take? Per player (the
// lobber) and per pair (the partners of the moment).
import { settings } from "./settings.js";
import { zoneOf } from "../config.js";
import { upperBound } from "../model.js";
import { shots, rallyById, shotClip, countStat, pctStat, mean, isNum, playerIds, hasTracks, decided } from "./util.js";
import { pairId } from "./lineups.js";
import { nextShot, typeConfidence } from "./moments.js";
import { positionAt, formationAt } from "./common/formation.js";
import { rallyPair } from "./common/teams.js";

// window: seconds after the lob; advance: metres the lobber must move toward the net to count
// as following the lob in (the lobbers' median start is ~8 m from the net, so "reaching the net
// zone" in 2.5 s almost never happens and would not separate players).
const DEF = { window: 2.5, step: 0.2, advance: 2.0, lobHeight: 4.0, flightMax: 1.6, excludeTypes: ["serve", "smash"] };

/** Highest ball z between t0 and t1 from the ball track, or null when it has no height there. */
function maxBallZ(match, t0, t1) {
  const g = match?.tracks?.ball;
  if (!g?.spans?.length || !(t1 >= t0)) return null;
  let best = null;
  for (let k = Math.max(0, upperBound(g.spans, t0, (q) => q.t0) - 1); k < g.spans.length; k++) {
    const sp = g.spans[k];
    if (sp.t0 > t1) break;
    const Z = sp.data.ball?.z;
    if (!Z || sp.t1 < t0) continue;
    const i0 = Math.max(0, Math.ceil((t0 - sp.t0) * g.rate_hz)), i1 = Math.min(sp.n - 1, Math.floor((t1 - sp.t0) * g.rate_hz));
    for (let i = i0; i <= i1; i++) { const z = Z[i]; if (z === z && (best === null || z > best)) best = z; }
  }
  return best;
}

export default {
  id: "net-gaining",
  title: "Net-gaining after lobs",
  description: "After each lob whose rally lasts the whole window: did the lobber follow it in (moved 2 m or more toward the net within 2.5 s), did the lobbing pair get both players into the net zone, how long it took, and who won the point.",
  compute(match, opts) {
    const s = settings(opts);
    const ng = { ...DEF, ...(s.netGain ?? {}) };
    const zones = s.zones;
    const tracked = hasTracks(match, s.tracks.group);
    const lobs = [];
    for (const x of shots(match)) {
      if (!isNum(x.t) || !x.team || ng.excludeTypes.includes(x.type)) continue;
      let source = x.type === "lob" ? "type" : null;
      if (!source) {
        const nx = nextShot(match, x);
        const z = maxBallZ(match, x.t + 0.1, Math.min(x.t + ng.flightMax, isNum(nx?.t) ? nx.t - 0.1 : Infinity));
        if (isNum(z) && z >= ng.lobHeight) source = "ball";
      }
      if (!source) continue;
      const r = rallyById(match, x.rally_id);
      const pair = rallyPair(match, r, x.team);
      const opp = rallyPair(match, r, x.team === "A" ? "B" : "A");
      const e = {
        shot_id: x.id, rally_id: x.rally_id, t: x.t, player: x.player ?? null, team: x.team, pair: pairId(pair),
        source, typeConf: source === "type" ? typeConfidence(x) : null,
        start: tracked ? formationAt(match, r, x.team, x.t, zones) : null,
        oppAtNet: null, reached: null, timeToNet: null, lobberUp: null, advance: null, endsInWindow: null,
        pointWon: decided(r) ? r.winner_team === x.team : null,
        clip: shotClip(match, x, { pre: 1.5, post: 0 }, `${x.player ?? "?"} lob (rally ${r?.index ?? "?"})`),
      };
      if (e.clip) e.clip.t1 = Math.max(e.clip.t1, x.t + ng.window + 1);
      if (tracked && opp.length === 2) {
        const o = opp.map((p) => positionAt(match, p, x.t));
        if (o.every(Boolean)) e.oppAtNet = o.some((q) => zoneOf(q.y, zones) === "net");
      }
      // Lobs whose rally ends inside the window say nothing about following in: skipped (null).
      const fullWindow = !(r && isNum(r.end_t)) || r.end_t >= x.t + ng.window;
      e.endsInWindow = !fullWindow;
      const me = tracked && x.player ? positionAt(match, x.player, x.t) : null;
      if (me && fullWindow && zoneOf(me.y, zones) !== "net") {
        // Followed = the lobber moved at least `advance` m closer to the net within the window.
        let best = 0;
        for (let t = x.t + ng.step; t <= x.t + ng.window + 1e-9; t += ng.step) {
          const q = positionAt(match, x.player, t);
          if (q) best = Math.max(best, Math.abs(me.y) - Math.abs(q.y));
        }
        e.advance = best;
        e.lobberUp = best >= ng.advance;
      }
      if (fullWindow && e.start && e.start !== "bothNet" && pair.length === 2) {
        e.reached = false;
        for (let t = x.t + ng.step; t <= x.t + ng.window + 1e-9; t += ng.step) {
          if (formationAt(match, r, x.team, t, zones) === "bothNet") { e.reached = true; e.timeToNet = t - x.t; break; }
        }
      }
      lobs.push(e);
    }

    const summarise = (mine) => {
      const att = mine.filter((e) => e.reached !== null);           // lobbing pair not already at the net, tracked
      const won = att.filter((e) => e.reached);
      const dec = mine.filter((e) => e.pointWon !== null), pw = dec.filter((e) => e.pointWon);
      const wonPts = won.filter((e) => e.pointWon !== null), wonPtsW = wonPts.filter((e) => e.pointWon);
      const lost = att.filter((e) => !e.reached && e.pointWon !== null), lostW = lost.filter((e) => e.pointWon);
      const c = (l) => l.map((e) => e.clip).filter(Boolean);
      const confs = mine.map((e) => e.typeConf).filter(isNum);
      const fol = mine.filter((e) => e.lobberUp !== null), up = fol.filter((e) => e.lobberUp);
      return {
        lobs: countStat(c(mine)),
        attempts: countStat(c(att)),
        netWon: pctStat(won.length, att.length, c(won)),
        netMissed: countStat(c(att.filter((e) => !e.reached))),
        followed: pctStat(up.length, fol.length, c(up)),
        notFollowed: countStat(c(fol.filter((e) => !e.lobberUp))),
        timeToNet: { v: mean(won.map((e) => e.timeToNet)) },
        advance: { v: mean(fol.map((e) => e.advance)), n: fol.length },
        endedInWindow: { v: mine.filter((e) => e.endsInWindow).length },
        pointWon: pctStat(pw.length, dec.length, c(pw)),
        pointWonAfterNet: pctStat(wonPtsW.length, wonPts.length, c(wonPts)),
        pointWonNoNet: pctStat(lostW.length, lost.length, c(lost)),
        typeConf: { v: confs.length ? mean(confs) : null },
        fromBall: { v: mine.filter((e) => e.source === "ball").length },
      };
    };
    const players = Object.fromEntries(playerIds(match).map((p) => [p, summarise(lobs.filter((e) => e.player === p))]));
    const pairIds = [...new Set(lobs.map((e) => e.pair).filter(Boolean))];
    const pairs = Object.fromEntries(pairIds.map((id) => [id, { id, players: id.split("+"), ...summarise(lobs.filter((e) => e.pair === id)) }]));
    return { available: tracked, window: ng.window, advance: ng.advance, lobs, players, pairs, all: summarise(lobs) };
  },
};
