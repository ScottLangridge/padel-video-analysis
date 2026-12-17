// Return of serve: the first shot after the serve that counted.
import { settings } from "./settings.js";
import { perPlayer, rallies, shotClip, rallyClip, countStat, pctStat, teamPlayers, TEAMS } from "./util.js";

function returnShot(r) {
  const list = r?.shots ?? [];
  let last = -1;
  list.forEach((x, i) => { if (x.type === "serve") last = i; });
  return last >= 0 ? list[last + 1] ?? null : null;
}

export default {
  id: "returns",
  title: "Returns",
  description: "Return of serve per player: returns hit, % in, and points won when that player returned.",
  compute(match, opts) {
    const s = settings(opts);
    const rets = rallies(match).map((r) => ({ r, x: returnShot(r) })).filter((o) => o.x);
    const summarise = (mine) => {
      const known = mine.filter((o) => o.x.outcome && o.x.outcome !== "unknown");
      const ok = known.filter((o) => o.x.outcome === "in" || o.x.outcome === "winner");
      const decided = mine.filter((o) => o.r.winner_team);
      const won = decided.filter((o) => o.r.winner_team === o.x.team);
      return {
        returns: countStat(mine.map((o) => shotClip(match, o.x, s.clip)).filter(Boolean)),
        inPct: pctStat(ok.length, known.length, ok.map((o) => shotClip(match, o.x, s.clip)).filter(Boolean)),
        pointsWon: pctStat(won.length, decided.length, won.map((o) => rallyClip(o.r)).filter(Boolean)),
      };
    };
    const players = perPlayer(match, (pid) => summarise(rets.filter((o) => o.x.player === pid)));
    const tp = teamPlayers(match);
    const teams = Object.fromEntries(TEAMS.map((t) => [t, summarise(rets.filter((o) => tp[t].includes(o.x.player)))]));
    return { players, teams };
  },
};
