// Padel Video Coach dev server. No dependencies.
//
//   node src/server.js          (PORT, HOST env vars optional; default 3000 on 127.0.0.1)
//   HOST=0.0.0.0 node src/server.js   opt in to serving the LAN (read-only for other hosts);
//                               the Docker `web` service (compose.yaml) runs this way, with host networking
//
// Routes
//   GET   /                         web/ (static app)
//   GET   /data/**                  data/ (match.json, tracks.json, overrides.json)
//   GET   /data/<id>/overrides.json 204 (no body) when the match has no overrides yet: "nothing
//                                   to apply" is a normal answer, not a missing file
//   GET   /work/**                  work/ (proxy videos etc.), read-only
//   GET   /api/matches              [{id, title, recorded_at, rallies, synthetic, pipeline}] for every
//                                   data/<id>/match.json (pipeline: it has a match_config.json)
//   PUT   /data/<id>/overrides.json replace user corrections (If-Match: <etag> optional, 412 on conflict)
//   PATCH /data/<id>/overrides.json merge a patch into them server-side (no lost updates)
//   GET   /api/status[?match=<id>]  pipeline state (`pipeline/run.py status --json`): per-stage state,
//                                   coverage, Astra usage; without match: the matches with a config
//   PUT   /data/<id>/calibration_points.json  court landmarks clicked in /calibrate.html
//                                   ({image_size: [w, h], points: {name: [u, v]}}; needs match_config.json)
//
// Every static route supports HEAD, HTTP Range (206) and If-Modified-Since (304), so
// <video> can seek and reloads don't re-download big JSON.
// Requests whose Host header is not a loopback name are refused (DNS-rebinding guard),
// unless HOST opts in to the LAN. Writes need a loopback client, a loopback Host, a
// same-origin (or absent) Origin and Content-Type: application/json.
"use strict";
const http = require("node:http");
const { execFile } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const fsp = require("node:fs/promises");
const path = require("node:path");

const PORT = Number(process.env.PORT) || 3000;
const HOST = process.env.HOST || "127.0.0.1";
const LAN = !["127.0.0.1", "localhost", "::1"].includes(HOST);
const REPO = path.resolve(__dirname, "..");
const MOUNTS = [
  // [url prefix, directory]; first match wins, so "/" goes last.
  ["/data/", path.join(REPO, "data")],
  ["/work/", path.join(REPO, "work")],
  ["/", path.join(REPO, "web")],
];
const MATCH_ID = /^[a-z0-9][a-z0-9_-]*$/;
const MAX_BODY = 4 * 1024 * 1024;

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".ico": "image/x-icon",
  ".mp4": "video/mp4",
  ".webm": "video/webm",
  ".csv": "text/csv; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
  ".md": "text/markdown; charset=utf-8",
  ".wav": "audio/wav",
  ".woff2": "font/woff2",
};

function send(res, status, body, headers = {}) {
  const buf = typeof body === "string" || Buffer.isBuffer(body) ? body : JSON.stringify(body);
  res.writeHead(status, {
    "Content-Type": typeof body === "object" && !Buffer.isBuffer(body) ? TYPES[".json"] : "text/plain; charset=utf-8",
    "Content-Length": Buffer.byteLength(buf),
    ...headers,
  });
  res.end(buf);
}

/** Map a URL path to a file inside one of the mounts, or null if it escapes the mount. */
function resolvePath(urlPath) {
  for (const [prefix, dir] of MOUNTS) {
    if (!urlPath.startsWith(prefix)) continue;
    let rel = urlPath.slice(prefix.length);
    if (rel === "" || rel.endsWith("/")) rel += "index.html";
    const file = path.resolve(dir, "." + path.sep + rel);
    if (file !== dir && !file.startsWith(dir + path.sep)) return null;
    return file;
  }
  return null;
}

async function serveStatic(req, res, urlPath) {
  const file = resolvePath(urlPath);
  if (!file) return send(res, 403, "Forbidden");
  let st;
  try {
    st = await fsp.stat(file);
    // Refuse symlinks that point outside the repo.
    const real = await fsp.realpath(file);
    if (!real.startsWith(REPO + path.sep)) return send(res, 403, "Forbidden");
  } catch {
    return send(res, 404, "Not found");
  }
  if (!st.isFile()) return send(res, 404, "Not found");

  const type = TYPES[path.extname(file).toLowerCase()] || "application/octet-stream";
  const headers = {
    "Content-Type": type,
    "Accept-Ranges": "bytes",
    "Last-Modified": st.mtime.toUTCString(),
    // Data and code change while developing; media is big and immutable-ish.
    "Cache-Control": type.startsWith("video/") ? "public, max-age=3600" : "no-cache",
  };

  // overrides.json is small and edited concurrently: give it a content ETag for PUT If-Match.
  if (path.basename(file) === "overrides.json") headers.ETag = etagOf(await fsp.readFile(file, "utf8"));

  const ims = Date.parse(req.headers["if-modified-since"] ?? "");
  if (!req.headers.range && Number.isFinite(ims) && Math.floor(st.mtimeMs / 1000) * 1000 <= ims) {
    res.writeHead(304, { "Last-Modified": headers["Last-Modified"], "Cache-Control": headers["Cache-Control"] });
    return res.end();
  }

  let start = 0, end = st.size - 1, status = 200;
  const range = req.headers.range;
  // Multi-range requests ("bytes=0-1,5-6") are allowed by RFC 9110 to be answered with
  // the whole file (200), which is simpler than multipart/byteranges.
  if (range && !range.includes(",")) {
    const m = /^bytes=(\d*)-(\d*)$/.exec(range.trim());
    if (!m || (m[1] === "" && m[2] === "")) {
      return send(res, 416, "Range Not Satisfiable", { "Content-Range": `bytes */${st.size}` });
    }
    if (m[1] === "") {                       // suffix range: last N bytes
      start = Math.max(0, st.size - Number(m[2]));
    } else {
      start = Number(m[1]);
      if (m[2] !== "") end = Math.min(end, Number(m[2]));
    }
    if (start > end || start >= st.size) {
      return send(res, 416, "Range Not Satisfiable", { "Content-Range": `bytes */${st.size}` });
    }
    status = 206;
    headers["Content-Range"] = `bytes ${start}-${end}/${st.size}`;
  }
  headers["Content-Length"] = st.size === 0 ? 0 : end - start + 1;
  res.writeHead(status, headers);
  if (req.method === "HEAD" || st.size === 0) return res.end();
  const stream = fs.createReadStream(file, { start, end });
  stream.on("error", () => res.destroy());
  res.on("close", () => stream.destroy());
  stream.pipe(res);
}

const exists = (file) => fsp.access(file).then(() => true, () => false);

/**
 * GET / HEAD of data/<id>/overrides.json: the file, or 204 when the match exists but nobody has
 * corrected anything yet (the app then applies no override layer, without a failed request).
 */
async function readOverrides(req, res, id, urlPath) {
  const dir = path.join(REPO, "data", id);
  if (MATCH_ID.test(id) && !(await exists(path.join(dir, "overrides.json"))) && await exists(path.join(dir, "match.json"))) {
    res.writeHead(204, { "Cache-Control": "no-cache" });
    return res.end();
  }
  return serveStatic(req, res, urlPath);
}

async function listMatches(res) {
  // Only folders that hold a readable match.json are listed (a calibration-only folder is not a match).
  const dataDir = path.join(REPO, "data");
  const out = [];
  let dirs = [];
  try { dirs = await fsp.readdir(dataDir, { withFileTypes: true }); } catch { /* no data yet */ }
  for (const d of dirs) {
    if (!d.isDirectory() || !MATCH_ID.test(d.name)) continue;
    try {
      const m = JSON.parse(await fsp.readFile(path.join(dataDir, d.name, "match.json"), "utf8"));
      out.push({
        id: d.name,
        title: m.title ?? d.name,
        recorded_at: m.recorded_at ?? null,
        rallies: Array.isArray(m.rallies) ? m.rallies.length : null,
        synthetic: Boolean(m.ext?.synthetic),
        pipeline: await exists(path.join(dataDir, d.name, "match_config.json")),
      });
    } catch { /* no or broken match.json: skip */ }
  }
  // Real matches first (newest first), synthetic data last.
  out.sort((a, b) => (a.synthetic - b.synthetic) || String(b.recorded_at).localeCompare(String(a.recorded_at)));
  send(res, 200, out);
}

function isLoopback(req) {
  const a = req.socket.remoteAddress || "";
  return a === "127.0.0.1" || a === "::1" || a === "::ffff:127.0.0.1";
}

const LOOPBACK_NAMES = new Set(["localhost", "127.0.0.1", "[::1]"]);

/** Host name (lower case, without port) of a Host header or an origin URL's host. */
function hostName(host) {
  const m = /^(\[[^\]]*\]|[^:]*)(?::\d+)?$/.exec(String(host ?? "").trim().toLowerCase());
  return m ? m[1] : "";
}

/** DNS-rebinding guard: a page on evil.example resolving to 127.0.0.1 sends Host: evil.example. */
function hostAllowed(req) {
  return LAN || LOOPBACK_NAMES.has(hostName(req.headers.host));
}

/** Checks shared by PUT and PATCH. Returns an error [status, message] or null. */
function writeRefused(req) {
  if (!isLoopback(req) || !LOOPBACK_NAMES.has(hostName(req.headers.host))) {
    return [403, "Changes can only be saved from localhost"];
  }
  const origin = req.headers.origin;
  if (origin !== undefined) {
    let o;
    try { o = new URL(origin); } catch { return [403, "Bad Origin"]; }
    if (o.host.toLowerCase() !== String(req.headers.host).toLowerCase()) return [403, "Cross-origin write refused"];
  }
  const type = String(req.headers["content-type"] ?? "").split(";")[0].trim().toLowerCase();
  if (type !== "application/json") return [415, "Content-Type must be application/json"];
  return null;
}

async function readJsonBody(req) {
  const chunks = [];
  let size = 0;
  for await (const c of req) {
    size += c.length;
    if (size > MAX_BODY) return { error: [413, "Too large"] };
    chunks.push(c);
  }
  try { return { body: JSON.parse(Buffer.concat(chunks).toString("utf8")) }; }
  catch { return { error: [400, "Invalid JSON"] }; }
}

const etagOf = (text) => `"${crypto.createHash("sha1").update(text).digest("hex").slice(0, 20)}"`;

/** RFC 7386 merge that keeps nulls (same as mergePatch(..., {keepNulls: true}) in model.js),
 *  so a "delete this record" instruction in an override layer survives the merge. */
function mergeKeepNulls(target, patch) {
  if (patch === null || typeof patch !== "object" || Array.isArray(patch)) return patch;
  const out = target && typeof target === "object" && !Array.isArray(target) ? { ...target } : {};
  for (const [k, v] of Object.entries(patch)) out[k] = v === null ? null : mergeKeepNulls(out[k], v);
  return out;
}

// Writes to one match's overrides.json are serialised, so two quick edits cannot interleave.
const locks = new Map();
function withLock(id, fn) {
  const prev = locks.get(id) ?? Promise.resolve();
  const next = prev.then(fn, fn);
  const tail = next.catch(() => {});
  locks.set(id, tail);
  tail.then(() => { if (locks.get(id) === tail) locks.delete(id); });
  return next;
}

/**
 * The common start of a write to data/<id>/: refuse a cross-origin or non-JSON request, check the
 * match id and that data/<id>/<requires> exists, read the JSON body. Returns { dir, body }, or
 * null once the error response is sent.
 */
async function beginWrite(req, res, id, requires, missing) {
  const refused = writeRefused(req);
  if (refused) { send(res, ...refused); return null; }
  if (!MATCH_ID.test(id)) { send(res, 400, "Bad match id"); return null; }
  const dir = path.join(REPO, "data", id);
  try { await fsp.access(path.join(dir, requires)); } catch { send(res, 404, missing); return null; }
  const { body, error } = await readJsonBody(req);
  if (error) { send(res, ...error); return null; }
  return { dir, body };
}

let tmpSeq = 0;   // atomicWrite's temp file counter
/** Write dir/name atomically: a uniquely named temp file in the same folder, then rename. */
async function atomicWrite(dir, name, text) {
  const tmp = path.join(dir, `.${path.basename(name, ".json")}.${process.pid}.${++tmpSeq}.${crypto.randomBytes(4).toString("hex")}.tmp`);
  await fsp.writeFile(tmp, text);
  await fsp.rename(tmp, path.join(dir, name));
}

async function writeOverrides(req, res, id, method) {
  const begun = await beginWrite(req, res, id, "match.json", "No such match");
  if (!begun) return;
  const { dir, body } = begun;
  if (!body || typeof body !== "object" || Array.isArray(body)) return send(res, 400, "Expected an object");

  return withLock(id, async () => {
    const file = path.join(dir, "overrides.json");
    let curText = null;
    try { curText = await fsp.readFile(file, "utf8"); } catch { /* none yet */ }
    const ifMatch = req.headers["if-match"];
    if (ifMatch && ifMatch !== "*" && ifMatch !== (curText === null ? '"none"' : etagOf(curText))) {
      return send(res, 412, "overrides.json changed since you read it");
    }
    let next = body;
    if (method === "PATCH") {
      let cur = {};
      if (curText !== null) {
        try { cur = JSON.parse(curText); } catch { return send(res, 409, "overrides.json is not valid JSON; fix it by hand first"); }
      }
      next = mergeKeepNulls(cur, body);
    }
    next.schema ??= "padel-overrides/1";
    next.match_id = id;
    const text = JSON.stringify(next, null, 2) + "\n";
    await atomicWrite(dir, "overrides.json", text);
    send(res, 200, { ok: true, etag: etagOf(text) }, { ETag: etagOf(text) });
  });
}

// Landmark names pipeline/calib_setup.py knows (LANDMARKS there); web/js/calibrate.js offers the
// same list (tests/server/run.mjs checks the two JS lists match).
const LANDMARKS = new Set(["far_left_corner", "far_right_corner", "far_service_left", "far_service_right", "far_T",
  "net_post_left_base", "net_post_right_base", "near_service_left", "near_service_right", "near_T",
  "near_left_corner", "near_right_corner"]);

// calibration_points.json "status": "proposed" by the AI first pass (pipeline/calib_ai.py), "confirmed" by a
// person on the calibration page (pipeline/calib_setup.py guides refuses a proposal).
const POINT_STATUS = new Set(["proposed", "confirmed"]);

/** Validate a calibration_points.json body; returns an error message or null. */
function badPoints(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) return "Expected an object";
  const size = body.image_size;
  if (!Array.isArray(size) || size.length !== 2 || !size.every((v) => Number.isInteger(v) && v > 0 && v <= 10000)) return "image_size must be [w, h]";
  const pts = body.points;
  if (!pts || typeof pts !== "object" || Array.isArray(pts)) return "points must be an object";
  for (const [k, v] of Object.entries(pts)) {
    if (!LANDMARKS.has(k)) return `unknown landmark ${k}`;
    if (v === null) continue;
    if (!Array.isArray(v) || v.length !== 2 || !v.every(Number.isFinite)) return `${k} must be [u, v]`;
    if (v[0] < 0 || v[1] < 0 || v[0] > size[0] || v[1] > size[1]) return `${k} lies outside the image`;
  }
  if (body.status !== undefined && !POINT_STATUS.has(body.status)) return `status must be one of ${[...POINT_STATUS].join(", ")}`;
  return null;
}

async function writeCalibrationPoints(req, res, id) {
  const begun = await beginWrite(req, res, id, "match_config.json", "No such match (no match_config.json)");
  if (!begun) return;
  const { dir, body } = begun;
  const bad = badPoints(body);
  if (bad) return send(res, 400, bad);
  const doc = { image_size: body.image_size, points: Object.fromEntries(Object.entries(body.points).filter(([, v]) => v !== null)),
                saved: new Date().toISOString(), source: "web/calibrate.html" };
  if (body.status) doc.status = body.status;
  return withLock(`${id}/calibration_points`, async () => {
    // keep the AI first pass's record (its raw answer and score) when a person confirms its proposal
    const prev = await fsp.readFile(path.join(dir, "calibration_points.json"), "utf8").then(JSON.parse).catch(() => null);
    if (prev?.ai) doc.ai = prev.ai;
    const text = JSON.stringify(doc, null, 1) + "\n";
    await atomicWrite(dir, "calibration_points.json", text);
    send(res, 200, { ok: true, points: Object.keys(doc.points).length });
  });
}

/** Pipeline status from the stage table's single owner, pipeline/run.py (stdlib Python, fast). */
// One python run per match at a time, its result reused for STATUS_TTL_MS: the status takes a
// few seconds of CPU and must not be a way for a page to load the machine.
const STATUS_TTL_MS = 3000;
const statusRuns = new Map();     // key -> {at, promise}

function runStatus(match) {
  const key = match ?? "";
  const hit = statusRuns.get(key);
  if (hit && (hit.pending || Date.now() - hit.at < STATUS_TTL_MS)) return hit.promise;
  const args = [path.join(REPO, "pipeline", "run.py"), "status", "--json", ...(match ? ["--match", match] : [])];
  const entry = { at: 0, pending: true };
  entry.promise = new Promise((resolve) => {
    execFile(process.env.PYTHON || "python3", args, { cwd: REPO, timeout: 20000, maxBuffer: 8 * 1024 * 1024 }, (err, stdout, stderr) => {
      entry.pending = false; entry.at = Date.now();
      if (err) return resolve([500, `pipeline status failed: ${String(stderr || err.message).slice(-400)}`]);
      try { resolve([200, JSON.parse(stdout)]); } catch { resolve([500, "pipeline status: bad JSON"]); }
    });
  });
  statusRuns.set(key, entry);
  return entry.promise;
}

async function pipelineStatus(req, res, match) {
  if (req.headers["sec-fetch-site"] === "cross-site") return send(res, 403, "Cross-site request refused");
  if (match !== null && !MATCH_ID.test(match)) return send(res, 400, "Bad match id");
  if (match) {
    try { await fsp.access(path.join(REPO, "data", match, "match_config.json")); } catch { return send(res, 404, "No such match (no match_config.json)"); }
  }
  const [code, body] = await runStatus(match);
  send(res, code, body, { "Cache-Control": "no-store" });
}

const server = http.createServer(async (req, res) => {
  try {
    let urlPath;
    try { urlPath = decodeURIComponent(new URL(req.url, "http://x").pathname); }
    catch { return send(res, 400, "Bad URL"); }
    if (urlPath.includes("\0")) return send(res, 400, "Bad URL");
    if (!hostAllowed(req)) return send(res, 403, "Unknown Host");

    if (urlPath === "/api/matches" && (req.method === "GET" || req.method === "HEAD")) return await listMatches(res);
    if (urlPath === "/api/status" && req.method === "GET") return await pipelineStatus(req, res, new URL(req.url, "http://x").searchParams.get("match"));
    const cp = /^\/data\/([^/]+)\/calibration_points\.json$/.exec(urlPath);
    if (cp && req.method === "PUT") return await writeCalibrationPoints(req, res, cp[1]);
    const ov = /^\/data\/([^/]+)\/overrides\.json$/.exec(urlPath);
    if (ov && (req.method === "PUT" || req.method === "PATCH")) return await writeOverrides(req, res, ov[1], req.method);
    if (ov && (req.method === "GET" || req.method === "HEAD")) return await readOverrides(req, res, ov[1], urlPath);
    if (req.method !== "GET" && req.method !== "HEAD") return send(res, 405, "Method not allowed", { Allow: "GET, HEAD" });
    await serveStatic(req, res, urlPath);
  } catch (err) {
    console.error(err);
    if (!res.headersSent) send(res, 500, "Server error");
  }
});

server.listen(PORT, HOST, () => {
  const { address, port } = server.address();
  const shown = address.includes(":") ? `[${address}]` : address;
  console.log(`Padel Video Coach on http://${LAN ? shown : "localhost"}:${port}` +
              (LAN ? "  (LAN: anyone on this network can read data/ and work/)" : ""));
});
