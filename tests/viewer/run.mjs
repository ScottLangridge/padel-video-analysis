// Player playlist regression tests (review 2026-12-17: H3 empty playlist, M7 skip loop).
// Plain node, no DOM: the Player gets a stub <video>, a stub store and a fake clock.
//   node tests/viewer/run.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { buildModel } from "../../web/js/model.js";

globalThis.requestAnimationFrame = () => 0;
globalThis.cancelAnimationFrame = () => {};
const { Player } = await import("../../web/js/viewer/player.js");

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const raw = JSON.parse(readFileSync(path.join(root, "data/synthetic/match.json"), "utf8"));

let failures = 0, passes = 0;
const check = (c, msg) => { if (c) passes++; else { failures++; console.error(`  FAIL ${msg}`); } };

function store(init) {
  const s = { ...init }, subs = {};
  return { get: (k) => s[k], set(k, v) { s[k] = v; (subs[k] ?? []).forEach((f) => f(v)); },
           on(k, f) { (subs[k] ??= []).push(f); }, emit() {} };
}
const FILTERS = { winner: "all", server: "all", endReason: "all", minShots: 0 };
function makePlayer(match, extra = {}) {
  const state = store({ condensed: true, filters: { ...FILTERS }, padBefore: 1, padAfter: 1, rate: 1, ...extra });
  const p = new Player({ addEventListener() {} }, match, state);
  const clock = { t: p.clock.t, paused: true, seeking: false, duration: match.video.source.duration, seeks: [],
    seek(t) { this.t = t; this.seeks.push(t); }, play() { this.paused = false; }, pause() { this.paused = true; } };
  p.clock = clock;
  return { p, state, clock };
}

const match = buildModel(raw);

// H3: filters that exclude every rally -> no empty clip list, playback runs, banner reason.
{
  const { p, state, clock } = makePlayer(match);
  state.set("filters", { ...FILTERS, minShots: 9999 });
  check(p.clips === null, "no matching rally: clips is null, not []");
  check(p.empty === "No rallies match the filters", "empty reason set");
  clock.t = 100; p.play(); p._loop();
  check(!clock.paused, "play keeps playing with no matching rally");
}
// H3: a match with zero rallies in condensed mode.
{
  const empty = buildModel({ ...raw, rallies: [], shots: [], events: [], segments: [] });
  const { p, clock } = makePlayer(empty);
  check(p.clips === null && p.empty === "No rallies detected yet", "zero rallies: plays everything");
  p.play(); p._loop();
  check(!clock.paused, "zero rallies: not paused");
}
// H3: custom playlist of stale ids is refused and leaves the current playlist alone.
{
  const { p } = makePlayer(match);
  const before = p.clips;
  let notice = null; p.on("notice", (t) => (notice = t));
  check(p.playlist(["R999"], { label: "Old" }) === false, "stale playlist refused");
  check(p.clips === before && p.custom === null && notice, "stale playlist: state unchanged, notice emitted");
}
// H3: end of playlist pauses, marks ended, and play restarts at the first clip.
{
  const { p, clock } = makePlayer(match);
  const last = p.clips[p.clips.length - 1];
  clock.t = last.t1 + 1; clock.paused = false; p._loop();
  check(clock.paused && p.ended, "end of playlist: paused and ended");
  p.play();
  check(!p.ended && clock.t === p.clips[0].t0, "play after end restarts at clip 0");
}
// M7: the browser reports a time just before the clip start after a skip seek.
{
  const { p, clock } = makePlayer(match);
  const c = p.clips[1];
  clock.t = c.t0 - 2; clock.paused = false; p._loop();      // in a gap: skip to c
  check(clock.seeks.at(-1) === c.t0, "gap skips to the next clip");
  const n = clock.seeks.length;
  for (let i = 0; i < 5; i++) { clock.t = c.t0 - 0.04; p._loop(); }   // snapped a frame early
  check(clock.seeks.length === n, "no re-seek loop when the seek lands a frame early");
  clock.t = c.t0 + 0.1; p._loop();
  check(p._skipTarget === null, "target cleared once inside the clip");
}

console.log(`${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
