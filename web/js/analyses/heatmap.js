// Position heatmaps per player from tracks during play: seconds spent in each
// court cell. Grids are row-major, ny rows (y from -10 up to +10) by nx columns
// (x from -5 to +5); cell (i, j) covers x0 + j*cell .. and y0 + i*cell ...
import { settings } from "./settings.js";
import { courtHalf } from "../config.js";
import { perPlayer, playerPlaySamples, rallyById, sideIn, hasTracks } from "./util.js";

export default {
  id: "heatmap",
  title: "Position heatmaps",
  description: "Seconds each player spent in each court cell during play: raw, split by the end their team occupied, and mirrored to one end.",
  compute(match, opts) {
    const s = settings(opts);
    const cell = s.heatmap.cell;
    const W = s.court.width, L = s.court.length;
    const nx = Math.ceil(W / cell), ny = Math.ceil(L / cell);
    const x0 = -W / 2, y0 = -L / 2;
    const grid = () => new Array(nx * ny).fill(0);
    // Samples outside the 10 x 20 m floor (a player outside through the door, or projection
    // noise) count in the nearest edge cell, so totals match the zone-time analysis.
    const clampI = (v, n) => Math.min(n - 1, Math.max(0, v));
    const add = (g, x, y, w) => {
      if (!Number.isFinite(x) || !Number.isFinite(y)) return false;
      const j = clampI(Math.floor((x - x0) / cell), nx), i = clampI(Math.floor((y - y0) / cell), ny);
      g[i * nx + j] += w;
      return true;
    };
    const players = perPlayer(match, (pid) => {
      const data = playerPlaySamples(match, pid, s);
      if (!data) return null;
      const dt = 1 / data.rate;
      const out = { all: grid(), norm: grid(), bySide: { near: grid(), far: grid() }, seconds: { near: 0, far: 0, all: 0 } };
      for (const w of data.windows) {
        const r = rallyById(match, w.rally_id);
        const rallySide = sideIn(match, r, pid);
        for (const p of w.samples) {
          const side = rallySide ?? courtHalf(p.y);
          if (!add(out.all, p.x, p.y, dt)) continue;
          out.seconds.all += dt;
          if (side === "near" || side === "far") { add(out.bySide[side], p.x, p.y, dt); out.seconds[side] += dt; }
          const mir = courtHalf(p.y) === "far";
          add(out.norm, mir ? -p.x : p.x, mir ? -p.y : p.y, dt);
        }
      }
      return out.seconds.all > 0 ? out : null;
    });
    return { available: hasTracks(match, s.tracks.group), cell, nx, ny, x0, y0, players };
  },
};
