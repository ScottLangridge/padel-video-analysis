// Distance covered and average court position per player, from tracks during play, plus
// intensity: top speed (a robust percentile of the smoothed speed), sprints, and the same
// per set (for stamina trends).
import { settings } from "./settings.js";
import { courtHalf } from "../config.js";
import { perPlayer, playerPlaySamples, teamPlayers, TEAMS, ratio, mean, isNum, dist, hasTracks, rallyById, countStat } from "./util.js";
import { setOf } from "./lineups.js";

// Intensity tunables (override with ANALYSIS.movement in config.js or opts.movement).
const INTENSITY = { smooth: 3, topPct: 0.95, sprintSpeed: 2.5, sprintMin: 0.6, minSamples: 25 };

/** q-quantile of numbers (linear interpolation), or null. */
export function quantile(arr, q) {
  const v = arr.filter(isNum).sort((a, b) => a - b);
  if (!v.length) return null;
  const i = (v.length - 1) * q, lo = Math.floor(i), hi = Math.ceil(i);
  return v[lo] + (v[hi] - v[lo]) * (i - lo);
}

/**
 * Smoothed speeds of one window: split into runs of clean steps (no gap > maxGap, no jump
 * faster than maxSpeed), centred moving average of `k` samples on x and y, then the speed
 * of each smoothed step. Returns [{t, v}] (t = the step's end).
 */
export function smoothSpeeds(samples, { maxGap, maxSpeed, k = 3 }) {
  const runs = [];
  let cur = [];
  for (let i = 0; i < samples.length; i++) {
    const b = samples[i], a = samples[i - 1];
    const ok = a && b.t - a.t > 0 && b.t - a.t <= maxGap && dist([a.x, a.y], [b.x, b.y]) / (b.t - a.t) <= maxSpeed;
    if (!ok && cur.length) { runs.push(cur); cur = []; }
    cur.push(b);
  }
  if (cur.length) runs.push(cur);
  const out = [];
  const h = Math.floor(k / 2);
  for (const run of runs) {
    if (run.length < k + 1) continue;
    const sm = [];
    for (let i = h; i < run.length - h; i++) {
      let x = 0, y = 0;
      for (let j = i - h; j <= i + h; j++) { x += run[j].x; y += run[j].y; }
      sm.push({ t: run[i].t, x: x / (2 * h + 1), y: y / (2 * h + 1) });
    }
    for (let i = 1; i < sm.length; i++) out.push({ t: sm[i].t, v: dist([sm[i - 1].x, sm[i - 1].y], [sm[i].x, sm[i].y]) / (sm[i].t - sm[i - 1].t) });
  }
  return out;
}

/** Sprints: runs of smoothed speed >= sprintSpeed lasting >= sprintMin s. Returns [{t0, t1, peak}]. */
export function sprintsOf(speeds, { sprintSpeed, sprintMin }, dt) {
  const out = [];
  let start = null, prev = null, peak = 0;
  const close = () => { if (start !== null && prev - start + dt >= sprintMin - 1e-9) out.push({ t0: start - dt, t1: prev, peak }); start = null; peak = 0; };
  for (const s of speeds) {
    if (s.v >= sprintSpeed) {
      if (start === null || s.t - prev > 1.5 * dt) { close(); start = s.t; }
      prev = s.t; peak = Math.max(peak, s.v);
    } else close();
  }
  close();
  return out;
}

export default {
  id: "movement",
  title: "Distance and average position",
  description: "Metres run during play (tracking jumps and gaps ignored), distance per rally and per minute, average position (depth from the net, lateral offset in the player's own view, + = right), top speed (95th percentile of the smoothed speed), sprints, and the same per set.",
  compute(match, opts) {
    const s = settings(opts);
    const { maxSpeed, maxGap } = s.tracks;
    const it = { ...INTENSITY, ...(s.movement ?? {}) };
    const players = perPlayer(match, (pid) => {
      const data = playerPlaySamples(match, pid, s);
      const na = { distance: { v: null }, perRally: { v: null }, perMinute: { v: null },
                   depth: { v: null }, lateral: { v: null }, avgNear: null, rallies: [],
                   topSpeed: { v: null }, sprints: { v: null }, sprintsPerRally: { v: null }, bySet: {} };
      if (!data) return na;
      let total = 0, secs = 0, nWin = 0;
      const depths = [], laterals = [], nx = [], ny = [], perR = [];
      const allSpeeds = [], sprintClips = [], sets = {};
      const dtS = 1 / data.rate;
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
        const sp = smoothSpeeds(w.samples, { maxGap, maxSpeed, k: it.smooth });
        const spr = sprintsOf(sp, it, dtS);
        const r = rallyById(match, w.rally_id);
        for (const x of spr) sprintClips.push({ t0: Math.max(0, x.t0 - 1.5), t1: x.t1 + 1, rally_id: w.rally_id, label: `${pid} sprint ${x.peak.toFixed(1)} m/s (rally ${r?.index ?? "?"})` });
        allSpeeds.push(...sp.map((q) => q.v));
        if (w.samples.length) {
          nWin++; secs += w.samples.length / data.rate; perR.push({ rally_id: w.rally_id, distance: d, sprints: spr.length });
          const set = setOf(r);
          if (set != null) {
            const a = (sets[set] ??= { distance: 0, rallies: 0, speeds: [], sprints: [] });
            a.distance += d; a.rallies++; a.speeds.push(...sp.map((q) => q.v));
            a.sprints.push(...sprintClips.slice(sprintClips.length - spr.length));
          }
        }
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
        topSpeed: { v: allSpeeds.length >= it.minSamples ? quantile(allSpeeds, it.topPct) : null },
        sprints: countStat(sprintClips),
        sprintsPerRally: { v: sprintClips.length / nWin, num: sprintClips.length, den: nWin },
        bySet: Object.fromEntries(Object.entries(sets).map(([k, a]) => [k, {
          rallies: { v: a.rallies }, perRally: { v: ratio(a.distance, a.rallies), num: a.distance, den: a.rallies },
          topSpeed: { v: a.speeds.length >= it.minSamples ? quantile(a.speeds, it.topPct) : null },
          sprints: countStat(a.sprints), sprintsPerRally: { v: ratio(a.sprints.length, a.rallies), num: a.sprints.length, den: a.rallies },
        }])),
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
