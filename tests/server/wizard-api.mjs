// The Add match wizard's server API (src/api/uploads.js, src/api/jobs.js, src/api/matches.js, src/lib/policy.js):
//   node tests/server/wizard-api.mjs
// Spawns src/server.js with a temporary worker queue ($PADEL_QUEUE_DIR) and upload folder ($PADEL_UPLOAD_DIR),
// so no request ever reaches a live worker, and a temporary match zz-test-wizard-<pid> under data/ and work/.
import { spawn, execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync, readFileSync, rmSync, existsSync, readdirSync, mkdtempSync, utimesSync } from "node:fs";
import { createRequire } from "node:module";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { TEMP_PREFIX, check, done, root, skipPart } from "../lib/harness.mjs";

const require = createRequire(import.meta.url);
const policy = require("../../src/lib/policy.js");
const { badPhases } = require("../../src/lib/phases.js");
const { pickFrame, startLineup } = require("../../src/lib/playerstill.js");
const queueLib = require("../../src/lib/queue.js");

const M = `${TEMP_PREFIX}wizard-${process.pid}`;
const dataDir = path.join(root, "data", M), workDir = path.join(root, "work", M);
const tmp = mkdtempSync(path.join(os.tmpdir(), "padel-wizard-"));
const QUEUE = path.join(tmp, "queue"), UPLOADS = path.join(tmp, "uploads");
const reqDir = path.join(QUEUE, "requests");
process.env.PADEL_UPLOAD_DIR = UPLOADS;      // for expireStale() called in this process
const { safeName, expireStale } = require("../../src/api/uploads.js");

// --- pure parts ---------------------------------------------------------------------------------
// Write policy: private clients, Host names a rebinding page cannot have.
for (const a of ["127.0.0.1", "::1", "::ffff:192.168.1.20", "10.0.0.5", "172.20.1.1", "100.73.200.120", "fd7a:115c:a1e0::1"]) {
  check(policy.privateAddress(a), `private client ${a}`);
}
for (const a of ["8.8.8.8", "::ffff:1.2.3.4", "172.32.0.1", "100.128.0.1", "2001:db8::1", ""]) check(!policy.privateAddress(a), `public client ${a} refused`);
for (const n of ["localhost", "127.0.0.1", "[::1]", "homeserver", "192.168.1.5", "padel.homeserver", "nas.local"]) {
  check(policy.writeHostTrusted(n), `write Host ${n} trusted`);
}
for (const n of ["evil.example", "homeserver.evil.example", "ts.net", "homeserver.tail1234.ts.net", "", "a.b.c.com"]) check(!policy.writeHostTrusted(n), `write Host ${n} refused`);
process.env.WRITE_HOSTS = ".tail1234.ts.net";
check(policy.writeHostTrusted("homeserver.tail1234.ts.net") && !policy.writeHostTrusted("x.other.ts.net"), "a tailnet name only through $WRITE_HOSTS");
delete process.env.WRITE_HOSTS;
// Proxies: a Funnel request is public; a proxied request (the peer is the proxy) is not trusted unless $WRITE_TRUST_PROXY.
const fakeReq = (headers, peer = "127.0.0.1") => ({ socket: { remoteAddress: peer }, headers: { host: "padel.homeserver", "content-type": "application/json", ...headers } });
check(policy.writeRefused(fakeReq({})) === null, "a direct private write is accepted");
check(/Funnel/.test(policy.writeRefused(fakeReq({ "tailscale-funnel-request": "?1" }))?.[1]), "write through a Tailscale Funnel refused");
for (const hdr of [{ "x-forwarded-for": "192.168.1.9" }, { forwarded: "for=1.2.3.4" }, { "x-real-ip": "10.0.0.2" }]) {
  check(/reverse proxy/.test(policy.writeRefused(fakeReq(hdr))?.[1]), `proxied write refused without WRITE_TRUST_PROXY (${Object.keys(hdr)[0]})`);
}
process.env.WRITE_TRUST_PROXY = "1";
check(policy.writeRefused(fakeReq({ "x-forwarded-for": "6.6.6.6, 100.73.1.2" })) === null, "trusted proxy: the last X-Forwarded-For entry is the client");
check(policy.writeRefused(fakeReq({ "x-forwarded-for": "100.73.1.2, 8.8.8.8" }))?.[0] === 403, "trusted proxy: a public client refused");
check(policy.writeRefused(fakeReq({ "x-forwarded-for": "10.0.0.2" }, "8.8.8.8"))?.[0] === 403, "a public peer is never a trusted proxy");
check(policy.writeRefused(fakeReq({ forwarded: "for=10.0.0.2" }))?.[0] === 403, "trusted proxy without X-Forwarded-For refused");
check(policy.clientLabel(fakeReq({ "x-forwarded-for": "100.73.1.2" })) === "web 100.73.1.2", "the request's `by` names the proxied client");
delete process.env.WRITE_TRUST_PROXY;

// The request kinds and phase kinds agree with the Python owners.
const contract = readFileSync(path.join(root, "pipeline/jobs/contract.py"), "utf8");
const pyKinds = Object.fromEntries([...contract.match(/^KINDS = \{([\s\S]*?)^\}/m)[1].matchAll(/"(\w+)": \(([^)]*)\)/g)]
  .map(([, k, f]) => [k, [...f.matchAll(/"(\w+)"/g)].map((x) => x[1])]));
check(JSON.stringify(pyKinds) === JSON.stringify(queueLib.KINDS), "src/lib/queue.js KINDS = pipeline/jobs/contract.py KINDS");
const pyItems = [...contract.match(/^CONFIRM_ITEMS = \(([^)]*)\)/m)[1].matchAll(/"(\w+)"/g)].map((x) => x[1]);
check(JSON.stringify(pyItems) === JSON.stringify(queueLib.CONFIRM_ITEMS), "CONFIRM_ITEMS agree");
const { CALIBRATION_QUALITY_TEXT } = await import("../../web/js/jobs/status.js");
check(contract.match(/^CALIBRATION_QUALITY_TEXT = "([^"]*)"/m)?.[1] === CALIBRATION_QUALITY_TEXT, "CALIBRATION_QUALITY_TEXT agrees with pipeline/jobs/contract.py");
const pyPhaseKinds = [...readFileSync(path.join(root, "pipeline/schema.py"), "utf8").match(/^PHASE_KINDS = \(([^)]*)\)/m)[1].matchAll(/"(\w+)"/g)].map((x) => x[1]);
check(JSON.stringify(pyPhaseKinds) === JSON.stringify(require("../../src/lib/phases.js").PHASE_KINDS), "PHASE_KINDS agree with pipeline/schema.py");

// Phases validation (the shape pipeline/config.py phases() and fuse read).
const good = [{ kind: "warmup", t0: 0, t1: 500 }, { kind: "match", t0: 500, t1: 3800, format: { best_of: 3, final_set: "set" }, complete: true,
  result: { winner_team: "A", sets_won: [2, 1] } }, { kind: "practice", t0: 3800, t1: 4000 }];
check(badPhases(good, 4000) === null, "phases: a full session is valid");
check(badPhases([{ kind: "match", t0: 0, t1: 10 }], null) === null, "phases: one match phase, no format");
check(/no match phase/.test(badPhases([{ kind: "warmup", t0: 0, t1: 10 }])), "phases: a match phase is required");
check(/t0 < t1/.test(badPhases([{ kind: "match", t0: 10, t1: 10 }])), "phases: t0 < t1");
check(/before the previous/.test(badPhases([{ kind: "warmup", t0: 0, t1: 50 }, { kind: "match", t0: 40, t1: 90 }])), "phases: no overlap");
check(/outside the video/.test(badPhases([{ kind: "match", t0: 0, t1: 5000 }], 4000)), "phases: inside the video");
check(/best_of/.test(badPhases([{ kind: "match", t0: 0, t1: 9, format: { best_of: 2 } }])), "phases: best_of 1/3/5");
check(/final_set/.test(badPhases([{ kind: "match", t0: 0, t1: 9, format: { final_set: "golden" } }])), "phases: final_set");
check(/sets_won/.test(badPhases([{ kind: "match", t0: 0, t1: 9, result: { sets_won: [2, 2] } }])), "phases: sets_won must have one winner");
check(/agree/.test(badPhases([{ kind: "match", t0: 0, t1: 9, result: { winner_team: "B", sets_won: [2, 0] } }])), "phases: result consistent");
check(/belong to a match/.test(badPhases([{ kind: "practice", t0: 0, t1: 9, complete: true }, { kind: "match", t0: 9, t1: 19 }])), "phases: format only on a match");
check(/unknown field/.test(badPhases([{ kind: "match", t0: 0, t1: 9, sets: [] }])), "phases: fuse-only fields refused");

// Upload names
check(safeName("../../etc/Court3__x.mp4") === "Court3__x.mp4", "upload name: path parts dropped");
check(safeName(".hidden.mp4") === "hidden.mp4" && safeName("a b;c.mov") === "a b_c.mov", "upload name: leading dot and odd characters");
check(safeName("noext") === null && safeName("") === null, "upload name: needs an extension");

// Player frame choice: all four clearly seen, boxes apart.
const pjFix = (n) => {
  const mk = (x, y, conf = 0.9) => ({ team: "A", bx: Array(n).fill(x), by: Array(n).fill(y), bw: Array(n).fill(60), bh: Array(n).fill(120),
    conf: Array(n).fill(conf), interpolated: Array(n).fill(0), colours: { torso: "#123456" }, appearance: "dark top" });
  return { rate_hz: 5, t0: 0, n, players: { P1: mk(100, 700), P2: mk(900, 700), P3: mk(700, 200), P4: mk(1100, 200) } };
};
const pj = pjFix(100);
pj.players.P2.interpolated[0] = 1; pj.players.P3.conf[1] = 0.2;
const f0 = pickFrame(pj, 0, [0, 20]);
check(f0 && f0.i === 2 && f0.t === 0.4 && f0.boxes.length === 4, "player frame: skips interpolated and unsure samples");
pj.players.P4.bx.fill(700); pj.players.P4.by.fill(200);
check(pickFrame(pj, 0, [0, 20]) === null, "player frame: overlapping boxes refused");

// Teams at the match start (pipeline/lineup_rules.py lineups(): override, else players.json; A = P1's pair).
const lus = { lineups: [{ t0: 0, teams: { A: ["P1", "P2"], B: ["P3", "P4"] }, near: "A" }, { t0: 900, teams: { A: ["P1", "P4"], B: ["P2", "P3"] }, near: "B" }] };
const atStart = (t0) => startLineup(lus, { phases: [{ kind: "match", t0, t1: t0 + 10 }] });
check(JSON.stringify(atStart(100)) === JSON.stringify({ teams: { A: ["P1", "P2"], B: ["P3", "P4"] }, near: "A" }), "line-up at the match start: the first one");
check(atStart(1000).teams.A.join() === "P1,P4" && atStart(1000).near === "B", "line-up at the match start: a later one (the warm-up had others)");
check(startLineup(lus, { lineups: [{ from_s: 0, teams: { A: ["P2", "P3"], B: ["P1", "P4"] }, near: "A" }] }).teams.A.join() === "P1,P4"
  && startLineup(lus, { lineups: [{ from_s: 0, teams: { A: ["P2", "P3"], B: ["P1", "P4"] }, near: "A" }] }).near === "B", "match_config override first; team A is P1's pair");
check(startLineup(null, {}) === null && startLineup({ lineups: [] }, {}) === null, "no line-up before player tracking");

// --- the server --------------------------------------------------------------------------------
mkdirSync(dataDir, { recursive: true }); mkdirSync(workDir, { recursive: true });
writeFileSync(path.join(dataDir, "match_config.json"), JSON.stringify({ match_id: M, title: "Wizard test",
  video: { source: { path: `work/${M}/src.mp4`, width: 320, height: 180, fps: 25, duration: 4000 }, proxy: { path: `work/${M}/proxy.mp4` } } }, null, 1));

const port = await new Promise((res) => { const s = net.createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); }); });
const srv = spawn(process.execPath, [path.join(root, "src/server.js")], {
  env: { ...process.env, PORT: String(port), HOST: "", PADEL_QUEUE_DIR: QUEUE, PADEL_UPLOAD_DIR: UPLOADS }, stdio: ["ignore", "pipe", "inherit"] });
await new Promise((res) => srv.stdout.once("data", res));

function req(method, p, { headers = {}, body } = {}) {
  const buf = body === undefined ? null : Buffer.isBuffer(body) ? body : Buffer.from(typeof body === "string" ? body : JSON.stringify(body));
  return new Promise((resolve, reject) => {
    const r = http.request({ host: "127.0.0.1", port, method, path: p,
      headers: { Host: `localhost:${port}`, ...(buf ? { "Content-Length": buf.length } : {}), ...headers } }, (res) => {
      const chunks = []; res.on("data", (c) => chunks.push(c));
      res.on("end", () => {
        const text = Buffer.concat(chunks).toString();
        let json = null; try { json = JSON.parse(text); } catch { /* text */ }
        resolve({ status: res.statusCode, headers: res.headers, body: text, json });
      });
    });
    r.on("error", reject);
    if (buf) r.write(buf);
    r.end();
  });
}
const JSONH = { "Content-Type": "application/json" };
const BIN = { "Content-Type": "application/octet-stream" };
const requests = () => (existsSync(reqDir) ? readdirSync(reqDir) : []);
const readReq = (n) => JSON.parse(readFileSync(path.join(reqDir, n), "utf8"));

try {
  // --- requests to the worker
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: JSONH, body: { kind: "run" } })).status === 202, "run request accepted (a match with a config)");
  check((await req("POST", "/api/jobs/BAD!/requests", { headers: JSONH, body: { kind: "run" } })).status === 400, "bad match id refused");
  check((await req("POST", `/api/jobs/${TEMP_PREFIX}nobody/requests`, { headers: JSONH, body: { kind: "run" } })).status === 404, "unknown match refused");
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: JSONH, body: { kind: "new", video: "/etc/passwd" } })).status === 400, "new only through an upload");
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: JSONH, body: { kind: "confirm", items: ["calibration"] } })).status === 400, "confirm: only players / facts");
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: JSONH, body: { kind: "approve" } })).status === 409, "approve refused: no job asks for it");
  check((await req("POST", `/api/jobs/${M}/requests`, { body: { kind: "run" } })).status === 415, "request without JSON content type refused");
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: { ...JSONH, Origin: "http://evil.example" }, body: { kind: "run" } })).status === 403, "cross-origin request refused");
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: { ...JSONH, "Sec-Fetch-Site": "cross-site" }, body: { kind: "run" } })).status === 403, "cross-site request refused");
  const needsJob = (state, needs, extra = {}) => writeFileSync(path.join(workDir, "job.json"), JSON.stringify({ match: M, state, phase: "gate", astra: true, needs, confirmed: {}, ...extra }));
  needsJob("needs_you", [{ id: "facts", text: "Facts" }]);
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: JSONH, body: { kind: "approve" } })).status === 409, "approve refused while the job needs something else");
  needsJob("needs_you", [{ id: "astra_approval", text: "Approve", estimate: { calls: 12, input_tokens: 600000 } }]);
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: JSONH, body: { kind: "approve", calls: 13, input_tokens: 600000 } })).status === 409, "approve refused: not the estimate shown now (stale tab)");
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: JSONH, body: { kind: "approve", calls: -1 } })).status === 409, "approve refused: a client-chosen amount");
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: JSONH, body: { kind: "confirm", items: ["players"] } })).status === 409, "confirm refused while the job needs something else");
  check((await req("POST", `/api/jobs/${M}/requests`, { headers: JSONH, body: { kind: "approve", calls: 12, input_tokens: 600000, by: "x" } })).status === 202, "approve accepted while the job asks for it");
  const names = requests().sort();
  check(names.length === 2 && names.every((n) => /^\d{8}T\d{12}Z-[0-9a-f]{6}-(run|approve)\.json$/.test(n)), "request files named <UTC time>-<random>-<kind>.json");
  check(!readdirSync(reqDir).some((n) => n.startsWith(".")), "no temp files left (atomic: dot temp, then rename)");
  const [r1, r2] = names.map(readReq);
  check(r1.kind === "run" && r1.match === M && /^web /.test(r1.by) && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$/.test(r1.at), "run request shape (by, local at)");
  check(r2.kind === "approve" && !("calls" in r2) && !("input_tokens" in r2) && r2.by !== "x", "approve request: no client amounts (the worker takes the need's estimate), `by` set by the server");
  // The worker's own validator accepts what the web writes.
  const py = process.env.PYTHON || (existsSync(path.join(root, ".venv/bin/python")) ? path.join(root, ".venv/bin/python") : "python3");
  try {
    const out = execFileSync(py, ["-c", "import json,sys; sys.path.insert(0,'pipeline'); from jobs.requests import validate; "
      + "print(json.dumps([validate(json.load(open(p))) for p in sys.argv[1:]]))", ...names.map((n) => path.join(reqDir, n))], { cwd: root, encoding: "utf8" });
    check(JSON.stringify(JSON.parse(out)) === "[null,null]", "jobs/requests.py validate() accepts the web's request files");
  } catch (e) { skipPart(`python validate: ${e.message.split("\n")[0]}`); }

  // --- status
  writeFileSync(path.join(workDir, "job.json"), JSON.stringify({ match: M, state: "needs_you", phase: "gate", astra: true,
    needs: [{ id: "facts", text: "Confirm the match facts" }], confirmed: {}, log: `work/${M}/logs/x.log`, updated_at: "2026-12-22T10:00:00" }));
  mkdirSync(QUEUE, { recursive: true });
  writeFileSync(path.join(QUEUE, "worker.json"), JSON.stringify({ pid: 1, heartbeat_at: new Date(Date.now() - 5 * 60e3).toISOString(), running: null }));
  const st = await req("GET", `/api/jobs/${M}`);
  check(st.status === 200 && st.json.job.state === "needs_you" && st.json.pending.length === 2, "status: job and pending requests");
  check(st.json.worker.online === false, "status: a stale heartbeat = worker offline");
  check(st.json.config.duration === 4000 && st.json.config.proxy === null && st.json.log === `/work/${M}/logs/x.log`, "status: config, no proxy yet, log URL");
  const list = (await req("GET", "/api/matches")).json;
  const mine = list.find((m) => m.id === M);
  check(mine && mine.ready === false && mine.job.state === "needs_you" && mine.job.needs[0] === "facts", "matches: a match being processed is listed with its job");
  check(list.findIndex((m) => !m.ready) < Math.max(0, list.findIndex((m) => m.ready)) || !list.some((m) => m.ready), "matches: processing first");
  check((await req("GET", `/api/jobs/${M}`, { headers: { "Sec-Fetch-Site": "cross-site" } })).status === 403, "status: cross-site read refused");

  // --- facts
  const f1 = await req("PUT", `/api/jobs/${M}/facts`, { headers: JSONH, body: { phases: [{ kind: "match", t0: 12.3456, t1: 3000.04, format: { best_of: 3, final_set: "super_tiebreak" }, complete: false }] } });
  const cfg = JSON.parse(readFileSync(path.join(dataDir, "match_config.json"), "utf8"));
  check(f1.status === 200 && cfg.phases[0].t0 === 12.3 && cfg.phases[0].t1 === 3000 && cfg.title === "Wizard test", "facts written to match_config (rounded, rest kept)");
  check(f1.json.request && readReq(f1.json.request).kind === "confirm" && readReq(f1.json.request).items[0] === "facts", "facts: a confirm facts request follows");
  check((await req("PUT", `/api/jobs/${M}/facts`, { headers: JSONH, body: { phases: [{ kind: "match", t0: 0, t1: 9000 }] } })).status === 400, "facts past the video end refused");
  const jobBefore = readFileSync(path.join(workDir, "job.json"), "utf8");
  needsJob("needs_you", [{ id: "calibration", text: "Calibrate" }]);
  const nReq = requests().length;
  const f2 = await req("PUT", `/api/jobs/${M}/facts`, { headers: JSONH, body: { phases: [{ kind: "match", t0: 20, t1: 3000 }] } });
  check(f2.status === 200 && f2.json.deferred === true && f2.json.request === null && requests().length === nReq, "facts saved while the job waits for calibration: the confirm waits");
  needsJob("running", []);
  const pre = await req("POST", `/api/jobs/${M}/requests`, { headers: JSONH, body: { kind: "confirm", items: ["players"] } });
  check(pre.status === 202, "confirm ahead of the gate (job running) accepted");
  rmSync(path.join(reqDir, pre.json.request));
  writeFileSync(path.join(workDir, "job.json"), jobBefore);
  check((await req("PUT", `/api/jobs/${M}/facts`, { headers: { ...JSONH, Host: "evil.example" }, body: { phases: good } })).status === 403, "facts: foreign Host refused");

  // --- overrides before match.json (player names in the wizard)
  const ov = await req("PATCH", `/data/${M}/overrides.json`, { headers: JSONH, body: { players: { P1: { name: "Scott" } } } });
  check(ov.status === 200 && JSON.parse(readFileSync(path.join(dataDir, "overrides.json"), "utf8")).players.P1.name === "Scott", "names saved before match.json exists");

  // --- upload: chunks, resume, submit
  const data = Buffer.alloc(300_000, 7); data.write("padel");
  const mk = (body) => req("POST", "/api/uploads", { headers: JSONH, body });
  check((await mk({ name: "notes.txt", size: 10 })).status === 400, "upload: not a video name refused");
  check((await mk({ name: "a.mp4", size: -1 })).status === 400, "upload: bad size refused");
  const u = await mk({ name: "Court3___19-12-2026___11-00-35.mp4", size: data.length, title: "Thursday" });
  check(u.status === 201 && u.json.received === 0 && !u.json.complete, "upload created");
  const id = u.json.id, url = `/api/uploads/${id}`;
  check((await req("PUT", `${url}?offset=0`, { headers: JSONH, body: data.subarray(0, 10) })).status === 415, "chunk needs application/octet-stream");
  check((await req("PUT", `${url}?offset=0`, { headers: { ...BIN, Host: "evil.example" }, body: data.subarray(0, 10) })).status === 403, "chunk: foreign Host refused");
  const c1 = await req("PUT", `${url}?offset=0`, { headers: BIN, body: data.subarray(0, 100_000) });
  check(c1.status === 200 && c1.json.received === 100_000, "first chunk stored");
  const wrong = await req("PUT", `${url}?offset=50000`, { headers: BIN, body: data.subarray(50_000, 60_000) });
  check(wrong.status === 409 && wrong.json.received === 100_000, "chunk at the wrong offset: 409 with what the server holds");
  // An interrupted chunk: the client sends half and goes away; what arrived stays.
  await new Promise((resolve) => {
    const r = http.request({ host: "127.0.0.1", port, method: "PUT", path: `${url}?offset=100000`, headers: { Host: `localhost:${port}`, ...BIN, "Content-Length": 100_000 } });
    r.on("error", () => resolve());
    r.write(data.subarray(100_000, 150_000), () => setTimeout(() => { r.destroy(); setTimeout(resolve, 200); }, 100));
  });
  const again = await mk({ name: "Court3___19-12-2026___11-00-35.mp4", size: data.length });
  check(again.status === 200 && again.json.id === id && again.json.received === 150_000, "same file again: the unfinished upload resumes where the server got to");
  check((await req("POST", `${url}/submit`, { headers: JSONH, body: {} })).status === 409, "submit before complete refused");
  check((await req("PUT", `${url}?offset=150000`, { headers: BIN, body: Buffer.concat([data.subarray(150_000), Buffer.alloc(5)]) })).status === 413, "chunk past the size refused");
  const c3 = await req("PUT", `${url}?offset=150000`, { headers: BIN, body: data.subarray(150_000) });
  const final = path.join(UPLOADS, id, "Court3___19-12-2026___11-00-35.mp4");
  check(c3.json?.complete && readFileSync(final).equals(data), "last chunk: complete, file intact");
  check(!readdirSync(path.join(UPLOADS, id)).some((n) => n.endsWith(".part")), "part file renamed");
  const before = new Set(requests());
  const sub = await req("POST", `${url}/submit`, { headers: JSONH, body: { astra: false } });
  const newReq = requests().find((n) => !before.has(n));
  const nr = newReq && readReq(newReq);
  check(sub.status === 200 && nr?.kind === "new" && nr.video === final && nr.title === "Thursday" && nr.astra === false, "submit: a `new` request with the video, title, astra");
  check(sub.json.pending === true && sub.json.match === null, "submitted, waiting for the worker");
  check((await req("POST", `${url}/submit`, { headers: JSONH, body: {} })).json.request === sub.json.request && requests().length === before.size + 1, "submit twice: one request");
  // The worker took it: its job names the match.
  rmSync(path.join(reqDir, newReq));
  writeFileSync(path.join(workDir, "job.json"), JSON.stringify({ match: M, state: "running", phase: "new", video: final, needs: [] }));
  check((await req("GET", url)).json.match === M, "upload -> the match whose job has this video");
  rmSync(path.join(workDir, "job.json"));
  writeFileSync(path.join(QUEUE, "requests.jsonl"), JSON.stringify({ request: newReq, req: nr, ok: false, error: "new: not a video" }) + "\n");
  check((await req("GET", url)).json.error === "new: not a video", "upload: the worker's error is shown");
  const re = await req("POST", `${url}/submit`, { headers: JSONH, body: {} });
  const meta = JSON.parse(readFileSync(path.join(UPLOADS, id, "upload.json"), "utf8"));
  check(re.status === 200 && re.json.request !== newReq && re.json.pending === true && re.json.error === null && existsSync(path.join(reqDir, re.json.request)),
    "refused upload sent again: a fresh `new` request");
  check(meta.refused?.[0] === newReq && meta.request === re.json.request, "the refused request is kept in the upload's record");
  rmSync(path.join(reqDir, re.json.request));
  check((await req("GET", "/api/uploads/u1/../../x")).status !== 200 && [400, 404].includes((await req("GET", "/api/uploads/..%2f..%2fetc")).status), "upload ids: no path traversal");

  // --- player check
  writeFileSync(path.join(workDir, "players.json"), JSON.stringify({ ...pjFix(20000), lineups: [{ teams: { A: ["P1", "P2"], B: ["P3", "P4"] } }] }));
  let ff = true;
  try { execFileSync("ffmpeg", ["-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25", "-t", "4", "-y", path.join(workDir, "proxy.mp4")]); }
  catch { ff = false; }
  writeFileSync(path.join(dataDir, "match_config.json"), JSON.stringify({ ...cfg, phases: [{ kind: "match", t0: 0, t1: 3 }] }));
  const lu = (await req("GET", `/api/jobs/${M}`)).json.lineup;
  check(lu?.teams?.A?.join() === "P1,P2" && lu.near === null, "status: the line-up at the match start");
  if (ff) {
    const pc = await req("GET", `/api/jobs/${M}/players?k=0`);
    check(pc.status === 200 && pc.json.players.length === 4 && pc.json.players[2].team === "B" && pc.json.t < 3 && pc.json.lineup.teams.B.join() === "P3,P4",
      "player check: four players with boxes in the match phase, teams from the line-up");
    check(existsSync(path.join(root, pc.json.image.slice(1))), "player check: the frame is written under work/<m>/wizard/");
  } else skipPart("ffmpeg not found: player frame not taken");
  check((await req("GET", `/api/jobs/${M}/players?k=99`)).status === 400, "player check: k range");

  // --- the Pipeline tab: an AI proposal is not shown as clicked landmarks
  writeFileSync(path.join(dataDir, "calibration_points.json"), JSON.stringify({ image_size: [320, 180], points: { far_left_corner: [1, 2] }, status: "proposed" }));
  const ps = await req("GET", `/api/status?match=${M}`);
  if (ps.status === 200) check(ps.json.calibration?.points_status === "proposed", "status: calibration points_status");
  else skipPart(`pipeline status unavailable: ${ps.body.slice(0, 80)}`);

  // --- disk: a new upload needs room for itself and what the unfinished ones still have to receive
  const free = await import("node:fs/promises").then((f) => f.statfs(UPLOADS)).then((s) => s.bavail * s.bsize);
  const GB40 = 40 * 1024 ** 3, MARGIN = 2 * 1024 ** 3;
  if (free < 30 * GB40) {
    let made = 0, last;
    for (let i = 0; i < 31; i++) {
      last = await mk({ name: `big${i}.mp4`, size: GB40 });
      if (last.status !== 201) break;
      made++;
    }
    check(last.status === 507 && made === Math.max(0, Math.floor((free - MARGIN) / GB40)), `disk check counts the unfinished uploads (${made} of 40 GB fit in ${(free / 1e9).toFixed(0)} GB)`);
  } else skipPart("more than 1.2 TB free: the disk sum check is not exercised");

  // --- abandoned uploads expire; finished ones stay
  const mkOld = (uid, complete, days) => {
    const d = path.join(UPLOADS, uid); mkdirSync(d, { recursive: true });
    writeFileSync(path.join(d, "upload.json"), JSON.stringify({ id: uid, name: "x.mp4", size: 10, ...(complete ? { complete_at: "2026-01-01T00:00:00" } : {}) }));
    const f = path.join(d, complete ? "x.mp4" : ".x.mp4.part"); writeFileSync(f, "12345");
    const t = new Date(Date.now() - days * 86400e3);
    for (const p of [f, path.join(d, "upload.json")]) utimesSync(p, t, t);
  };
  mkOld("u20260101-000000-aaaaaa", false, 30); mkOld("u20260101-000000-bbbbbb", false, 1); mkOld("u20260101-000000-cccccc", true, 30);
  const gone = await expireStale();
  check(gone.includes("u20260101-000000-aaaaaa") && !existsSync(path.join(UPLOADS, "u20260101-000000-aaaaaa")), "an unfinished upload idle for a month is deleted");
  check(existsSync(path.join(UPLOADS, "u20260101-000000-bbbbbb")) && existsSync(path.join(UPLOADS, "u20260101-000000-cccccc")), "a recent unfinished and an old finished upload stay");
} finally {
  srv.kill();
  rmSync(dataDir, { recursive: true, force: true }); rmSync(workDir, { recursive: true, force: true }); rmSync(tmp, { recursive: true, force: true });
}
done({ blankLine: false });
