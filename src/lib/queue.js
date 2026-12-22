// The web app's side of the worker contract (docs/WORKER.md): write request files, read job records,
// the worker's heartbeat, pending requests and the outcome log. The worker (pipeline/jobs/) owns
// job.json, worker.json and requests.jsonl; the web only reads them. Request files are written
// atomically (a dot-named temp file in work/_queue/requests/, then a rename), as jobs/requests.py submit().
"use strict";
const crypto = require("node:crypto");
const fs = require("node:fs");
const fsp = require("node:fs/promises");
const path = require("node:path");
const { MATCH_ID, atomicWrite, queueDir, readJson, workDir } = require("./files.js");

// request kind -> required fields: the same table as pipeline/jobs/contract.py KINDS (tests/server
// checks the two agree), and what a `confirm` may confirm (CONFIRM_ITEMS there).
const KINDS = {
  new: ["video"],
  run: ["match"],
  approve: ["match"],
  confirm: ["match", "items"],
  retry: ["match"],
  cancel: ["match"],
};
const CONFIRM_ITEMS = ["players", "facts"];
const STATES = ["queued", "running", "needs_you", "waiting_credits", "done", "failed", "cancelled"];
/** A heartbeat older than this means the worker is not running (docs/WORKER.md "Status"). */
const HEARTBEAT_STALE_S = 60;

const requestsDir = () => path.join(queueDir(), "requests");

/** Local time without a zone, like Python's datetime.now().isoformat(timespec="seconds"). */
function localIso(d = new Date()) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

/** None when `req` is a well-formed request, else what is wrong (jobs/requests.py validate). */
function validateRequest(req) {
  if (!req || typeof req !== "object" || !(req.kind in KINDS)) return `unknown request kind; kinds: ${Object.keys(KINDS).join(", ")}`;
  const missing = KINDS[req.kind].filter((f) => !req[f]);
  if (missing.length) return `${req.kind}: missing ${missing.join(", ")}`;
  if (req.match !== undefined && !(typeof req.match === "string" && MATCH_ID.test(req.match))) return "bad match id";
  if (req.kind === "confirm" && !(Array.isArray(req.items) && req.items.length && req.items.every((i) => CONFIRM_ITEMS.includes(i)))) {
    return `confirm: items must be a list of ${CONFIRM_ITEMS.join(", ")}`;
  }
  if (req.kind === "approve") {
    for (const k of ["calls", "input_tokens"]) {
      if (k in req && !(Number.isInteger(req[k]) && req[k] >= 0)) return `approve: ${k} must be a whole number >= 0`;
    }
  }
  if ("astra" in req && typeof req.astra !== "boolean") return "astra must be true or false";
  if ("stage" in req && !(typeof req.stage === "string" && /^[a-z0-9_]{1,40}$/.test(req.stage))) return "retry: bad stage name";
  if ("title" in req && !(typeof req.title === "string" && req.title.length <= 200)) return "title must be a string of at most 200 characters";
  return null;
}

let seq = 0;
/** Name order = submission order: UTC time to the millisecond, a counter, random, the kind. */
function requestName(kind, d = new Date()) {
  const stamp = d.toISOString().replace(/[-:]/g, "").replace(/\.(\d{3})Z$/, (_, ms) => `${ms}${String(++seq % 1000).padStart(3, "0")}Z`);
  return `${stamp}-${crypto.randomBytes(3).toString("hex")}-${kind}.json`;
}

/** Write a request file (any client). Throws for an invalid request (nothing written). Returns its name. */
async function submit(kind, fields, by) {
  const req = { kind, ...Object.fromEntries(Object.entries(fields).filter(([, v]) => v !== undefined && v !== null)), by, at: localIso() };
  const err = validateRequest(req);
  if (err) throw Object.assign(new Error(err), { status: 400 });
  const dir = requestsDir();
  await fsp.mkdir(dir, { recursive: true });
  const name = requestName(kind);
  await atomicWrite(dir, name, JSON.stringify(req, null, 1));
  return name;
}

/** work/<m>/job.json, or null (none, unreadable, or not a job record). */
async function readJob(m) {
  const j = await readJson(path.join(workDir(m), "job.json"));
  return j && typeof j === "object" && STATES.includes(j.state) ? j : null;
}

/** The worker's heartbeat with `online` (heartbeat younger than a minute). */
async function workerStatus(now = Date.now()) {
  const w = await readJson(path.join(queueDir(), "worker.json"));
  if (!w) return { online: false, heartbeat_at: null, running: null };
  const at = Date.parse(w.heartbeat_at ?? "");
  const age = Number.isFinite(at) ? (now - at) / 1000 : null;
  return { online: age !== null && age < HEARTBEAT_STALE_S, heartbeat_at: w.heartbeat_at ?? null, age_s: age, running: w.running ?? null };
}

/** Requests not yet taken by the worker: [{name, kind, at, ...}], oldest first; only match m's when given. */
async function pending(m = null) {
  let names = [];
  try { names = (await fsp.readdir(requestsDir())).filter((n) => n.endsWith(".json") && !n.startsWith(".")).sort(); } catch { return []; }
  const out = [];
  for (const name of names) {
    const r = await readJson(path.join(requestsDir(), name));
    if (r && (m === null || r.match === m || r.match_id === m)) out.push({ name, ...r });
  }
  return out;
}

/** The last outcomes the worker logged (requests.jsonl), newest last; filter(line) picks some. */
async function recentOutcomes(filter = () => true, { maxBytes = 256 * 1024, limit = 10 } = {}) {
  const file = path.join(queueDir(), "requests.jsonl");
  let fd;
  try { fd = await fsp.open(file, "r"); } catch { return []; }
  try {
    const { size } = await fd.stat();
    const start = Math.max(0, size - maxBytes);
    const buf = Buffer.alloc(size - start);
    await fd.read(buf, 0, buf.length, start);
    const lines = buf.toString("utf8").split("\n").slice(start > 0 ? 1 : 0);
    const out = [];
    for (const l of lines) {
      if (!l.trim()) continue;
      try { const o = JSON.parse(l); if (filter(o)) out.push(o); } catch { /* a torn line */ }
    }
    return out.slice(-limit);
  } finally { await fd.close(); }
}

/** Every job record under work/ (folders named like matches): [job]. */
async function allJobs(workRoot) {
  let dirs = [];
  try { dirs = await fsp.readdir(workRoot, { withFileTypes: true }); } catch { return []; }
  const out = [];
  for (const d of dirs) {
    if (!d.isDirectory() || !MATCH_ID.test(d.name) || !fs.existsSync(path.join(workRoot, d.name, "job.json"))) continue;
    const j = await readJob(d.name);
    if (j) out.push(j);
  }
  return out;
}

/** The few fields of a job a list needs. */
const jobSummary = (j) => j && ({ state: j.state, phase: j.phase, needs: (j.needs ?? []).map((n) => n.id), updated_at: j.updated_at ?? null });

module.exports = { KINDS, CONFIRM_ITEMS, STATES, validateRequest, submit, readJob, workerStatus, pending, recentOutcomes,
  allJobs, jobSummary, localIso, requestName };
