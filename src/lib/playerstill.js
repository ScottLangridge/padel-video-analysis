// The player check of the Add match wizard: one frame in which all four tracked players are clearly
// seen (players.json: detected, not interpolated, confident, boxes apart), as a JPEG under
// work/<m>/wizard/, with each player's box. The page crops one still per player from it.
//
// Frame choice: the match phase (match_config phases), else the whole video, is cut into SPREAD
// equal parts; frame k is the best sample of part k (highest lowest confidence of the four), so
// "Another frame" walks through the session. The picture comes from the source video (sharp far
// players), else the 720p proxy; ffmpeg runs with an argument list (no shell), one at a time per match.
"use strict";
const { execFile } = require("node:child_process");
const fsp = require("node:fs/promises");
const path = require("node:path");
const { REPO, dataDir, exists, readJson, withLock, workDir } = require("./files.js");

const IDS = ["P1", "P2", "P3", "P4"];
const SPREAD = 6;           // frames on offer
const MIN_CONF = 0.5;
const MIN_BOX_H = 30;       // source px: a far player is ~80 px tall

const cache = new Map();    // match -> {mtimeMs, doc}
async function playersJson(m) {
  const file = path.join(workDir(m), "players.json");
  let st;
  try { st = await fsp.stat(file); } catch { return null; }
  const hit = cache.get(m);
  if (hit && hit.mtimeMs === st.mtimeMs) return hit.doc;
  const doc = await readJson(file);
  cache.set(m, { mtimeMs: st.mtimeMs, doc });
  return doc;
}

/**
 * Who partners whom at the match start, as pipeline/lineup_rules.py lineups() defines the teams (fuse's
 * winner_team, match_config phases result): match_config `lineups` (an override), else players.json
 * `lineups`, the one in force at the match phase's t0; team A is the pair with P1. {teams: {A, B}, near}
 * ("A" | "B" | null: the team at the near end then), or null before player tracking.
 */
function startLineup(pj, cfg) {
  const own = Array.isArray(cfg?.lineups) && cfg.lineups.length ? cfg.lineups.map((x) => ({ t0: x.from_s ?? 0, ...x })) : null;
  const list = (own ?? (pj?.lineups ?? []).map((x, i) => ({ ...x, t0: i ? x.t0 : 0 })))
    .filter((x) => Array.isArray(x?.teams?.A) && Array.isArray(x?.teams?.B));
  if (!list.length) return null;
  const t = (cfg?.phases ?? []).find((p) => p?.kind === "match")?.t0 ?? 0;
  const lu = list.filter((x) => t >= (x.t0 ?? 0)).at(-1) ?? list[0];
  const near = ["A", "B"].includes(lu.near) ? lu.near : null;
  if (!lu.teams.A.includes("P1") && lu.teams.B.includes("P1")) return { teams: { A: lu.teams.B, B: lu.teams.A }, near: near && (near === "A" ? "B" : "A") };
  return { teams: { A: lu.teams.A, B: lu.teams.B }, near };
}

/** startLineup of match m, with its match_config `cfg` already read. */
const lineupAtStart = async (m, cfg) => startLineup(await playersJson(m), cfg);

const overlap = (a, b) => {
  const w = Math.min(a[0] + a[2], b[0] + b[2]) - Math.max(a[0], b[0]);
  const h = Math.min(a[1] + a[3], b[1] + b[3]) - Math.max(a[1], b[1]);
  return w > 0 && h > 0 ? (w * h) / Math.min(a[2] * a[3], b[2] * b[3]) : 0;
};

/** Sample i's boxes when all four are clearly seen, with the lowest confidence; else null. */
function sampleAt(pj, i) {
  const boxes = [];
  let low = Infinity;
  for (const id of IDS) {
    const p = pj.players?.[id];
    if (!p) return null;
    const box = [p.bx?.[i], p.by?.[i], p.bw?.[i], p.bh?.[i]];
    if (!box.every(Number.isFinite) || box[3] < MIN_BOX_H || p.interpolated?.[i] || !(p.conf?.[i] >= MIN_CONF)) return null;
    low = Math.min(low, p.conf[i]);
    boxes.push(box);
  }
  for (let a = 0; a < 4; a++) for (let b = a + 1; b < 4; b++) if (overlap(boxes[a], boxes[b]) > 0.15) return null;
  return { low, boxes };
}

/** {i, t, boxes} of frame k (0..SPREAD-1) within [t0, t1], or null when no sample qualifies there. */
function pickFrame(pj, k, [t0, t1]) {
  const rate = pj.rate_hz || 5, base = pj.t0 || 0, n = pj.n || 0;
  const span = (t1 - t0) / SPREAD;
  const tryRange = (a, b) => {
    let best = null;
    for (let i = Math.max(0, Math.ceil((a - base) * rate)); i < Math.min(n, (b - base) * rate); i++) {
      const s = sampleAt(pj, i);
      if (s && (!best || s.low > best.low)) best = { ...s, i };
    }
    return best;
  };
  const best = tryRange(t0 + k * span, t0 + (k + 1) * span) ?? (k === 0 ? tryRange(t0, t1) : null);
  return best && { i: best.i, t: Math.round((base + best.i / rate) * 10) / 10, boxes: best.boxes };
}

function ffmpegFrame(video, t, out, scale) {
  const args = ["-hide_banner", "-loglevel", "error", "-y", "-ss", String(t), "-i", video, "-frames:v", "1",
    ...(scale ? ["-vf", `scale=${scale}`] : []), "-q:v", "3", out];
  return new Promise((resolve, reject) => {
    execFile(process.env.FFMPEG || "ffmpeg", args, { timeout: 60000 }, (err, _o, stderr) => (err ? reject(new Error(String(stderr || err.message).slice(-300))) : resolve()));
  });
}

/**
 * The player check for match m, frame k: {k, of, t, lineup (startLineup), image, source_size, players: [{id,
 * team (at the match start), appearance, colour, box}], naming}, or {error: [status, message]}.
 */
async function playerCheck(m, k) {
  const pj = await playersJson(m);
  if (!pj?.players) return { error: [404, "No players.json yet: the players stage has not run"] };
  const cfg = (await readJson(path.join(dataDir(m), "match_config.json"))) ?? {};
  const dur = cfg.video?.source?.duration ?? (pj.n || 0) / (pj.rate_hz || 5);
  const mp = (cfg.phases ?? []).find((p) => p?.kind === "match");
  const frame = pickFrame(pj, k, mp ? [mp.t0, mp.t1] : [0, dur]);
  if (!frame) return { error: [404, "No moment with all four players clearly seen in this part of the video"] };
  const src = cfg.video?.source ?? {};
  const proxy = cfg.video?.proxy?.path ?? `work/${m}/proxy/match_720p25.mp4`;
  const outDir = path.join(workDir(m), "wizard");
  const name = `players_${String(Math.round(frame.t * 10)).padStart(6, "0")}.jpg`;
  const out = path.join(outDir, name);
  const made = await withLock(`${m}/still`, async () => {
    if (await exists(out)) return null;
    await fsp.mkdir(outDir, { recursive: true });
    const source = src.path ? path.resolve(REPO, src.path) : null;
    const tmp = path.join(outDir, `.${name}.${process.pid}.jpg`);
    try {
      // From the source (sharp), else the proxy scaled back to the source size, so the boxes fit both.
      if (source && await exists(source)) await ffmpegFrame(source, frame.t, tmp);
      else await ffmpegFrame(path.resolve(REPO, proxy), frame.t, tmp, src.width ? `${src.width}:${src.height}` : null);
      await fsp.rename(tmp, out);
      return null;
    } catch (e) {
      await fsp.rm(tmp, { force: true });
      return `Could not take a frame from the video: ${e.message}`;
    }
  });
  if (made) return { error: [500, made] };
  const lineup = startLineup(pj, cfg);
  const teams = lineup?.teams ?? {};
  return {
    k, of: SPREAD, t: frame.t, lineup,
    image: `/work/${m}/wizard/${name}`,
    source_size: [src.width ?? 1920, src.height ?? 1080],
    players: IDS.map((id, n) => {
      const p = pj.players[id];
      return { id, team: teams.A?.includes(id) ? "A" : teams.B?.includes(id) ? "B" : p.team ?? null,
        appearance: p.appearance ?? null, colour: p.colours?.torso ?? null, box: frame.boxes[n] };
    }),
    naming: pj.naming?.method ?? null,
  };
}

module.exports = { playerCheck, pickFrame, sampleAt, startLineup, lineupAtStart, SPREAD };
