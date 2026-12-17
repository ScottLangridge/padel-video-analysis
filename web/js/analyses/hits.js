// Hits per player and shot-type breakdown.
import { settings } from "./settings.js";
import { perPlayer, shots, shotClip, countStat, teamPlayers, mergeCount, TEAMS, ratio } from "./util.js";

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
    // Share of the team's hits taken by each player (who carries the rally).
    for (const [t, ids] of Object.entries(tp)) {
      for (const p of ids) players[p].teamShare = { v: ratio(players[p].hits.v, teams[t].hits.v), num: players[p].hits.v, den: teams[t].hits.v };
    }
    return { types, players, teams, total, unattributed };
  },
};
