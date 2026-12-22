// Video upload for the Add match wizard: chunked and resumable (2-3 GB over Wi-Fi from a phone), then a
// `new` request to the worker (docs/WORKER.md). Files live under the repo, where the pipeline expects
// source videos: assets/uploads/<upload id>/<file name> ($PADEL_UPLOAD_DIR overrides the folder: tests).
//
//   POST /api/uploads                {name, size, title?, astra?} -> the upload (a new one, or the unfinished
//                                    or finished upload of the same file name and size: resume, no duplicate)
//   GET  /api/uploads/<id>           the upload: {id, name, size, received, complete, video, request, match, error}
//   PUT  /api/uploads/<id>?offset=N  one chunk (Content-Type application/octet-stream, at most CHUNK_MAX bytes),
//                                    appended when N is what the server holds (else 409 with `received`)
//   POST /api/uploads/<id>/submit    a complete upload -> `new` request {video, title, astra}; once, unless the
//                                    worker refused it (e.g. "X is running"): then a fresh request
//
// Disk: a new upload needs its size plus what every unfinished upload still has to receive, plus FREE_MARGIN,
// free; each chunk needs its own length plus FREE_MARGIN (else 507). An unfinished upload that got no chunk
// for EXPIRE_DAYS ($PADEL_UPLOAD_EXPIRE_DAYS) is deleted (its folder) at server start and on every create;
// finished uploads are the matches' source videos and stay.
//
// The server holds `received` = the size of the .part file, so an interrupted chunk keeps what arrived and
// the client resumes from there. When the last byte arrives the .part file is renamed to its name. The
// worker probes the file (ffprobe) when it takes the request; a file it cannot read is its error, shown
// by GET (`error`). `match`: the job whose video is this file (the worker names the match).
"use strict";
const crypto = require("node:crypto");
const fs = require("node:fs");
const fsp = require("node:fs/promises");
const path = require("node:path");
const { pipeline } = require("node:stream/promises");
const { Transform } = require("node:stream");
const { REPO, atomicWrite, exists, inside, readJson, withLock } = require("../lib/files.js");
const { send, readJsonBody, isObject } = require("../lib/http.js");
const { writeRefused, clientLabel } = require("../lib/policy.js");
const queue = require("../lib/queue.js");

const VIDEO_EXT = new Set([".mp4", ".mov", ".m4v", ".mkv", ".avi", ".ts", ".mts", ".m2ts", ".webm"]);
const CHUNK_MAX = 64 * 1024 * 1024;           // one PUT; the client sends web/js/wizard/upload.js CHUNK (8 MB)
const SIZE_MAX = 40 * 1024 ** 3;              // a 90 min 1080p50 recording is ~3 GB
const FREE_MARGIN = 2 * 1024 ** 3;            // keep this much disk free after the upload
const EXPIRE_DAYS = Number(process.env.PADEL_UPLOAD_EXPIRE_DAYS) || 7;
const UPLOAD_ID = /^u\d{8}-\d{6}-[0-9a-f]{6}$/;
const META = "upload.json";

const uploadRoot = () => path.resolve(process.env.PADEL_UPLOAD_DIR || path.join(REPO, "assets", "uploads"));

/** A safe file name from the client's: its base name, odd characters replaced; null if nothing is left. */
function safeName(name) {
  const base = String(name ?? "").split(/[\\/]/).pop().normalize("NFC").replace(/[^\w.\-+() ]/g, "_").replace(/^[.\s]+/, "").slice(-180);
  return base && path.extname(base) && path.basename(base, path.extname(base)) ? base : null;
}

const newId = (d = new Date()) => `u${d.toISOString().slice(0, 19).replace(/-/g, "").replace("T", "-").replace(/:/g, "")}-${crypto.randomBytes(3).toString("hex")}`;
const dirOf = (id) => path.join(uploadRoot(), id);
const partOf = (meta) => path.join(dirOf(meta.id), `.${meta.name}.part`);
const fileOf = (meta) => path.join(dirOf(meta.id), meta.name);
/** The path the worker gets: repo-relative when the file is inside the repo. */
const videoPath = (meta) => (inside(REPO, fileOf(meta)) ? path.relative(REPO, fileOf(meta)) : fileOf(meta));

async function readMeta(id) {
  if (!UPLOAD_ID.test(id)) return null;
  const m = await readJson(path.join(dirOf(id), META));
  return isObject(m) && m.id === id ? m : null;
}
const saveMeta = (meta) => atomicWrite(dirOf(meta.id), META, JSON.stringify(meta, null, 1) + "\n");

async function received(meta) {
  if (meta.complete_at) return meta.size;
  try { return (await fsp.stat(partOf(meta))).size; } catch { return 0; }
}

const realpath = (p) => fsp.realpath(p).catch(() => path.resolve(p));

/** What became of a submitted upload: the job whose video is this file, a pending request, or the worker's error. */
async function outcome(meta) {
  if (!meta.request) return { match: null, pending: false, error: null };
  const file = await realpath(fileOf(meta));
  for (const j of await queue.allJobs(path.join(REPO, "work"))) {
    if (j.video && (await realpath(j.video)) === file) return { match: j.match, pending: false, error: null };
  }
  if ((await queue.pending()).some((r) => r.name === meta.request)) return { match: null, pending: true, error: null };
  const [done] = await queue.recentOutcomes((o) => o.request === meta.request, { limit: 1 });
  return { match: null, pending: false, error: done && !done.ok ? done.error : null };
}

async function describe(meta) {
  const got = await received(meta);
  return { id: meta.id, name: meta.name, size: meta.size, title: meta.title ?? null, astra: meta.astra !== false,
    received: got, complete: Boolean(meta.complete_at), created_at: meta.created_at, video: videoPath(meta),
    request: meta.request ?? null, chunk_max: CHUNK_MAX, ...(await outcome(meta)) };
}

async function allMeta() {
  let names = [];
  try { names = await fsp.readdir(uploadRoot()); } catch { return []; }
  return (await Promise.all(names.filter((n) => UPLOAD_ID.test(n)).map(readMeta))).filter(Boolean);
}

const freeBytes = () => fsp.statfs(uploadRoot()).then((s) => s.bavail * s.bsize, () => Infinity);
const tooFull = (free) => [507, `Not enough disk space: ${(free / 1e9).toFixed(1)} GB free`];

/** Bytes the unfinished uploads still have to receive. */
async function stillToCome(metas) {
  let n = 0;
  for (const m of metas) if (!m.complete_at) n += Math.max(0, m.size - (await received(m)));
  return n;
}

/** Delete unfinished uploads with no chunk for EXPIRE_DAYS (their folder); returns their ids. */
async function expireStale(now = Date.now()) {
  const gone = [];
  for (const meta of await allMeta()) {
    if (meta.complete_at) continue;
    await withLock(`upload/${meta.id}`, async () => {
      const last = await fsp.stat(partOf(meta)).catch(() => fsp.stat(path.join(dirOf(meta.id), META))).then((st) => st.mtimeMs, () => now);
      if (now - last < EXPIRE_DAYS * 86400e3 || (await readMeta(meta.id))?.complete_at) return;
      await fsp.rm(dirOf(meta.id), { recursive: true, force: true });
      gone.push(meta.id);
    });
  }
  return gone;
}

async function create(req, res) {
  const { body, error } = await readJsonBody(req);
  if (error) return send(res, ...error);
  if (!isObject(body)) return send(res, 400, "Expected an object");
  const name = safeName(body.name);
  if (!name || !VIDEO_EXT.has(path.extname(name).toLowerCase())) {
    return send(res, 400, `Not a video file name (expected ${[...VIDEO_EXT].join(" ")})`);
  }
  if (!(Number.isInteger(body.size) && body.size > 0 && body.size <= SIZE_MAX)) return send(res, 400, "size must be the file's size in bytes");
  if (body.title !== undefined && !(typeof body.title === "string" && body.title.length <= 200)) return send(res, 400, "Bad title");
  if (body.astra !== undefined && typeof body.astra !== "boolean") return send(res, 400, "astra must be true or false");
  return withLock("uploads", async () => {
    await expireStale();
    const metas = await allMeta();
    const same = metas.find((m) => m.name === name && m.size === body.size);
    if (same) return send(res, 200, await describe(same));
    await fsp.mkdir(uploadRoot(), { recursive: true });
    const free = await freeBytes();
    if (free < body.size + (await stillToCome(metas)) + FREE_MARGIN) return send(res, ...tooFull(free));
    const meta = { id: newId(), name, size: body.size, title: body.title?.trim() || null, astra: body.astra !== false,
      created_at: queue.localIso(), by: clientLabel(req) };
    await fsp.mkdir(dirOf(meta.id), { recursive: true });
    await saveMeta(meta);
    send(res, 201, await describe(meta));
  });
}

/** Count the bytes going through, and fail past `limit`. */
function counter(limit) {
  const t = new Transform({
    transform(chunk, _enc, cb) {
      t.bytes += chunk.length;
      cb(t.bytes > limit ? Object.assign(new Error("chunk larger than announced"), { status: 413 }) : null, chunk);
    },
  });
  t.bytes = 0;
  return t;
}

async function putChunk(req, res, meta, offset) {
  const len = Number(req.headers["content-length"]);
  if (!Number.isInteger(len) || len <= 0) return send(res, 411, "Content-Length required");
  if (len > CHUNK_MAX) return send(res, 413, `A chunk is at most ${CHUNK_MAX} bytes`);
  return withLock(`upload/${meta.id}`, async () => {
    const fresh = (await readMeta(meta.id)) ?? meta;
    const have = await received(fresh);
    if (fresh.complete_at) return send(res, 409, { error: "upload complete", received: have });
    if (offset !== have) return send(res, 409, { error: `offset ${offset} != received ${have}`, received: have });
    if (have + len > fresh.size) return send(res, 413, "chunk goes past the announced size");
    const free = await freeBytes();
    if (free < len + FREE_MARGIN) return send(res, ...tooFull(free));
    const c = counter(len);
    try {
      await pipeline(req, c, fs.createWriteStream(partOf(fresh), { flags: "a" }));
    } catch (e) {
      // The client went away mid-chunk (or sent too much): what arrived stays; the client resumes at `received`.
      const status = e.status ?? (e.code === "ENOSPC" ? 507 : 400);
      if (!res.destroyed && !res.headersSent) send(res, status, { error: e.message, received: await received(fresh) });
      return;
    }
    let got = await received(fresh);
    if (got === fresh.size) {
      await fsp.rename(partOf(fresh), fileOf(fresh));
      fresh.complete_at = queue.localIso();
      await saveMeta(fresh);
      got = fresh.size;
    }
    send(res, 200, { received: got, complete: Boolean(fresh.complete_at) });
  });
}

async function submit(req, res, meta) {
  const { body, error } = await readJsonBody(req);
  if (error) return send(res, ...error);
  return withLock(`upload/${meta.id}`, async () => {
    const fresh = (await readMeta(meta.id)) ?? meta;
    if (!fresh.complete_at) return send(res, 409, "The upload is not complete");
    // Once; again only after the worker refused the request (its outcome is an error), e.g. "X is running".
    if (!fresh.request || (await outcome(fresh)).error) {
      const title = typeof body?.title === "string" && body.title.trim() ? body.title.trim().slice(0, 200) : fresh.title;
      const astra = typeof body?.astra === "boolean" ? body.astra : fresh.astra !== false;
      if (fresh.request) (fresh.refused ??= []).push(fresh.request);
      fresh.request = await queue.submit("new", { video: videoPath(fresh), title: title || undefined, astra }, clientLabel(req));
      await saveMeta(fresh);
    }
    send(res, 200, await describe(fresh));
  });
}

async function handle(req, res, urlPath) {
  const m = /^\/api\/uploads(?:\/([^/]+))?(\/submit)?$/.exec(urlPath);
  if (!m) return send(res, 404, "Not found");
  const [, id, sub] = m;
  if (!id) {
    if (req.method === "GET") return send(res, 200, await Promise.all((await allMeta()).map(describe)), { "Cache-Control": "no-store" });
    if (req.method !== "POST") return send(res, 405, "Method not allowed", { Allow: "GET, POST" });
    const refused = writeRefused(req);
    return refused ? send(res, ...refused) : create(req, res);
  }
  if (!UPLOAD_ID.test(id)) return send(res, 400, "Bad upload id");
  const meta = await readMeta(id);
  if (!meta) return send(res, 404, "No such upload");
  if (sub) {
    if (req.method !== "POST") return send(res, 405, "Method not allowed", { Allow: "POST" });
    const refused = writeRefused(req);
    return refused ? send(res, ...refused) : submit(req, res, meta);
  }
  if (req.method === "GET") return send(res, 200, await describe(meta), { "Cache-Control": "no-store" });
  if (req.method !== "PUT") return send(res, 405, "Method not allowed", { Allow: "GET, PUT" });
  const refused = writeRefused(req, { type: "application/octet-stream" });
  if (refused) return send(res, ...refused);
  const offset = Number(new URL(req.url, "http://x").searchParams.get("offset"));
  if (!Number.isInteger(offset) || offset < 0) return send(res, 400, "offset must be a whole number");
  return putChunk(req, res, meta, offset);
}

module.exports = { handle, safeName, expireStale, VIDEO_EXT, CHUNK_MAX };
