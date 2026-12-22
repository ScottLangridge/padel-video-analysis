// File helpers shared by src/server.js and the API modules: the repo's folders, the match id rule,
// atomic writes (a dot-named temp file in the same folder, then a rename: readers, the worker
// included, never see half a file) and an in-process lock per key (writes to one file are serialised).
"use strict";
const crypto = require("node:crypto");
const fsp = require("node:fs/promises");
const path = require("node:path");

const REPO = path.resolve(__dirname, "..", "..");
/** A match folder name; the same rule as pipeline/orchestrator/new_match.py MATCH_ID. */
const MATCH_ID = /^[a-z0-9][a-z0-9_-]*$/;

const dataDir = (m) => path.join(REPO, "data", m);
const workDir = (m) => path.join(REPO, "work", m);
/** The worker's folder (docs/WORKER.md); $PADEL_QUEUE_DIR overrides it, as in pipeline/jobs/contract.py. */
const queueDir = () => process.env.PADEL_QUEUE_DIR || path.join(REPO, "work", "_queue");

const exists = (file) => fsp.access(file).then(() => true, () => false);

async function readJson(file) {
  try { return JSON.parse(await fsp.readFile(file, "utf8")); } catch { return null; }
}

let tmpSeq = 0;   // atomicWrite's temp file counter
/** Write dir/name atomically: a uniquely named dot temp file in the same folder, then rename. */
async function atomicWrite(dir, name, text) {
  const tmp = path.join(dir, `.${path.basename(name, ".json")}.${process.pid}.${++tmpSeq}.${crypto.randomBytes(4).toString("hex")}.tmp`);
  await fsp.writeFile(tmp, text);
  await fsp.rename(tmp, path.join(dir, name));
}

// Writes under one key run one after another, so two quick edits cannot interleave.
const locks = new Map();
function withLock(key, fn) {
  const prev = locks.get(key) ?? Promise.resolve();
  const next = prev.then(fn, fn);
  const tail = next.catch(() => {});
  locks.set(key, tail);
  tail.then(() => { if (locks.get(key) === tail) locks.delete(key); });
  return next;
}

/** Is `file` (resolved) inside `dir`? */
const inside = (dir, file) => file === dir || file.startsWith(dir + path.sep);

module.exports = { REPO, MATCH_ID, dataDir, workDir, queueDir, exists, readJson, atomicWrite, withLock, inside };
