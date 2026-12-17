// Distance covered and average court position per player, from tracks during play.
import { settings } from "./settings.js";
import { courtHalf } from "../config.js";
import { perPlayer, playerPlaySamples, teamPlayers, TEAMS, ratio, mean, isNum, dist, hasTracks } from "./util.js";

export default {
  id: "movement",
  title: "Distance and average position",
  description: "Metres run during play (tracking jumps and gaps ignored), distance per rally and per minute, and average position: depth from the net and lateral offset in the player's own view (+ = right).",
  compute(match, opts) {
    const s = settings(opts);
    const { maxSpeed, maxGap } = s.tracks;
    const players = perPlayer(match, (pid) => {
      const data = playerPlaySamples(match, pid, s);
      const na = { distance: { v: null }, perRally: { v: null }, perMinute: { v: null },
                   depth: { v: null }, lateral: { v: null }, avgNear: null, rallies: [] };
      if (!data) return na;
      let total = 0, secs = 0, nWin = 0;
      const depths = [], laterals = [], nx = [], ny = [], perR = [];
      for (const w of data.windows) {
        let d = 0;
        for (let i = 1; i < w.samples.length; i++) {
          const a = w.samples[i - 1], b = w.samples[i];
          const dt = b.t - a.t;
          if (!(dt > 0) || dt > maxGap) continue;
          const step = dist([a.x, a.y], [b.x, b.y]);
          if (step / dt > maxSpeed) continue;
          d += step;
        }
        for (const p of w.samples) {
          const half = courtHalf(p.y);
          const sgn = half === "far" ? -1 : 1;           // mirror the far end into the near end's view
          depths.push(Math.abs(p.y));
          laterals.push(p.x * sgn);
          nx.push(p.x * sgn); ny.push(p.y * sgn);
        }
        if (w.samples.length) { nWin++; secs += w.samples.length / data.rate; perR.push({ rally_id: w.rally_id, distance: d }); }
        total += d;
      }
      if (!nWin) return na;
      return {
        distance: { v: total },
        perRally: { v: total / nWin, num: total, den: nWin },
        perMinute: { v: ratio(total, secs / 60) },
        depth: { v: mean(depths) },
        lateral: { v: mean(laterals) },
        avgNear: isNum(mean(nx)) ? [mean(nx), mean(ny)] : null,   // average spot, mirrored to the near end
        rallies: perR,
      };
    });
    const tp = teamPlayers(match);
    const teams = Object.fromEntries(TEAMS.map((t) => {
      const ps = tp[t].map((p) => players[p]).filter((p) => p.distance.v !== null);
      const total = ps.reduce((a, p) => a + p.distance.v, 0);
      return [t, {
        distance: { v: ps.length ? total : null },
        perRally: { v: ps.length ? ps.reduce((a, p) => a + p.perRally.v, 0) : null },
        perMinute: { v: ps.length ? ps.reduce((a, p) => a + (p.perMinute.v ?? 0), 0) : null },
        depth: { v: mean(ps.map((p) => p.depth.v)) },
        lateral: { v: null },
      }];
    }));
    return { available: hasTracks(match, s.tracks.group), players, teams };
  },
};
