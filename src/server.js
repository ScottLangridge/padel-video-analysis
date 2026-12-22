// Padel Video Coach dev server. No dependencies.
//
//   node src/server.js          (PORT, HOST env vars optional; default 3000 on 127.0.0.1)
//   HOST=0.0.0.0 node src/server.js   opt in to serving the LAN (writes from LAN / tailnet devices, src/lib/policy.js);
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
//   /api/matches                    src/api/matches.js (also matches still being processed)
//   /api/uploads/**                 src/api/uploads.js (chunked, resumable video upload -> `new` request)
//   /api/jobs/**                    src/api/jobs.js (worker job status, requests, match facts, player check)
//
// Every static route supports HEAD, HTTP Range (206) and If-Modified-Since (304), so
// <video> can seek and reloads don't re-download big JSON.
// Who may read and write: src/lib/policy.js (one place; docs/WEB.md "Who may write").
"use strict";
const http = require("node:http");
const { execFile } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const fsp = require("node:fs/promises");
const path = require("node:path");
const { TYPES, send, readJsonBody } = require("./lib/http.js");
const { REPO, MATCH_ID, exists, atomicWrite, withLock } = require("./lib/files.js");
const { HOST, LAN, hostAllowed, writeRefused } = require("./lib/policy.js");
const matchesApi = require("./api/matches.js");
const uploadsApi = require("./api/uploads.js");
const jobsApi = require("./api/jobs.js");

const PORT = Number(process.env.PORT) || 3000;
const MOUNTS = [
  // [url prefix, directory]; first match wins, so "/" goes last.
  ["/data/", path.join(REPO, "data")],
  ["/work/", path.join(REPO, "work")],
  ["/", path.join(REPO, "web")],
];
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

/**
 * GET / HEAD of data/<id>/overrides.json: the file, or 204 when the match exists (match.json, or
 * match_config.json while it is being processed: the wizard names the players) but nobody has
 * corrected anything yet (the app then applies no override layer, without a failed request).
 */
async function readOverrides(req, res, id, urlPath) {
  const dir = path.join(REPO, "data", id);
  if (MATCH_ID.test(id) && !(await exists(path.join(dir, "overrides.json"))) 
      && (await exists(path.join(dir, "match.json")) || await exists(path.join(dir, "match_config.json")))) {
    res.writeHead(204, { "Cache-Control": "no-cache" });
    return res.end();
  }
  return serveStatic(req, res, urlPath);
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

/**
 * The common start of a write to data/<id>/: refuse a cross-origin or non-JSON request, check the
 * match id and that data/<id>/<requires> exists (one of them, for a list), read the JSON body. Returns { dir, body }, or
 * null once the error response is sent.
 */
async function beginWrite(req, res, id, requires, missing) {
  const refused = writeRefused(req);
  if (refused) { send(res, ...refused); return null; }
  if (!MATCH_ID.test(id)) { send(res, 400, "Bad match id"); return null; }
  const dir = path.join(REPO, "data", id);
  const found = await Promise.all([requires].flat().map((f) => exists(path.join(dir, f))));
  if (!found.some(Boolean)) { send(res, 404, missing); return null; }
  const { body, error } = await readJsonBody(req);
  if (error) { send(res, ...error); return null; }
  return { dir, body };
}

async function writeOverrides(req, res, id, method) {
  // The wizard names the players before match.json exists: a match_config.json is enough.
  const begun = await beginWrite(req, res, id, ["match.json", "match_config.json"], "No such match");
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
  // The calibration points' state (pipeline/calib_status.py points_status: "proposed" = the AI's, not
  // confirmed yet; any other readable file = a person's), so the Pipeline tab does not show a proposal
  // as clicked landmarks.
  if (match && code === 200 && body?.calibration?.points) {
    const doc = await fsp.readFile(path.join(REPO, "data", match, "calibration_points.json"), "utf8").then(JSON.parse, () => null);
    return send(res, code, { ...body, calibration: { ...body.calibration, points_status: doc?.status === "proposed" ? "proposed" : "confirmed" } }, { "Cache-Control": "no-store" });
  }
  send(res, code, body, { "Cache-Control": "no-store" });
}

const server = http.createServer(async (req, res) => {
  try {
    let urlPath;
    try { urlPath = decodeURIComponent(new URL(req.url, "http://x").pathname); }
    catch { return send(res, 400, "Bad URL"); }
    if (urlPath.includes("\0")) return send(res, 400, "Bad URL");
    if (!hostAllowed(req)) return send(res, 403, "Unknown Host");

    if (urlPath === "/api/matches" && (req.method === "GET" || req.method === "HEAD")) return await matchesApi.list(res);
    if (urlPath.startsWith("/api/uploads")) return await uploadsApi.handle(req, res, urlPath);
    if (urlPath.startsWith("/api/jobs")) return await jobsApi.handle(req, res, urlPath);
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
              (LAN ? "  (LAN: anyone on this network can read data/ and work/; LAN / tailnet devices can save, src/lib/policy.js)" : ""));
  uploadsApi.expireStale().then((ids) => { if (ids.length) console.log(`Deleted ${ids.length} abandoned upload(s): ${ids.join(", ")}`); },
    (e) => console.error(`upload expiry: ${e.message}`));
});
