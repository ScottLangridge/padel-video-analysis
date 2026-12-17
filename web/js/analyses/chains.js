// Shot-outcome chains: per player and shot type, what happened next. Did the hitter's pair
// win the point, did this shot end it (winner / error), and what did the opponents' reply
// do (an error that ended the point, a winner against us, or the ball kept in play)?
import { settings } from "./settings.js";
import { shots, rallyById, shotClip, countStat, pctStat, mean, isNum, playerIds, ERROR_END_REASONS, decided, endingShot } from "./util.js";
import { nextShot, typeConfidence } from "./moments.js";

export const CHAIN_TYPES = ["serve", "forehand", "backhand", "volley", "smash", "bandeja", "vibora", "lob", "other", "unknown"];

/** How the point went after one shot: { ended: "winner"|"error"|null, reply: "error"|"winner"|"in"|null } */
export function chainOf(match, x) {
  const r = rallyById(match, x.rally_id);
  const nx = nextShot(match, x);
  const errEnd = ERROR_END_REASONS.includes(r?.end_reason);
  // The point-ending rally shot is the last hitter's last shot (a hand-set last hitter wins
  // over the last shot in the data); shots after it in the data are not part of the ending.
  const end = r ? endingShot(r) : null;
  if (end) {
    if (x === end) return { ended: r.end_reason === "winner" ? "winner" : errEnd ? "error" : null, reply: null };
    if (nx === end) return { ended: null, reply: r.end_reason === "winner" ? "winner" : errEnd ? "error" : "in" };
    if (isNum(x.t) && isNum(end.t) && x.t > end.t) return { ended: null, reply: null };
  }
  if (!nx) {
    if (end || (r?.last_hitter && r.last_hitter !== x.player)) return { ended: null, reply: null };
    return { ended: r?.end_reason === "winner" ? "winner" : errEnd || r?.end_reason === "double_fault" ? "error" : null, reply: null };
  }
  if (x.type === "serve" && (x.fault || x.let)) return { ended: null, reply: null, skip: true };
  const nnx = nextShot(match, nx);
  if (!end && !nnx && r?.last_hitter === nx.player) {
    return { ended: null, reply: r.end_reason === "winner" ? "winner" : errEnd ? "error" : "in" };
  }
  return { ended: null, reply: "in" };
}

export default {
  id: "chains",
  title: "Shot-outcome chains",
  description: "Per player and shot type: points won by the hitter's pair, shots that ended the point (winner / error), and the opponents' reply (error, winner against, kept in play).",
  compute(match, opts) {
    const s = settings(opts);
    const rows = [];
    for (const x of shots(match)) {
      if (!x.player || !isNum(x.t)) continue;
      const r = rallyById(match, x.rally_id);
      const ch = chainOf(match, x);
      if (ch.skip) continue;
      rows.push({ x, type: x.type ?? "unknown", player: x.player, won: decided(r) ? r.winner_team === x.team : null, ...ch,
                  conf: typeConfidence(x), clip: shotClip(match, x, s.clip) });
    }
    const summarise = (mine) => {
      const c = (l) => l.map((e) => e.clip).filter(Boolean);
      const dec = mine.filter((e) => e.won !== null), won = dec.filter((e) => e.won);
      const replied = mine.filter((e) => e.reply);
      const by = (f) => mine.filter(f);
      const winners = by((e) => e.ended === "winner"), errors = by((e) => e.ended === "error");
      const oppErr = replied.filter((e) => e.reply === "error"), oppWin = replied.filter((e) => e.reply === "winner");
      const confs = mine.map((e) => e.conf).filter(isNum);
      return {
        n: countStat(c(mine)),
        pointWon: pctStat(won.length, dec.length, c(won)),
        pointLost: pctStat(dec.length - won.length, dec.length, c(dec.filter((e) => !e.won))),
        winner: pctStat(winners.length, mine.length, c(winners)),
        error: pctStat(errors.length, mine.length, c(errors)),
        oppError: pctStat(oppErr.length, replied.length, c(oppErr)),
        oppWinner: pctStat(oppWin.length, replied.length, c(oppWin)),
        typeConf: { v: confs.length ? mean(confs) : null },
      };
    };
    const players = Object.fromEntries(playerIds(match).map((p) => {
      const mine = rows.filter((e) => e.player === p);
      const types = Object.fromEntries(CHAIN_TYPES.filter((t) => mine.some((e) => e.type === t)).map((t) => [t, summarise(mine.filter((e) => e.type === t))]));
      return [p, { all: summarise(mine), rally: summarise(mine.filter((e) => e.type !== "serve")), types }];
    }));
    const types = Object.fromEntries(CHAIN_TYPES.filter((t) => rows.some((e) => e.type === t)).map((t) => [t, summarise(rows.filter((e) => e.type === t))]));
    return { players, types, all: summarise(rows.filter((e) => e.type !== "serve")) };
  },
};
