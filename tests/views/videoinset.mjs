// Rally replay's video inset: the sync policy (views/videoinset.js syncStep), simulated over time
// against a drifting, stalling inset video. Plain node:
//   node tests/views/videoinset.mjs
import { syncStep, clampPos, SYNC } from "../../web/js/views/videoinset.js";
import { cropRect } from "../../web/js/views/framegrab.js";

let fails = 0, n = 0;
const check = (c, msg) => { n++; if (!c) { fails++; console.error(`  FAIL ${msg}`); } };

// Paused: pause the inset and show the same frame.
let s = syncStep({ mainT: 100, mainPaused: true, rate: 1, pipT: 100.5, pipPaused: false, pipSeeking: false });
check(s.pause && s.seek === 100 && !s.play, "paused: pause + seek");
s = syncStep({ mainT: 100, mainPaused: true, rate: 1, pipT: 100.01, pipPaused: true, pipSeeking: false });
check(!s.pause && s.seek == null, "paused and in sync: nothing to do");
s = syncStep({ mainT: 100, mainPaused: true, rate: 1, pipT: 90, pipPaused: true, pipSeeking: true });
check(s.seek == null, "no new seek while one is in flight");
// Playing: play at the Player's rate; seek on a big drift; nudge on a small one.
s = syncStep({ mainT: 100, mainPaused: false, rate: 0.5, pipT: 100, pipPaused: true, pipSeeking: false });
check(s.play && s.rate === 0.5 && s.seek == null, "playing: play at the rate");
s = syncStep({ mainT: 100, mainPaused: false, rate: 1, pipT: 101, pipPaused: false, pipSeeking: false });
check(s.seek === 100 && s.rate === 1, "big drift: seek");
s = syncStep({ mainT: 100, mainPaused: false, rate: 1, pipT: 100.15, pipPaused: false, pipSeeking: false });
check(s.seek == null && s.rate < 1 && s.rate >= 1 - SYNC.maxNudge, "ahead a little: slow down");
s = syncStep({ mainT: 100, mainPaused: false, rate: 2, pipT: 99.85, pipPaused: false, pipSeeking: false });
check(s.seek == null && s.rate > 2 && s.rate <= 2 * (1 + SYNC.maxNudge), "behind a little: speed up (relative to the rate)");
s = syncStep({ mainT: 100, mainPaused: false, rate: 1, pipT: NaN, pipPaused: true, pipSeeking: false });
check(s.seek === 100, "unknown inset time: seek");
check(Object.keys(syncStep({ mainT: NaN })).length === 0, "no main time: nothing");
check(clampPos({ x: 2, y: -1 }).x === 1 && clampPos({ x: 2, y: -1 }).y === 0 && clampPos(null).x === 1, "clampPos");

// Simulation: the main clock plays at 1x for 20 s at 60 fps; the inset starts 2 s off, its decoder
// runs 2% slow, and it stalls for 0.5 s at t = 10. After settling, it must stay within the hard limit
// most of the time and never be left paused.
{
  let mainT = 0, pip = { t: 2, paused: true, rate: 1, seekUntil: -1, stallUntil: -1 };
  let off = 0, far = 0, frames = 0;
  for (let k = 0; k < 20 * 60; k++) {
    const dt = 1 / 60, now = k * dt;
    mainT += dt;
    const seeking = now < pip.seekUntil;
    if (!pip.paused && !seeking && now >= pip.stallUntil) pip.t += dt * pip.rate * 0.98;
    if (Math.abs(now - 10) < dt / 2) pip.stallUntil = 10.5;
    const st = syncStep({ mainT, mainPaused: false, rate: 1, pipT: pip.t, pipPaused: pip.paused, pipSeeking: seeking });
    if (st.rate != null) pip.rate = st.rate;
    if (st.seek != null) { pip.t = st.seek + 0.05; pip.seekUntil = now + 0.15; }   // a seek takes 150 ms and lands a frame late
    if (st.play) pip.paused = false;
    if (st.pause) pip.paused = true;
    if (now > 1) { frames++; if (Math.abs(pip.t - mainT) > SYNC.hard) far++; if (Math.abs(pip.t - mainT) > SYNC.soft) off++; }
  }
  check(!pip.paused, "simulation: inset playing");
  check(far / frames < 0.08, `simulation: beyond the hard limit ${(100 * far / frames).toFixed(1)}% of frames`);
  check(off / frames < 0.5, `simulation: beyond the soft limit ${(100 * off / frames).toFixed(1)}% of frames`);
  check(Math.abs(pip.t - mainT) < SYNC.soft * 2, `simulation: in sync at the end (${(pip.t - mainT).toFixed(3)} s)`);
}

// Serve thumbnails: the crop around the server stays inside the frame and keeps 16:9.
{
  const c = cropRect([1900, 20], [1920, 1080]);
  check(c.x >= 0 && c.y >= 0 && c.x + c.w <= 1920 + 1e-9 && c.y + c.h <= 1080 + 1e-9, "crop inside the frame at a corner");
  check(Math.abs(c.w / c.h - 16 / 9) < 1e-9 && Math.abs(c.w - 1920 / 2.5) < 1e-9, "crop 16:9, 2.5x zoom");
  const d = cropRect(null, null);
  check(Math.abs(d.x + d.w / 2 - 960) < 1e-9, "no contact point: centred");
}

console.log(`${n - fails} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
