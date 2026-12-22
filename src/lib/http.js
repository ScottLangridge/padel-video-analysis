// HTTP helpers shared by src/server.js and the API modules (src/api/*.js): content types, a JSON or
// text answer, a size-limited JSON body.
"use strict";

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
  ".log": "text/plain; charset=utf-8",
  ".wav": "audio/wav",
  ".woff2": "font/woff2",
};

/** JSON body limit of every write except an upload chunk (src/api/uploads.js has its own). */
const MAX_BODY = 4 * 1024 * 1024;

function send(res, status, body, headers = {}) {
  const buf = typeof body === "string" || Buffer.isBuffer(body) ? body : JSON.stringify(body);
  res.writeHead(status, {
    "Content-Type": typeof body === "object" && !Buffer.isBuffer(body) ? TYPES[".json"] : "text/plain; charset=utf-8",
    "Content-Length": Buffer.byteLength(buf),
    ...headers,
  });
  res.end(buf);
}

/** The request's JSON body: { body } or { error: [status, message] } (over MAX_BODY, not JSON). */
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

const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

module.exports = { TYPES, MAX_BODY, send, readJsonBody, isObject };
