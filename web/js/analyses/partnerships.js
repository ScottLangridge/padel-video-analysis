// Partnerships: the points each pairing won (partners can rotate between sets, so a pair is
// a pair of people, not a team letter). The line-ups themselves come from lineups.js.
import { rallies, rallyClip, pctStat, countStat, TEAMS, playerIds, decided } from "./util.js";
import { isTentative } from "../confidence.js";
import { rallyLineup, pairId, setOf, rotates } from "./lineups.js";

export default {
  id: "partnerships",
  title: "Partnerships",
  description: "Points won by each pairing (partners can rotate between sets): rallies played, decided, won, on serve and on return, and how many of its results are low confidence.",
  compute(match) {
    const pairs = new Map();
    const order = [];
    for (const r of rallies(match)) {
      const lu = rallyLineup(match, r);
      for (const t of TEAMS) {
        const id = pairId(lu[t]);
        if (!lu[t].length) continue;
        let p = pairs.get(id);
        if (!p) {
          pairs.set(id, (p = { id, players: lu[t], sets: [], played: [], won: [], lost: [], unknown: [], lets: [],
                               serve: { won: [], n: 0 }, ret: { won: [], n: 0 }, tentative: [], opponents: new Set() }));
          order.push(id);
        }
        const opp = pairId(lu[t === "A" ? "B" : "A"]);
        if (opp) p.opponents.add(opp);
        const s = setOf(r);
        if (s != null && !p.sets.includes(s)) p.sets.push(s);
        const clip = rallyClip(r);
        if (!clip) continue;
        p.played.push(clip);
        if (r.end_reason === "let" && !r.winner_team) { p.lets.push(clip); continue; }
        if (!TEAMS.includes(r.winner_team)) { p.unknown.push(clip); continue; }
        const won = r.winner_team === t;
        (won ? p.won : p.lost).push(clip);
        if (isTentative(r)) p.tentative.push(clip);
        // On serve / on return by the rally's serving team: the definition serves.js and
        // returns.js use for pairs too (common/teams.js servingTeam / receivingTeam).
        if (r.serving_team === t) { p.serve.n++; if (won) p.serve.won.push(clip); }
        else if (TEAMS.includes(r.serving_team)) { p.ret.n++; if (won) p.ret.won.push(clip); }
      }
    }
    // Without any decided result (no winners in the data) won / lost are n/a, not 0.
    const anyDecided = rallies(match).some(decided);
    const list = order.map((id) => {
      const p = pairs.get(id);
      const decided = p.won.length + p.lost.length;
      return {
        id, players: p.players, sets: p.sets.sort((a, b) => a - b), opponents: [...p.opponents],
        played: countStat(p.played), won: countStat(p.won, anyDecided), lost: countStat(p.lost, anyDecided),
        unknown: countStat(p.unknown), lets: countStat(p.lets),
        winPct: pctStat(p.won.length, decided, p.won),
        servePts: pctStat(p.serve.won.length, p.serve.n, p.serve.won),
        returnPts: pctStat(p.ret.won.length, p.ret.n, p.ret.won),
        tentative: countStat(p.tentative),
      };
    });
    return { pairs: list, rotates: rotates(match), players: playerIds(match) };
  },
};
