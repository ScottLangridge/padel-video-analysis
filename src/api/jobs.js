// The worker's jobs as the web sees them (docs/WORKER.md, docs/WEB.md "Add match wizard"):
//
//   GET  /api/jobs                    {worker, jobs: [job.json of every match]}
//   GET  /api/jobs/<m>                {match, job, worker, pending, outcomes, config, files, lineup}: everything the wizard
//                                     and the Pipeline tab show for one match
//   POST /api/jobs/<m>/requests       {kind: run|approve|confirm|retry|cancel, ...fields} -> a request file;
//                                     `approve` only while the job asks for it (needsRefusal), `confirm` not while
//                                     the job waits for something else
//   PUT  /api/jobs/<m>/facts          {phases} -> match_config.json `phases` (validated), then `confirm facts`
//   GET  /api/jobs/<m>/players?k=N    the player check: frame N of a few with all four players and their boxes
//
// `new` requests come only from a finished upload (src/api/uploads.js).
"use strict";
const path = require("node:path");
const { MATCH_ID, REPO, dataDir, exists, readJson, workDir } = require("../lib/files.js");
const { send, readJsonBody, isObject } = require("../lib/http.js");
const { writeRefused, clientLabel } = require("../lib/policy.js");
const queue = require("../lib/queue.js");
const { writePhases } = require("../lib/phases.js");
const { playerCheck, lineupAtStart, SPREAD } = require("../lib/playerstill.js");

const WEB_KINDS = ["run", "approve", "confirm", "retry", "cancel"];
// Fields passed on to the worker. `approve` passes none: the worker approves the estimate in the job's
// astra_approval need, never an amount a client chose.
const FIELDS = { run: ["astra"], approve: [], confirm: ["items"], retry: ["stage"], cancel: [] };

/** A repo-relative path as a URL the server serves (work/ and data/ only), else null. */
const urlOf = (rel) => (typeof rel === "string" && /^(work|data)\/[\w./+-]+$/.test(rel) && !rel.includes("..") ? `/${rel}` : null);

async function known(m) {
  return (await exists(path.join(dataDir(m), "match_config.json"))) || (await queue.readJob(m)) !== null;
}

async function matchStatus(m) {
  const [job, worker, pending, cfg, cp] = await Promise.all([queue.readJob(m), queue.workerStatus(), queue.pending(m),
    readJson(path.join(dataDir(m), "match_config.json")), readJson(path.join(dataDir(m), "calibration_points.json"))]);
  const outcomes = await queue.recentOutcomes((o) => o.req?.match === m, { limit: 5 });
  const v = cfg?.video ?? {};
  const files = {
    match: await exists(path.join(dataDir(m), "match.json")),
    players: await exists(path.join(workDir(m), "players.json")),
    calibration: await exists(path.join(dataDir(m), "calibration.json")),
    calibration_points: isObject(cp) ? { status: cp.status ?? null, points: Object.keys(cp.points ?? {}).length, saved: cp.saved ?? null } : null,
  };
  const proxy = v.proxy?.path ?? `work/${m}/proxy/match_720p25.mp4`;
  return {
    match: m, job, worker,
    pending: pending.map(({ name, kind, items, at, by }) => ({ name, kind, items, at, by })),
    outcomes: outcomes.map((o) => ({ kind: o.req?.kind, items: o.req?.items, ok: o.ok, error: o.error, at: o.at })),
    config: cfg ? { title: cfg.title ?? m, recorded_at: cfg.recorded_at ?? null, duration: v.source?.duration ?? null,
      proxy: (await exists(path.join(REPO, proxy))) ? urlOf(proxy) : null, phases: cfg.phases ?? null } : null,
    files,
    lineup: cfg ? await lineupAtStart(m, cfg) : null,
    log: urlOf(job?.error?.log ?? job?.log),
  };
}

const openNeeds = (job) => (job?.state === "needs_you" ? (job.needs ?? []).map((n) => n?.id) : []);

/**
 * Why an `approve` or `confirm` from the web is refused now ([status, message]), or null. A request that
 * answers nothing open must not requeue a job that waits for something else, nor spend on a stale tab:
 *   approve   only while the job needs you `astra_approval`; `calls` / `input_tokens`, when sent (the
 *             estimate the page showed), must equal that need's estimate (else it changed: reload);
 *   confirm   while the job needs you, only items that are among its needs; otherwise (queued,
 *             running, ...) it is a confirmation ahead of the gate, which the worker only records.
 */
function needsRefusal(job, body) {
  const open = openNeeds(job);
  if (body.kind === "approve") {
    if (!open.includes("astra_approval")) return [409, "Nothing to approve: the worker is not asking for an Astra approval now"];
    const est = job.needs.find((n) => n?.id === "astra_approval").estimate ?? {};
    for (const k of ["calls", "input_tokens"]) {
      if (body[k] !== undefined && body[k] !== est[k]) return [409, "The estimate changed since the page showed it: reload and approve again"];
    }
  }
  if (body.kind === "confirm" && job?.state === "needs_you" && Array.isArray(body.items)) {
    const other = body.items.filter((i) => !open.includes(i));
    if (other.length) return [409, `The worker is waiting for ${open.join(", ")}, not ${other.join(", ")}: answer that first`];
  }
  return null;
}

async function postRequest(req, res, m) {
  const { body, error } = await readJsonBody(req);
  if (error) return send(res, ...error);
  if (!isObject(body) || !WEB_KINDS.includes(body.kind)) return send(res, 400, `kind must be one of ${WEB_KINDS.join(", ")}`);
  const refused = needsRefusal(await queue.readJob(m), body);
  if (refused) return send(res, ...refused);
  const fields = { match: m };
  for (const k of FIELDS[body.kind]) if (body[k] !== undefined) fields[k] = body[k];
  try {
    const name = await queue.submit(body.kind, fields, clientLabel(req));
    send(res, 202, { ok: true, request: name });
  } catch (e) {
    send(res, e.status ?? 500, e.message);
  }
}

async function putFacts(req, res, m) {
  const { body, error } = await readJsonBody(req);
  if (error) return send(res, ...error);
  if (!isObject(body)) return send(res, 400, "Expected {phases}");
  const r = await writePhases(m, body.phases);
  if (r.error) return send(res, ...r.error);
  // The facts are written; tell the worker they are confirmed (it records it even before its gate), unless
  // the job waits for something else: then the confirmation waits until the worker asks for the facts.
  const job = await queue.readJob(m);
  const deferred = Boolean(job && needsRefusal(job, { kind: "confirm", items: ["facts"] }));
  const request = job && !deferred ? await queue.submit("confirm", { match: m, items: ["facts"] }, clientLabel(req)) : null;
  send(res, 200, { ok: true, phases: r.phases, request, deferred });
}

async function handle(req, res, urlPath) {
  if (urlPath === "/api/jobs") {
    if (req.method !== "GET") return send(res, 405, "Method not allowed", { Allow: "GET" });
    const jobs = await queue.allJobs(path.join(REPO, "work"));
    return send(res, 200, { worker: await queue.workerStatus(), jobs }, { "Cache-Control": "no-store" });
  }
  const mm = /^\/api\/jobs\/([^/]+)(?:\/(requests|facts|players))?$/.exec(urlPath);
  if (!mm) return send(res, 404, "Not found");
  const [, m, sub] = mm;
  if (!MATCH_ID.test(m)) return send(res, 400, "Bad match id");
  const route = `${req.method} ${sub ?? ""}`;
  const allowed = { "GET ": 1, "POST requests": 1, "PUT facts": 1, "GET players": 1 };
  if (!allowed[route]) return send(res, 405, "Method not allowed");
  if (req.method !== "GET") {
    const refused = writeRefused(req);
    if (refused) return send(res, ...refused);
  } else if (req.headers["sec-fetch-site"] === "cross-site") return send(res, 403, "Cross-site request refused");
  if (!(await known(m))) return send(res, 404, "No such match (no job and no match_config.json)");
  if (route === "GET ") return send(res, 200, await matchStatus(m), { "Cache-Control": "no-store" });
  if (route === "POST requests") return postRequest(req, res, m);
  if (route === "PUT facts") return putFacts(req, res, m);
  const k = Number(new URL(req.url, "http://x").searchParams.get("k") ?? 0);
  if (!Number.isInteger(k) || k < 0 || k >= SPREAD) return send(res, 400, `k must be 0..${SPREAD - 1}`);
  const r = await playerCheck(m, k);
  return r.error ? send(res, ...r.error) : send(res, 200, r, { "Cache-Control": "no-store" });
}

module.exports = { handle };
