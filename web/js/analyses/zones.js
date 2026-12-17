// Court-zone time per player (net / no-man's land / back), from player tracks during play.
// Zone boundaries come from config.js ZONES, so changing them there changes this stat.
import { settings } from "./settings.js";
import { zoneOf } from "../config.js";
import { perPlayer, playerPlaySamples, teamPlayers, TEAMS, ratio, hasTracks } from "./util.js";

export default {
  id: "zones",
  title: "Court-zone time",
  description: "Seconds and share of play time each player spent in each depth zone (distance from the net), from tracks at their native rate, play segments only.",
  compute(match, opts) {
    const s = settings(opts);
    const zones = s.zones.map((z) => ({ id: z.id, label: z.label }));
    const available = hasTracks(match, s.tracks.group);
    const empty = () => Object.fromEntries(zones.map((z) => [z.id, { v: null }]));
    const players = perPlayer(match, (pid) => {
      const data = playerPlaySamples(match, pid, s);
      if (!data) return { tracked: { v: null }, seconds: empty(), share: empty() };
      const dt = 1 / data.rate;
      const secs = Object.fromEntries(zones.map((z) => [z.id, 0]));
      let n = 0;
      for (const w of data.windows) for (const p of w.samples) {
        const z = zoneOf(p.y, s.zones);
        if (z in secs) { secs[z] += dt; n++; }
      }
      const total = n * dt;
      return {
        tracked: { v: n ? total : null },
        seconds: Object.fromEntries(zones.map((z) => [z.id, { v: n ? secs[z.id] : null }])),
        share: Object.fromEntries(zones.map((z) => [z.id, { v: ratio(secs[z.id], total), num: secs[z.id], den: total }])),
      };
    });
    const tp = teamPlayers(match);
    const teams = Object.fromEntries(TEAMS.map((t) => {
      const ps = tp[t].map((p) => players[p]).filter((p) => p.tracked.v !== null);
      const total = ps.reduce((a, p) => a + p.tracked.v, 0);
      return [t, {
        tracked: { v: ps.length ? total : null },
        seconds: Object.fromEntries(zones.map((z) => [z.id, { v: ps.length ? ps.reduce((a, p) => a + p.seconds[z.id].v, 0) : null }])),
        share: Object.fromEntries(zones.map((z) => {
          const n = ps.reduce((a, p) => a + p.seconds[z.id].v, 0);
          return [z.id, { v: ratio(n, total), num: n, den: total }];
        })),
      }];
    }));
    return { available, zones, players, teams };
  },
};
