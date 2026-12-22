// GET /api/matches: every match the app knows, for the header's match switcher.
//
//   [{id, title, recorded_at, rallies, synthetic, pipeline, ready, job}]
//
// * ready: data/<id>/match.json exists and reads (the app can open it). Only those were listed before
//   the wizard; the others are matches still being processed: a worker job (work/<id>/job.json) or a
//   match_config.json without a match.json yet. The switcher opens the wizard for them.
// * pipeline: data/<id>/match_config.json exists (the Pipeline tab has something to report).
// * job: {state, phase, needs: [ids], updated_at} of the worker's job, or null.
// Order: matches being processed first (newest first), then ready real matches (newest first),
// synthetic data last.
"use strict";
const fsp = require("node:fs/promises");
const path = require("node:path");
const { MATCH_ID, REPO, exists, readJson } = require("../lib/files.js");
const { send } = require("../lib/http.js");
const { allJobs, jobSummary } = require("../lib/queue.js");

async function matches() {
  const dataRoot = path.join(REPO, "data");
  const out = new Map();
  let dirs = [];
  try { dirs = await fsp.readdir(dataRoot, { withFileTypes: true }); } catch { /* no data yet */ }
  for (const d of dirs) {
    if (!d.isDirectory() || !MATCH_ID.test(d.name)) continue;
    const dir = path.join(dataRoot, d.name);
    const pipeline = await exists(path.join(dir, "match_config.json"));
    const m = await readJson(path.join(dir, "match.json"));
    if (m && typeof m === "object") {
      out.set(d.name, { id: d.name, title: m.title ?? d.name, recorded_at: m.recorded_at ?? null,
        rallies: Array.isArray(m.rallies) ? m.rallies.length : null, synthetic: Boolean(m.ext?.synthetic),
        pipeline, ready: true, job: null });
    } else if (pipeline) {
      const cfg = (await readJson(path.join(dir, "match_config.json"))) ?? {};
      out.set(d.name, { id: d.name, title: cfg.title ?? d.name, recorded_at: cfg.recorded_at ?? null, rallies: null,
        synthetic: false, pipeline, ready: false, job: null });
    }
  }
  for (const j of await allJobs(path.join(REPO, "work"))) {
    if (j.match.startsWith("zz-test-") && !out.has(j.match)) continue;    // running tests' temp jobs
    const e = out.get(j.match) ?? { id: j.match, title: j.title ?? j.match, recorded_at: null, rallies: null,
      synthetic: false, pipeline: false, ready: false };
    e.job = jobSummary(j);
    out.set(j.match, e);
  }
  const rank = (m) => (m.ready ? (m.synthetic ? 2 : 1) : 0);
  const when = (m) => String(m.ready ? m.recorded_at : (m.job?.updated_at ?? m.recorded_at));
  return [...out.values()].sort((a, b) => (rank(a) - rank(b)) || when(b).localeCompare(when(a)));
}

async function list(res) {
  send(res, 200, await matches(), { "Cache-Control": "no-store" });
}

module.exports = { list, matches };
