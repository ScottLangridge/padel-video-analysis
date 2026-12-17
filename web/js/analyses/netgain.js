// Net-gaining after lobs: after each lob (shot type "lob", or any rally shot whose ball
// track rises above `netGain.lobHeight`), did the lobbing pair get both players into the
// net zone within `netGain.window` seconds, and how long did it take? Per player (the
// lobber) and per pair (the partners of the moment).
import { settings } from "./settings.js";
import { zoneOf } from "../config.js";
import { sampleTrack } from "../model.js";
import { shots, rallyById, shotClip, countStat, pctStat, mean, isNum, playerIds, hasTracks } from "./util.js";
import { pairId } from "./lineups.js";
import { rallyPair, positionAt, formationAt, nextShot, typeConfidence, decided } from "./moments.js";

const DEF = { window: 2.5, step: 0.2, lobHeight: 4.0, flightMax: 1.6, excludeTypes: ["serve", "smash"] };

/** Highest ball z between t0 and t1 from the ball track, or null when it has no height there. */
function maxBallZ(match, t0, t1, step = 0.04) {
  if (!match?.tracks?.ball) return null;
  let best = null;
  for (let t = t0; t <= t1; t += step) {
    let smp = null;
    try { smp = sampleTrack(match, "ball", "ball", t, { interpolate: false }); } catch { return best; }
    if (smp && isNum(smp.z)) best = best === null ? smp.z : Math.max(best, smp.z);
  }
  return best;
}

export default {
  id: "net-gaining",
  title: "Net-gaining after lobs",
  description: "After each lob, did the lobbing pair reach the net (both players in the net zone) within a few seconds, did the lobber follow the lob in, how long it took, and who won the point.",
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
        oppAtNet: null, reached: null, timeToNet: null, lobberUp: null,
        pointWon: decided(r) ? r.winner_team === x.team : null,
        clip: shotClip(match, x, { pre: 1.5, post: 0 }, `${x.player ?? "?"} lob (rally ${r?.index ?? "?"})`),
      };
      if (e.clip) e.clip.t1 = Math.max(e.clip.t1, x.t + ng.window + 1);
      if (tracked && opp.length === 2) {
        const o = opp.map((p) => positionAt(match, p, x.t));
        if (o.every(Boolean)) e.oppAtNet = o.some((q) => zoneOf(q.y, zones) === "net");
      }
      const me = tracked && x.player ? positionAt(match, x.player, x.t) : null;
      if (me && zoneOf(me.y, zones) !== "net") {
        e.lobberUp = false;
        for (let t = x.t + ng.step; t <= x.t + ng.window + 1e-9; t += ng.step) {
          if (r && isNum(r.end_t) && t > r.end_t) break;
          const q = positionAt(match, x.player, t);
          if (q && zoneOf(q.y, zones) === "net") { e.lobberUp = true; break; }
        }
      }
      if (e.start && e.start !== "bothNet" && pair.length === 2) {
        e.reached = false;
        for (let t = x.t + ng.step; t <= x.t + ng.window + 1e-9; t += ng.step) {
          if (r && isNum(r.end_t) && t > r.end_t) break;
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
    return { available: tracked, window: ng.window, lobs, players, pairs, all: summarise(lobs) };
  },
};
