// Distance covered and average court position per player, from tracks during play, plus
// intensity: top speed (median of the fastest per-rally peaks of the raw 0.4 s speed), sprints, and the same
// per set (for stamina trends).
import { settings } from "./settings.js";
import { courtHalf } from "../config.js";
import { perPlayer, playerPlaySamples, teamPlayers, TEAMS, ratio, mean, isNum, dist, hasTracks, rallyById, countStat } from "./util.js";
import { setOf } from "./lineups.js";

// Intensity tunables (override with ANALYSIS.movement in config.js or opts.movement).
// Speeds come from raw 5 Hz positions: a median-of-3 filter per axis (removes one-sample
// spikes without flattening a sprint ramp), runs split at gaps, tracking jumps and isolated
// jump steps, then the displacement over `lag` samples (0.4 s at 5 Hz). Top speed is the
// median of the player's `topN` fastest per-rally peaks. docs/ANALYSES.md "Top speed".
const INTENSITY = { lag: 2, topN: 5, minRallies: 10, jumpDelta: 3.0, sprintSpeed: 3.0, sprintMin: 0.6 };

/** q-quantile of numbers (linear interpolation), or null. */
export function quantile(arr, q) {
  const v = arr.filter(isNum).sort((a, b) => a - b);
  if (!v.length) return null;
  const i = (v.length - 1) * q, lo = Math.floor(i), hi = Math.ceil(i);
  return v[lo] + (v[hi] - v[lo]) * (i - lo);
}

const med3 = (a, b, c) => Math.max(Math.min(a, b), Math.min(Math.max(a, b), c));

/**
 * Clean runs of one window: consecutive samples no more than `maxStep` s apart whose step
 * speed is <= maxSpeed, median-of-3 filtered on x and y, and split again where one step is
 * faster than both neighbours by more than `jumpDelta` m/s (an identity switch or a box
 * jump: the position moves once and stays, which a median filter does not remove).
 */
export function cleanRuns(samples, { maxGap, maxSpeed, jumpDelta = INTENSITY.jumpDelta, maxStep = 0.3 }) {
  const runs = [];
  let cur = [];
  const step = Math.min(maxGap ?? maxStep, maxStep);
  for (let i = 0; i < samples.length; i++) {
    const b = samples[i], a = samples[i - 1];
    const dt = a ? b.t - a.t : 0;
    const ok = a && dt > 0 && dt <= step && dist([a.x, a.y], [b.x, b.y]) / dt <= maxSpeed;
    if (!ok && cur.length) { runs.push(cur); cur = []; }
    cur.push(b);
  }
  if (cur.length) runs.push(cur);
  const out = [];
  for (const run of runs) {
    const f = run.map((p, i) => (i === 0 || i === run.length - 1 ? p
      : { t: p.t, x: med3(run[i - 1].x, p.x, run[i + 1].x), y: med3(run[i - 1].y, p.y, run[i + 1].y) }));
    const sp = f.map((p, i) => (i ? dist([f[i - 1].x, f[i - 1].y], [p.x, p.y]) / (p.t - f[i - 1].t) : 0));
    let piece = [f[0]];
    for (let i = 1; i < f.length; i++) {
      const nb = Math.max(i > 1 ? sp[i - 1] : 0, i + 1 < f.length ? sp[i + 1] : 0);
      if (sp[i] > nb + jumpDelta) { out.push(piece); piece = []; }
      piece.push(f[i]);
    }
    out.push(piece);
  }
  return out.filter((r) => r.length > 1);
}

/**
 * Speeds of one window over `lag` samples: [{t0, t1, t, v}] (t = the window's middle).
 * At 5 Hz and lag 2 the window is 0.4 s; the raw position noise (~0.04 m per axis) then
 * adds ~0.15 m/s, against ~0.3 m/s over a single 0.2 s step.
 */
export function windowSpeeds(samples, { maxGap, maxSpeed, lag = INTENSITY.lag, jumpDelta = INTENSITY.jumpDelta }) {
  const out = [];
  for (const run of cleanRuns(samples, { maxGap, maxSpeed, jumpDelta })) {
    for (let i = lag; i < run.length; i++) {
      const a = run[i - lag], b = run[i], dt = b.t - a.t;
      if (dt > 0) out.push({ t0: a.t, t1: b.t, t: (a.t + b.t) / 2, v: dist([a.x, a.y], [b.x, b.y]) / dt });
    }
  }
  return out;
}

/** Sprints: unions of overlapping speed windows >= sprintSpeed lasting >= sprintMin s. Returns [{t0, t1, peak}]. */
export function sprintsOf(speeds, { sprintSpeed, sprintMin }) {
  const out = [];
  let cur = null;
  const close = () => { if (cur && cur.t1 - cur.t0 >= sprintMin - 1e-9) out.push(cur); cur = null; };
  for (const s of speeds) {
    if (s.v >= sprintSpeed) {
      if (cur && s.t0 <= cur.t1 + 1e-6) { cur.t1 = Math.max(cur.t1, s.t1); cur.peak = Math.max(cur.peak, s.v); }
      else { close(); cur = { t0: s.t0, t1: s.t1, peak: s.v }; }
    } else close();
  }
  close();
  return out;
}

/** Top speed from per-rally peaks [{v, clip}]: the median of the topN fastest, with their clips. */
export function topSpeedOf(peaks, { topN, minRallies }) {
  if (peaks.length < minRallies) return { v: null, n: peaks.length };
  const top = [...peaks].sort((a, b) => b.v - a.v).slice(0, topN);
  return { v: quantile(top.map((p) => p.v), 0.5), n: peaks.length, clips: top.map((p) => p.clip).filter(Boolean).sort((a, b) => a.t0 - b.t0) };
}

export default {
  id: "movement",
  title: "Distance and average position",
  description: "Metres run during play (tracking jumps and gaps ignored), distance per rally and per minute, average position (depth from the net, lateral offset in the player's own view, + = right), top speed (median of the 5 fastest per-rally peaks of the 0.4 s speed from raw positions), sprints (>= 3 m/s for >= 0.6 s), and the same per set.",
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
      const peaks = [], sprintClips = [], sets = {};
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
        const sp = windowSpeeds(w.samples, { maxGap, maxSpeed, lag: it.lag, jumpDelta: it.jumpDelta });
        const spr = sprintsOf(sp, it);
        const r = rallyById(match, w.rally_id);
        for (const x of spr) sprintClips.push({ t0: Math.max(0, x.t0 - 1.5), t1: x.t1 + 1, rally_id: w.rally_id, label: `${pid} sprint ${x.peak.toFixed(1)} m/s (rally ${r?.index ?? "?"})` });
        let peak = null;
        for (const q of sp) if (!peak || q.v > peak.v) peak = q;
        const peakRec = peak ? { v: peak.v, clip: { t0: Math.max(0, peak.t0 - 2), t1: peak.t1 + 1.5, rally_id: w.rally_id, label: `${pid} ${peak.v.toFixed(1)} m/s (rally ${r?.index ?? "?"})` } } : null;
        if (peakRec) peaks.push(peakRec);
        if (w.samples.length) {
          nWin++; secs += w.samples.length / data.rate; perR.push({ rally_id: w.rally_id, distance: d, sprints: spr.length });
          const set = setOf(r);
          if (set != null) {
            const a = (sets[set] ??= { distance: 0, rallies: 0, peaks: [], sprints: [] });
            a.distance += d; a.rallies++; if (peakRec) a.peaks.push(peakRec);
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
        topSpeed: topSpeedOf(peaks, it),
        sprints: countStat(sprintClips),
        sprintsPerRally: { v: sprintClips.length / nWin, num: sprintClips.length, den: nWin },
        bySet: Object.fromEntries(Object.entries(sets).map(([k, a]) => [k, {
          rallies: { v: a.rallies }, perRally: { v: ratio(a.distance, a.rallies), num: a.distance, den: a.rallies },
          topSpeed: topSpeedOf(a.peaks, it),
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
