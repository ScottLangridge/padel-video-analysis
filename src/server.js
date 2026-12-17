// Padel Video Coach dev server. No dependencies.
//
//   node src/server.js          (PORT, HOST env vars optional; default 3000, all interfaces)
//
// Routes
//   GET  /                         web/ (static app)
//   GET  /data/**                  data/ (match.json, tracks.json, overrides.json)
//   GET  /work/**                  work/ (proxy videos etc.), read-only
//   GET  /api/matches              [{id, title, recorded_at, rallies}] for every data/<id>/match.json
//   PUT  /data/<id>/overrides.json save user corrections (loopback clients only)
//
// Every static route supports HEAD and HTTP Range (206), so <video> can seek.
"use strict";
const http = require("node:http");
const fs = require("node:fs");
const fsp = require("node:fs/promises");
const path = require("node:path");

const PORT = Number(process.env.PORT) || 3000;
const HOST = process.env.HOST || undefined;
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

  let start = 0, end = st.size - 1, status = 200;
  const range = req.headers.range;
  if (range) {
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

async function listMatches(res) {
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

async function putOverrides(req, res, id) {
  if (!isLoopback(req)) return send(res, 403, "Overrides can only be saved from localhost");
  if (!MATCH_ID.test(id)) return send(res, 400, "Bad match id");
  const dir = path.join(REPO, "data", id);
  try { await fsp.access(path.join(dir, "match.json")); } catch { return send(res, 404, "No such match"); }

  const chunks = [];
  let size = 0;
  for await (const c of req) {
    size += c.length;
    if (size > MAX_BODY) return send(res, 413, "Too large");
    chunks.push(c);
  }
  let body;
  try { body = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch { return send(res, 400, "Invalid JSON"); }
  if (!body || typeof body !== "object" || Array.isArray(body)) return send(res, 400, "Expected an object");
  body.schema ??= "padel-overrides/1";
  body.match_id = id;
  const tmp = path.join(dir, `.overrides.${process.pid}.tmp`);
  await fsp.writeFile(tmp, JSON.stringify(body, null, 2) + "\n");
  await fsp.rename(tmp, path.join(dir, "overrides.json"));
  send(res, 200, { ok: true });
}

const server = http.createServer(async (req, res) => {
  try {
    let urlPath;
    try { urlPath = decodeURIComponent(new URL(req.url, "http://x").pathname); }
    catch { return send(res, 400, "Bad URL"); }
    if (urlPath.includes("\0")) return send(res, 400, "Bad URL");

    if (urlPath === "/api/matches" && (req.method === "GET" || req.method === "HEAD")) return await listMatches(res);
    const ov = /^\/data\/([^/]+)\/overrides\.json$/.exec(urlPath);
    if (ov && req.method === "PUT") return await putOverrides(req, res, ov[1]);
    if (req.method !== "GET" && req.method !== "HEAD") return send(res, 405, "Method not allowed", { Allow: "GET, HEAD" });
    await serveStatic(req, res, urlPath);
  } catch (err) {
    console.error(err);
    if (!res.headersSent) send(res, 500, "Server error");
  }
});

server.listen(PORT, HOST, () => console.log(`Padel Video Coach on http://localhost:${PORT}`));
