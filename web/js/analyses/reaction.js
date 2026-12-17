// Reaction and anticipation from the 5 Hz player tracks and the (ball-refined) hit times.
//
// After every opponent hit, for each player of the receiving pair:
//   * reaction delay: the time from the hit until the player's speed first reaches
//     `speed` (1.2 m/s). Speeds are per 0.2 s step of median-of-3 filtered positions, placed at
//     the step's middle and interpolated linearly between steps, so the crossing has a
//     resolution of about ±0.1 s and includes the time to accelerate to 1.2 m/s: it is a
//     "time to get going", not a neural reaction time (that is ~0.2 s and below what 5 Hz can
//     resolve). A player already at that speed at the hit is "already moving" (anticipation,
//     no delay counted); one who never reaches it before the next hit (or `window` s) "stayed".
//   * first-step direction: over the first `firstStep` s after the movement starts, did the
//     player move towards where the ball went next (the shot's first bounce in the receivers'
//     half, else the next contact)? Steps under `minStep` m, or a target within `minTarget` m
//     of the player, are left out (no direction to judge).
// After every own shot that the opponents played back:
//   * recovery: was the player in a good position when the opponents hit the ball back: not in
//     no-man's land (ZONES) and within `lateralTol` m of the centre of their side of the court
//     (x = ±2.5 m; their side is the one away from the partner). Recovery time = the first
//     time after the shot they were there, for shots hit from a poor spot only.
// Points only (util.js rallies / shots). Pure, no DOM.
import { settings } from "./settings.js";
import { zoneOf } from "../config.js";
import { rallies, perPlayer, isNum, pctStat, median, hasTracks, playerIds } from "./util.js";
import { rallyLineup } from "./lineups.js";
import { perTeam } from "./common/teams.js";
import { positionAt } from "./common/formation.js";
import { cleanRuns } from "./movement.js";
import { trackSamples } from "../model.js";

export const REACTION = {
  speed: 1.2,          // m/s: "moving"
  window: 1.5,         // s after the hit at most (or until the next hit)
  minWindow: 0.6,      // s: shorter windows (a volley exchange) cannot be judged
  firstStep: 0.4,      // s of movement judged for direction
  minStep: 0.2,        // m: smaller first steps have no direction
  minTarget: 1.0,      // m: a target closer than this gives no direction
  sideX: 2.5,          // m: centre of a side (court half-width / 2)
  lateralTol: 1.5,     // m from the side centre
  clipPre: 1.5, clipPost: 2.0,
};

/** Cleaned position runs of one player in [t0, t1] (movement.js cleanRuns: median-of-3, gaps and jumps split). */
function runsNear(match, pid, t0, t1, s) {
  const raw = [];
  for (const q of trackSamples(match, s.tracks.group, pid, t0, t1)) if (isNum(q.x) && isNum(q.y)) raw.push({ t: q.t, x: q.x, y: q.y });
  return cleanRuns(raw, { maxGap: s.tracks.maxGap, maxSpeed: s.tracks.maxSpeed });
}

/** Position on a run at time t (linear), or null outside it. */
function posOn(run, t) {
  if (!run.length || t < run[0].t - 1e-6 || t > run[run.length - 1].t + 1e-6) return null;
  for (let i = 1; i < run.length; i++) {
    if (t <= run[i].t + 1e-9) {
      const a = run[i - 1], b = run[i], w = (t - a.t) / (b.t - a.t || 1);
      return { x: a.x + (b.x - a.x) * w, y: a.y + (b.y - a.y) * w };
    }
  }
  return { x: run[run.length - 1].x, y: run[run.length - 1].y };
}

/**
 * Movement onset on a run after time t: { pre: true } when already at `speed` at t, { t: crossing }
 * when the speed reaches it before tEnd, { stayed: true } when it does not, null when the run does
 * not cover t. Speeds are per sample step, at the step's middle, interpolated between steps.
 */
export function onset(run, t, tEnd, speed) {
  if (run.length < 3 || run[0].t > t - 0.1 || run[run.length - 1].t < Math.min(tEnd, t + 0.4)) return null;
  const mids = [];
  for (let i = 1; i < run.length; i++) {
    const a = run[i - 1], b = run[i], dt = b.t - a.t;
    if (dt > 0) mids.push({ t: (a.t + b.t) / 2, v: Math.hypot(b.x - a.x, b.y - a.y) / dt });
  }
  const vAt = (tt) => {
    if (tt <= mids[0].t) return mids[0].v;
    for (let i = 1; i < mids.length; i++) if (tt <= mids[i].t) {
      const a = mids[i - 1], b = mids[i];
      return a.v + (b.v - a.v) * ((tt - a.t) / (b.t - a.t || 1));
    }
    return mids[mids.length - 1].v;
  };
  if (vAt(t) >= speed) return { pre: true };
  let prev = { t, v: vAt(t) };
  for (const m of mids) {
    if (m.t <= t) continue;
    if (m.t > tEnd) break;
    if (m.v >= speed) {
      const w = (speed - prev.v) / (m.v - prev.v || 1);
      return { t: prev.t + Math.max(0, Math.min(1, w)) * (m.t - prev.t) };
    }
    prev = m;
  }
  return { stayed: true };
}

/** Did a step d (from p0) go towards target? true / false, or null when it cannot be judged. */
export function towards(p0, p1, target, { minStep, minTarget }) {
  if (!p0 || !p1 || !target) return null;
  const dx = p1.x - p0.x, dy = p1.y - p0.y, tx = target[0] - p0.x, ty = target[1] - p0.y;
  if (Math.hypot(dx, dy) < minStep || Math.hypot(tx, ty) < minTarget) return null;
  return dx * tx + dy * ty > 0;
}

/** Is a position a good one: not in no-man's land, near the centre of the player's side? */
export function goodSpot(p, side, cfg, zones) {
  if (!p || !side) return false;
  return zoneOf(p.y, zones) !== "mid" && Math.abs(p.x - side * cfg.sideX) <= cfg.lateralTol;
}

const ok = (pt) => Array.isArray(pt) && isNum(pt[0]) && isNum(pt[1]);

export default {
  id: "reaction",
  title: "Reaction, first step and recovery",
  description: "After each opponent hit: time until each receiving player reaches 1.2 m/s (5 Hz tracks, interpolated; about ±0.1 s), or already moving; whether the first 0.4 s of movement went towards where the ball went next (bounce, else next contact). After each own shot the opponents returned: in a good position (not in no-man's land, near the centre of their side) when they hit it back, and how fast. Points only.",
  compute(match, opts) {
    const s = settings(opts);
    const cfg = { ...REACTION, ...(s.reaction ?? {}) };
    const available = hasTracks(match, s.tracks.group);
    const ids = playerIds(match);
    const acc = Object.fromEntries(ids.map((p) => [p, { react: [], recover: [] }]));
    if (available) {
      for (const r of rallies(match)) {
        const list = (r.shots ?? []).filter((x) => isNum(x?.t) && x.player).sort((a, b) => a.t - b.t);
        if (list.length < 2) continue;
        const lu = rallyLineup(match, r);
        const pairOf = (pid) => (lu.A.includes(pid) ? lu.A : lu.B.includes(pid) ? lu.B : null);
        const rally = r.index ?? r.id;
        for (let i = 0; i < list.length; i++) {
          const sh = list[i], next = list[i + 1] ?? null;
          const mine = pairOf(sh.player);
          if (!mine) continue;
          const theirs = mine === lu.A ? lu.B : lu.A;
          const tEnd = Math.min(sh.t + cfg.window, next ? next.t : (isNum(r.end_t) ? r.end_t : sh.t + cfg.window));
          const clip = { t0: Math.max(0, sh.t - cfg.clipPre), t1: sh.t + cfg.clipPost, rally_id: r.id };
          // --- reaction of the receiving pair
          if (tEnd - sh.t >= cfg.minWindow) {
            for (const p of theirs) {
              if (!acc[p]) continue;
              const runs = runsNear(match, p, sh.t - 0.6, tEnd + 0.6, s);
              const run = runs.find((ru) => ru[0].t <= sh.t && ru[ru.length - 1].t >= sh.t);
              const o = run ? onset(run, sh.t, tEnd, cfg.speed) : null;
              if (!o) continue;
              const ev = { t: sh.t, rally_id: r.id, delay: o.t != null ? o.t - sh.t : null, pre: !!o.pre, stayed: !!o.stayed, correct: null,
                           serve: sh.type === "serve", clip: { ...clip, label: `${p} after ${sh.player}'s ${sh.type ?? "shot"} (rally ${rally})` } };
              if (!o.stayed) {
                const p0t = o.pre ? sh.t : o.t;
                const p0 = posOn(run, p0t), p1 = posOn(run, Math.min(p0t + cfg.firstStep, run[run.length - 1].t));
                const side = Math.sign(p0?.y ?? 0);
                const b = sh.bounce;
                const bounceFirst = ok(b?.court) && (!next || !isNum(b.t) || b.t <= next.t) && Math.sign(b.court[1]) === side;
                const target = bounceFirst ? b.court : ok(next?.contact_court) ? next.contact_court : null;
                ev.correct = towards(p0, p1, target, cfg);
              }
              acc[p].react.push(ev);
            }
          }
          // --- recovery of the hitter, when the opponents played the ball back
          if (next && theirs.includes(next.player) && next.t - sh.t >= cfg.minWindow && acc[sh.player]) {
            const p = sh.player, partner = mine.find((q) => q !== p);
            const runs = runsNear(match, p, sh.t - 0.2, next.t + 0.2, s);
            const run = runs.find((ru) => ru[0].t <= sh.t + 0.2 && ru[ru.length - 1].t >= next.t - 0.1);
            if (!run) continue;
            const me = posOn(run, sh.t) ?? run[0], pa = partner ? positionAt(match, partner, sh.t, s.tracks.group) : null;
            const side = Math.sign(pa ? me.x - pa.x : me.x) || 1;
            const atNext = posOn(run, Math.min(next.t, run[run.length - 1].t));
            const needed = !goodSpot(me, side, cfg, s.zones);
            let first = null;
            if (needed) for (const q of run) if (q.t >= sh.t + 0.1 && q.t <= next.t + 0.05 && goodSpot(q, side, cfg, s.zones)) { first = q.t; break; }
            acc[p].recover.push({ t: sh.t, rally_id: r.id, ok: goodSpot(atNext, side, cfg, s.zones), needed, time: first != null ? first - sh.t : null,
                                  clip: { t0: Math.max(0, sh.t - 1), t1: next.t + 1, rally_id: r.id, label: `${p} recovering after their ${sh.type ?? "shot"} (rally ${rally})` } });
          }
        }
      }
    }
    const summarise = (a) => {
      const measured = a.react;
      const reacted = measured.filter((e) => e.delay != null);
      const judged = measured.filter((e) => e.correct != null);
      const wrong = judged.filter((e) => !e.correct);
      const pre = measured.filter((e) => e.pre);
      const rec = a.recover, recOk = rec.filter((e) => e.ok);
      const slow = [...reacted].sort((x, y) => y.delay - x.delay).slice(0, 12);
      return {
        events: measured.length,
        delay: { v: median(reacted.map((e) => e.delay)), n: reacted.length, clips: slow.map((e) => e.clip).sort((x, y) => x.t0 - y.t0) },
        delays: reacted.map((e) => +e.delay.toFixed(3)),
        delayClips: reacted.map((e) => e.clip),
        anticipated: pctStat(pre.length, measured.length, pre.map((e) => e.clip)),
        stayed: measured.filter((e) => e.stayed).length,
        firstStep: pctStat(judged.length - wrong.length, judged.length, wrong.map((e) => e.clip)),
        recovered: pctStat(recOk.length, rec.length, rec.filter((e) => !e.ok).map((e) => e.clip)),
        // Only shots hit from a poor spot: from a good one there is nothing to recover.
        recoveryTime: { v: median(rec.map((e) => e.time).filter(isNum)), n: rec.filter((e) => isNum(e.time)).length, of: rec.filter((e) => e.needed).length },
      };
    };
    const players = perPlayer(match, (pid) => (available ? summarise(acc[pid] ?? { react: [], recover: [] }) : {
      events: 0, delay: { v: null }, delays: [], delayClips: [], anticipated: { v: null }, stayed: 0, firstStep: { v: null }, recovered: { v: null }, recoveryTime: { v: null },
    }));
    const teams = perTeam(match, (t, pl) => (available ? (({ delays, delayClips, ...rest }) => rest)(summarise({
      react: pl.flatMap((p) => acc[p]?.react ?? []), recover: pl.flatMap((p) => acc[p]?.recover ?? []),
    })) : { delay: { v: null }, anticipated: { v: null }, firstStep: { v: null }, recovered: { v: null }, recoveryTime: { v: null } }));
    return { available, settings: cfg, players, teams };
  },
};
