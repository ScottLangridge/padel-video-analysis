// Hits per player and shot-type breakdown.
import { settings } from "./settings.js";
import { perPlayer, shots, shotClip, countStat, teamPlayers, mergeCount, TEAMS, ratio, rallyById, teamOf } from "./util.js";
import { rallyTeamOf } from "../model.js";

const TYPE_ORDER = ["serve", "forehand", "backhand", "volley", "smash", "bandeja", "vibora", "lob", "other", "unknown"];

export default {
  id: "hits",
  title: "Hits and shot types",
  description: "Racket contacts per player (serves included) and how they split by shot type.",
  compute(match, opts) {
    const s = settings(opts);
    const all = shots(match);
    const seen = new Set(all.map((x) => x.type ?? "unknown"));
    const types = [...TYPE_ORDER.filter((t) => seen.has(t)), ...[...seen].filter((t) => !TYPE_ORDER.includes(t))];
    const clip = (x) => shotClip(match, x, s.clip);

    const players = perPlayer(match, (pid) => {
      const mine = all.filter((x) => x.player === pid);
      const byType = Object.fromEntries(types.map((t) => [t, countStat(mine.filter((x) => (x.type ?? "unknown") === t).map(clip).filter(Boolean))]));
      return { hits: countStat(mine.map(clip).filter(Boolean)), byType };
    });
    const tp = teamPlayers(match);
    const teams = Object.fromEntries(TEAMS.map((t) => {
      const ps = tp[t].map((p) => players[p]);
      return [t, {
        hits: mergeCount(...ps.map((p) => p.hits)),
        byType: Object.fromEntries(types.map((ty) => [ty, mergeCount(...ps.map((p) => p.byType[ty]))])),
      }];
    }));
    const total = all.length;
    const unattributed = all.filter((x) => !x.player || !players[x.player]).length;
    // Share of the team's hits taken by each player (who carries the rally). The team is the
    // player's pair in each rally (partners may rotate), so the denominator counts only the
    // hits of whoever was their partner at the time.
    for (const p of Object.keys(players)) {
      const own = teamOf(match, p);
      const den = all.filter((x) => x.team && x.team === rallyTeamOf(rallyById(match, x.rally_id), p, own)).length;
      players[p].teamShare = { v: ratio(players[p].hits.v, den), num: players[p].hits.v, den };
    }
    return { types, players, teams, total, unattributed };
  },
};
