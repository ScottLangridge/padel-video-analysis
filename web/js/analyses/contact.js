// Where each player hits from: contact positions by depth zone, and volleys at the net.
import { settings } from "./settings.js";
import { zoneOf } from "../config.js";
import { perPlayer, shots, shotClip, pctStat, teamPlayers, TEAMS } from "./util.js";

export default {
  id: "contact",
  title: "Hitting zones",
  description: "Share of each player's rally shots hit from the net zone, no-man's land and the back (contact position), from hit events.",
  compute(match, opts) {
    const s = settings(opts);
    const located = shots(match).filter((x) => x.type !== "serve" && Array.isArray(x.contact_court) && Number.isFinite(x.contact_court[1]));
    const summarise = (mine) => Object.fromEntries(s.zones.map((z) => {
      const m = mine.filter((x) => zoneOf(x.contact_court, s.zones) === z.id);
      return [z.id, pctStat(m.length, mine.length, m.map((x) => shotClip(match, x, s.clip)).filter(Boolean))];
    }));
    const players = perPlayer(match, (pid) => ({ zones: summarise(located.filter((x) => x.player === pid)) }));
    const tp = teamPlayers(match);
    const teams = Object.fromEntries(TEAMS.map((t) => [t, { zones: summarise(located.filter((x) => tp[t].includes(x.player))) }]));
    return { zones: s.zones.map((z) => ({ id: z.id, label: z.label })), players, teams };
  },
};
