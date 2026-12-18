// Rally Replay + Shot Explorer data and rendering, without a browser: every rally of the
// synthetic match, degraded copies and the real match (when present) is drawn into a recording
// 2D context from several camera presets; shot records, filters and summaries are checked.
//   node tests/views/run.mjs
import { readFileSync, existsSync } from "node:fs";
import path from "node:path";
import { buildModel } from "../../web/js/model.js";
import { ballSamples, ballRuns, confidencePieces, netCrossing, shotFlight, isConfident, CONFIDENT, ballWindow, inBallWindow, BALL_POST_ROLL } from "../../web/js/ballpath.js";
import { makeCamera, viewFromCalibration } from "../../web/js/views/camera3d.js";
import { rallyScene, drawScene, sceneBall, shotAt } from "../../web/js/views/replayscene.js";
import { PRESETS, presetView } from "../../web/js/views/replay.js";
import { shotRecords, filterRecords, summarise, phaseOf, mirrored, netTape, breakdown } from "../../web/js/views/shotdata.js";
import { run as runAnalysis } from "../../web/js/analyses/index.js";
import { heightColour } from "../../web/js/views/explorer.js";
import { rodrigues } from "../../web/js/geometry.js";
import { REAL_MATCH, check, done, root, skipPart } from "../lib/harness.mjs";

const fin = Number.isFinite;
const ZONE_IDS = ["net", "mid", "back"];

function load(id) {
  const dir = path.join(root, "data", id);
  if (!existsSync(path.join(dir, "match.json"))) return null;
  const raw = JSON.parse(readFileSync(path.join(dir, "match.json"), "utf8"));
  const tp = path.join(dir, raw.sidecars?.tracks ?? "tracks.json");
  if (!raw.tracks && existsSync(tp)) raw.tracks = JSON.parse(readFileSync(tp, "utf8")).groups;
  return raw;
}

/** A 2D context that accepts every call and records non-finite coordinates. */
function recordingContext() {
  const bad = [];
  let calls = 0;
  const grad = { addColorStop() {} };
  const target = {
    bad, get calls() { return calls; },
    createLinearGradient: () => grad, createRadialGradient: () => grad,
    measureText: (s) => ({ width: String(s).length * 7 }),
  };
  return new Proxy(target, {
    get(t, k) {
      if (k in t) return t[k];
      return (...args) => {
        calls++;
        if (args.some((a) => typeof a === "number" && !fin(a))) bad.push(`${String(k)}(${args.join(",")})`);
      };
    },
    set(t, k, v) { t[k] = v; return true; },
  });
}

const VIEWS = (match) => PRESETS.map((p) => presetView(p.id, match)).filter(Boolean);

/** Draw every rally at a few instants from every preset; returns stats. */
function exercise(match, label) {
  let frames = 0, withBall = 0;
  const g = recordingContext();
  const views = VIEWS(match);
  const rallies = match.rallies ?? [];
  const step = Math.max(1, Math.floor(rallies.length / 25));
  for (let i = 0; i < rallies.length; i += step) {
    const r = rallies[i];
    let scene;
    try { scene = rallyScene(match, r); } catch (e) { check(false, `${label} ${r.id}: rallyScene threw ${e.message}`); continue; }
    for (const v of views) {
      const cam = makeCamera(v, 960, 540);
      for (const f of [-0.5, 0, 0.3, 0.5, 0.8, 1, 1.5]) {
        const t = r.start_t + f * (r.end_t - r.start_t);
        try {
          const { ball } = drawScene(g, cam, scene, t, { match, fullPath: f !== 0.3, labels: true });
          frames++; if (ball) withBall++;
          shotAt(scene, t);
        } catch (e) { check(false, `${label} ${r.id} t=${t.toFixed(2)}: drawScene threw ${e.stack}`); return {}; }
      }
    }
  }
  check(g.bad.length === 0, `${label}: no non-finite canvas coordinates (${g.bad.slice(0, 3).join(" ")})`);
  let recs = [];
  try { recs = shotRecords(match); } catch (e) { check(false, `${label}: shotRecords threw ${e.stack}`); }
  try {
    const S = summarise(recs);
    check(S.n === recs.length, `${label}: summary count`);
    check(S.inShare === null || (S.inShare >= 0 && S.inShare <= 1), `${label}: in share in [0, 1]`);
    summarise(filterRecords(recs, { players: new Set(["nobody"]) }));
  } catch (e) { check(false, `${label}: summarise threw ${e.stack}`); }
  console.log(`  ${label}: ${frames} frames (${withBall} with a ball), ${recs.length} shot records, ${recs.filter((r) => r.tracked).length} with a flight`);
  return { frames, withBall, recs };
}

// --- ballpath unit checks ------------------------------------------------------------
{
  const s = (t, y, conf, flight = 0, z = 1) => ({ t, x: 0, y, z, conf, flight });
  const runs = ballRuns([s(0, -2, 1), s(0.04, -1, 1), s(0.08, 1, 0.3), s(0.3, 2, 1), s(0.34, 3, 1, 1)]);
  check(runs.length === 3, `runs break at gaps and flight changes (${runs.length})`);
  const pieces = confidencePieces(runs[0]);
  check(pieces.length === 2 && pieces[0].confident && !pieces[1].confident, "confidence pieces split");
  check(pieces[1].pts[0] === pieces[0].pts[pieces[0].pts.length - 1], "pieces share the boundary sample");
  const nc = netCrossing(runs[0]);
  check(nc && Math.abs(nc.t - 0.06) < 1e-9 && nc.conf === 0.3, "net crossing interpolated, lower conf");
  check(netCrossing([s(0, 1, 1), s(0.04, 2, 1)]) === null, "no crossing -> null");
  check(CONFIDENT === 0.5, "BALL.md threshold");
  // shotFlight: the flight that starts nearest the hit and goes on past it, not the incoming one.
  const fl = [];
  for (let i = 0; i < 30; i++) fl.push({ t: 10 + i * 0.04, x: 0, y: -3 + i * 0.2, z: 1, conf: 1, flight: i < 12 ? 0 : 1 });
  const fakeMatch = { tracks: null };
  const got = shotFlight(fakeMatch, 10.3, 11.5, fl);
  check(got.length && got.every((p) => p.flight === 1), "shotFlight skips the incoming flight when the boundary is after the stored hit");
  check(isConfident({ conf: null }) && !isConfident({ conf: 0.3 }) && !isConfident(null), "isConfident: missing conf = detector track");
  check(Math.abs(netTape(0) - 0.88) < 1e-9 && Math.abs(netTape(5) - 0.92) < 1e-9, "net tape height");
  check(Math.abs(netTape(2.5) - 0.89) < 1e-9 && Math.abs(netTape(-2.5) - 0.89) < 1e-9 && Math.abs(netTape(7) - 0.92) < 1e-9,
        "net tape sags as a parabola (pipeline/court.py net_tape_height): 0.89 m half way, post height beyond the posts");
  check(heightColour(0) !== heightColour(4) && heightColour(NaN) === "#8a8f8e" && /^#[0-9a-f]{6}$/.test(heightColour(2.2)), "height colours");
}

// --- synthetic ---------------------------------------------------------------------------
console.log("synthetic");
const raw = load("synthetic");
const syn = buildModel(raw);
const SY = exercise(syn, "synthetic");
check(SY.withBall > 0, "synthetic: the ball is drawn");
{
  const recs = SY.recs;
  check(recs.length === syn.shots.filter((s) => fin(s.t)).length, "a record per timed shot");
  const serves = recs.filter((r) => r.phase === "serve"), returns = recs.filter((r) => r.phase === "return");
  check(serves.length && serves.every((r) => r.type === "serve"), "serve phase = serve shots");
  check(returns.length > 0 && returns.every((r) => phaseOf(r.shot, r.rally) === "return"), "returns found");
  check(returns.length <= syn.rallies.length, "at most one return per rally");
  check(recs.every((r) => r.clip.t1 > r.clip.t0 && Math.abs(r.clip.t0 - Math.max(0, r.t - 1)) < 1e-9), "clip starts 1 s before the hit");
  check(recs.filter((r) => r.bounce).every((r) => r.clip.t1 >= r.bounce.t + 1 - 1e-9), "clip ends 1 s after the bounce");
  check(recs.filter((r) => r.depth != null).every((r) => r.depth >= 0 && r.depth <= 10.5), "depth in metres from the net");
  const f = filterRecords(recs, { players: new Set(["P1"]), phases: new Set(["rally"]) });
  check(f.length > 0 && f.every((r) => r.player === "P1" && r.phase === "rally"), "filter by player and phase");
  check(filterRecords(recs, { zones: new Set(["net"]) }).every((r) => r.zone === "net"), "filter by contact zone");
  const far = recs.find((r) => r.side === "far" && r.bounce);
  if (far) { const m = mirrored(far, far.bounce.court); check(m[0] === -far.bounce.court[0] && m[1] === -far.bounce.court[1], "far hitter mirrored"); }
  const S = summarise(recs);
  check(S.nNetZ > 0 && fin(S.avgNetZ) && S.avgNetZ > 0.5, `synthetic has net heights (${S.avgNetZ})`);
  const tracked = recs.filter((r) => r.tracked);
  check(tracked.length > recs.length * 0.5, "most synthetic shots have a flight");
  check(tracked.every((r) => r.path.every((p, i) => !i || p.t > r.path[i - 1].t)), "flights are time ordered");
}

// --- degraded ------------------------------------------------------------------------------
console.log("degraded");
{
  const deg = structuredClone(raw);
  deg.tracks = null; deg.sidecars = {};
  deg.events.forEach((ev, i) => {
    if (i % 3 === 0) ev.court = null;
    if (i % 4 === 0) ev.z = null;
    if (ev.type === "hit" && i % 7 === 0) ev.player = null;
    if (ev.type === "hit" && i % 11 === 0) ev.player = "P9";
    if (i % 13 === 0) ev.t = null;
  });
  deg.shots.forEach((s, i) => { if (i % 4 === 0) s.outcome = null; if (i % 6 === 0) s.type = "unknown"; });
  deg.rallies.forEach((r, i) => { if (i % 2) r.sides = null; });
  const D = exercise(buildModel(deg), "no tracks + nulls");
  check(D.withBall === 0, "no tracks: no ball drawn");
  check(D.recs.every((r) => !r.tracked && r.netZ === null), "no tracks: no flights, no net heights");

  // Gappy ball track, no z column, no conf, no flight column, a missing player.
  const tr = structuredClone(raw.tracks);
  for (const sp of tr.ball.spans) {
    const b = sp.data.ball;
    delete b.z; delete b.conf; delete b.flight;
    for (let i = 0; i < b.x.length; i += 4) { b.x[i] = null; b.y[i] = null; }
  }
  for (const sp of tr.players.spans) delete sp.data.P4;
  exercise(buildModel({ ...structuredClone(raw), tracks: tr }), "gappy ball, no z/conf");

  const empty = { ...structuredClone(raw), rallies: [], shots: [], events: [], segments: [], tracks: null, sidecars: {} };
  const E = exercise(buildModel(empty), "empty");
  check(E.recs.length === 0, "empty: no records");
  const nocal = { ...structuredClone(raw), calibration: null };
  check(viewFromCalibration(null, rodrigues) === null && VIEWS(buildModel(nocal)).length === PRESETS.length - 1, "no calibration: no video-camera preset");
  exercise(buildModel(nocal), "no calibration");
}

// --- real -------------------------------------------------------------------------------
const realRaw = load(REAL_MATCH);
if (realRaw) {
  console.log(REAL_MATCH);
  const real = buildModel(realRaw);
  const R = exercise(real, "real");
  if (real.tracks?.ball) {
    check(R.withBall > 0, "real: the ball is drawn");
    const recs = R.recs;
    check(recs.filter((r) => r.tracked).length > recs.length * 0.8, "real: most shots have a flight");
    // A flight starts at its hit: the first sample is within 0.5 s of the stored hit time.
    check(recs.filter((r) => r.tracked).every((r) => Math.abs(r.path[0].t - r.t) <= 0.55), "real: flights start at their hit");
    const incoming = recs.filter((r) => r.tracked && r.path[r.path.length - 1].t < r.t + 0.2);
    check(incoming.length === 0, `real: no shot gets the incoming flight (${incoming.length}: ${incoming.slice(0, 3).map((r) => r.id)})`);
    check(recs.every((r) => r.zone != null), "real: every record has a zone (or NO_ZONE)");
    check(recs.filter((r) => r.depth != null).every((r) => r.bounce.in !== false), "real: depth only for bounces not called out");
    const S = summarise(recs);
    check(S.nNetZ > 500 && S.avgNetZ > 0.9 && S.avgNetZ < 4, `real: plausible average net height (${S.avgNetZ?.toFixed(2)} m over ${S.nNetZ})`);
    const r0 = real.rallies.find((r) => rallyScene(real, r).hasBall);
    const sc = rallyScene(real, r0);
    check(sc.confidentShare > 0 && sc.confidentShare <= 1, "real: confident share");
    check(sc.runs.every(({ run }) => run.every((p, i) => !i || p.flight === run[i - 1].flight)), "real: a run is one flight");
    const mid = sc.runs[0].run[Math.floor(sc.runs[0].run.length / 2)];
    check(sceneBall(real, sc, mid.t) !== null, "real: ball inside a run");
    const flight = shotFlight(real, r0.shots[1]?.t, r0.shots[2]?.t);
    check(flight.length === 0 || new Set(flight.map((p) => p.flight)).size === 1, "real: shotFlight keeps one flight");
  } else console.log("  (no ball track in the real tracks.json yet)");
} else skipPart("real match not present");

// One ball-visibility rule (overlay, minimap, replay): the rally's [start_t, end_t + post-roll].
{
  const rs = syn.index.ralliesSorted;
  let ok = true, agree = true;
  for (let i = 0; i < rs.length; i++) {
    const r = rs[i], next = rs[i + 1];
    const post = r.end_t + BALL_POST_ROLL * 0.5, after = r.end_t + BALL_POST_ROLL + 0.05;
    ok &&= ballWindow(syn, r.start_t + 0.01)?.rally === r && ballWindow(syn, post)?.rally === r;
    if (!next || next.start_t > after) ok &&= ballWindow(syn, after) === null;
    if (!(i && rs[i - 1].end_t + BALL_POST_ROLL >= r.start_t - 0.05)) ok &&= ballWindow(syn, r.start_t - 0.05) === null;
    const sc = rallyScene(syn, r);
    for (const t of [r.start_t - 0.5, r.start_t + 0.5, post, after]) {
      if (sceneBall(syn, sc, t) && !inBallWindow(r, t)) agree = false;
    }
  }
  check(ok, "ballWindow: rally window plus post-roll, nothing between rallies");
  check(agree, "replay ball never shown outside the ball window");
  check(ballWindow(syn, NaN) === null && ballWindow({ index: {} }, 1) === null, "ballWindow: no rallies / bad t");
}

// The Shot explorer's Breakdown (it replaced the Shots tab) agrees with the placement analysis.
for (const [label, m] of [["synthetic", syn], ...(realRaw ? [["real", buildModel(realRaw)]] : [])]) {
  const P = runAnalysis(m, "placement"), B = breakdown(shotRecords(m));
  const rally = P.bounces.filter((b) => b.landing === "bounce" && b.type !== "serve" && b.norm && b.norm[1] > 0 && b.in !== false);
  const same = (xs, key) => xs.every((x) => x.recs.length === rally.filter((b) => b[key] === x.id).length);
  check(B.rally.length === rally.length && same(B.depth, "zone") && same(B.lanes, "lane"),
    `${label}: explorer breakdown = placement (${B.rally.length} vs ${rally.length} rally shots)`);
  check(shotRecords(m).filter((r) => r.landing).length === P.bounces.length, `${label}: a landing for every placement point`);
  const pids = Object.keys(P.players);
  check(B.hitters.every((x) => !pids.includes(x.player) || ZONE_IDS.every((z) => Math.abs((x.depth[z].f ?? 0) - (P.players[x.player].zones[z]?.v ?? 0)) < 1e-9)),
    `${label}: per-hitter depth = placement`);
}

done({ blankLine: false, label: "views" });
