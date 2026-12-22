// Server behaviour tests. Plain node, no dependencies:
//   node tests/server/run.mjs
// Spawns src/server.js on a free port with a temporary match folder and checks the
// security and HTTP behaviours from the 2026-12-17 review (M8, L1, /api/matches).
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync, readFileSync, rmSync, existsSync, readdirSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import path from "node:path";
import { TEMP_PREFIX, check, done, root } from "../lib/harness.mjs";

const ID = `${TEMP_PREFIX}server-${process.pid}`;
const ID2 = `${TEMP_PREFIX}server-${process.pid}-nomatch`;
const dir = path.join(root, "data", ID), dir2 = path.join(root, "data", ID2);
mkdirSync(dir, { recursive: true }); mkdirSync(dir2, { recursive: true });
writeFileSync(path.join(dir, "match.json"), JSON.stringify({ id: ID, title: "Server test", rallies: [] }));
writeFileSync(path.join(dir2, "calibration.json"), "{}");


const port = await new Promise((res) => { const s = net.createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); }); });
const srv = spawn(process.execPath, [path.join(root, "src/server.js")], { env: { ...process.env, PORT: String(port), HOST: "" }, stdio: ["ignore", "pipe", "inherit"] });
await new Promise((res) => srv.stdout.once("data", res));

function req(method, p, { headers = {}, body } = {}) {
  return new Promise((resolve, reject) => {
    const r = http.request({ host: "127.0.0.1", port, method, path: p, headers: { Host: `localhost:${port}`, ...headers } }, (res) => {
      const chunks = []; res.on("data", (c) => chunks.push(c));
      res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks).toString() }));
    });
    r.on("error", reject);
    if (body !== undefined) r.write(typeof body === "string" ? body : JSON.stringify(body));
    r.end();
  });
}
const JSONH = { "Content-Type": "application/json" };
const ovUrl = `/data/${ID}/overrides.json`;

try {
  // Host header guard (DNS rebinding)
  check((await req("GET", "/index.html")).status === 200, "loopback Host allowed");
  check((await req("GET", "/index.html", { headers: { Host: "127.0.0.1" } })).status === 200, "127.0.0.1 Host allowed");
  check((await req("GET", "/index.html", { headers: { Host: "evil.example" } })).status === 403, "foreign Host refused");
  check((await req("GET", "/index.html", { headers: { Host: `evil.example:${port}` } })).status === 403, "foreign Host with port refused");

  // /api/matches lists only folders with match.json, synthetic last
  const list = JSON.parse((await req("GET", "/api/matches")).body);
  check(list.some((m) => m.id === ID), "match folder listed");
  check(!list.some((m) => m.id === ID2), "folder without match.json not listed");
  const firstSynth = list.findIndex((m) => m.synthetic);
  check(firstSynth < 0 || list.slice(firstSynth).every((m) => m.synthetic), "synthetic matches last");
  check(list.find((m) => m.id === ID)?.pipeline === false, "a match without match_config.json: pipeline false");

  // A match nobody corrected yet: overrides.json answers 204 (nothing to apply), not 404.
  const none = await req("GET", ovUrl);
  check(none.status === 204 && none.body === "", "overrides.json not written yet -> 204, no body");
  check((await req("HEAD", ovUrl)).status === 204, "HEAD overrides.json not written yet -> 204");
  check((await req("GET", `/data/${ID2}/overrides.json`)).status === 404, "overrides.json of a folder without match.json -> 404");

  // Ranges and conditional GET
  const full = await req("GET", "/index.html");
  check((await req("GET", "/index.html", { headers: { Range: "bytes=0-1,5-6" } })).status === 200, "multi-range -> 200");
  const r1 = await req("GET", "/index.html", { headers: { Range: "bytes=0-9" } });
  check(r1.status === 206 && r1.body.length === 10, "single range -> 206");
  check((await req("GET", "/index.html", { headers: { Range: "bytes=999999-" } })).status === 416, "unsatisfiable -> 416");
  check((await req("GET", "/index.html", { headers: { "If-Modified-Since": full.headers["last-modified"] } })).status === 304, "If-Modified-Since -> 304");

  // Writes
  check((await req("PUT", ovUrl, { body: { a: 1 } })).status === 415, "PUT without JSON content type refused");
  check((await req("PUT", ovUrl, { headers: { ...JSONH, Host: "evil.example" }, body: {} })).status === 403, "PUT with foreign Host refused");
  check((await req("PUT", ovUrl, { headers: { ...JSONH, Origin: "http://evil.example" }, body: {} })).status === 403, "PUT cross-origin refused");
  check((await req("PUT", ovUrl, { headers: JSONH, body: [1] })).status === 400, "PUT array refused");
  const p1 = await req("PUT", ovUrl, { headers: { ...JSONH, Origin: `http://localhost:${port}` }, body: { players: { P1: { name: "A" } } } });
  check(p1.status === 200 && p1.headers.etag, "same-origin PUT ok with ETag");
  const stale = await req("PUT", ovUrl, { headers: { ...JSONH, "If-Match": '"stale"' }, body: {} });
  check(stale.status === 412, "PUT with stale If-Match -> 412");
  const g = await req("GET", ovUrl);
  check(g.headers.etag === p1.headers.etag, "GET overrides.json ETag matches PUT");
  check((await req("PUT", ovUrl, { headers: { ...JSONH, "If-Match": g.headers.etag }, body: JSON.parse(g.body) })).status === 200, "PUT with current If-Match ok");
  // Concurrent PATCHes all land (no lost update)
  await Promise.all(["P2", "P3", "P4"].map((p) => req("PATCH", ovUrl, { headers: JSONH, body: { players: { [p]: { name: p } } } })));
  await req("PATCH", ovUrl, { headers: JSONH, body: { rallies: { R001: null } } });
  const ov = JSON.parse(readFileSync(path.join(dir, "overrides.json"), "utf8"));
  check(ov.players.P1.name === "A" && ["P2", "P3", "P4"].every((p) => ov.players[p]?.name === p), "concurrent PATCHes merged");
  check(ov.rallies.R001 === null && ov.match_id === ID, "PATCH keeps null deletes and match_id");

  // Calibration points: a dedicated endpoint for matches that only have a match_config.json
  const cpUrl = `/data/${ID2}/calibration_points.json`;
  const good = { image_size: [1920, 1080], points: { far_left_corner: [779, 262], near_T: [940, 751], far_T: null } };
  check((await req("PUT", cpUrl, { headers: JSONH, body: good })).status === 404, "calibration points need match_config.json");
  writeFileSync(path.join(dir2, "match_config.json"), JSON.stringify({ match_id: ID2 }));
  check((await req("PUT", cpUrl, { body: good })).status === 415, "calibration points without JSON content type refused");
  check((await req("PUT", cpUrl, { headers: { ...JSONH, Origin: "http://evil.example" }, body: good })).status === 403, "calibration points cross-origin refused");
  check((await req("PUT", cpUrl, { headers: { ...JSONH, Host: "evil.example" }, body: good })).status === 403, "calibration points foreign Host refused");
  check((await req("PUT", cpUrl, { headers: JSONH, body: { ...good, points: { nowhere: [1, 1] } } })).status === 400, "unknown landmark refused");
  check((await req("PUT", cpUrl, { headers: JSONH, body: { ...good, points: { far_T: [5000, 1] } } })).status === 400, "point outside the image refused");
  check((await req("PUT", `/data/BAD!/calibration_points.json`, { headers: JSONH, body: good })).status === 400, "bad match id refused");
  const cp = await req("PUT", cpUrl, { headers: JSONH, body: good });
  const saved = JSON.parse(readFileSync(path.join(dir2, "calibration_points.json"), "utf8"));
  check(cp.status === 200 && saved.points.far_left_corner[0] === 779 && !("far_T" in saved.points), "calibration points saved (nulls dropped)");
  check(!("status" in saved), "no status unless the page sends one");
  check((await req("PUT", cpUrl, { headers: JSONH, body: { ...good, status: "approved" } })).status === 400, "unknown points status refused");
  // confirming an AI proposal (pipeline/calib_ai.py) keeps its record and sets the status
  writeFileSync(path.join(dir2, "calibration_points.json"), JSON.stringify({ ...good, status: "proposed", ai: { model: "stub", score: { ok: true } } }));
  const conf = await req("PUT", cpUrl, { headers: JSONH, body: { ...good, status: "confirmed" } });
  const confirmed = JSON.parse(readFileSync(path.join(dir2, "calibration_points.json"), "utf8"));
  check(conf.status === 200 && confirmed.status === "confirmed" && confirmed.ai?.model === "stub", "confirm keeps the AI record");
  check((await req("PUT", `/data/${ID2}/other.json`, { headers: JSONH, body: good })).status === 405, "other data files stay read-only");
  check(!readdirSync(dir2).some((f) => f.endsWith(".tmp")), "atomic writes leave no temp files");
  // The landmark names the server accepts are the ones the calibration page offers.
  const srvNames = [...readFileSync(new URL("../../src/server.js", import.meta.url), "utf8")
    .match(/const LANDMARKS = new Set\(\[([^\]]*)\]/)[1].matchAll(/"(\w+)"/g)].map((m) => m[1]).sort();
  const pageNames = [...readFileSync(new URL("../../web/js/calibrate.js", import.meta.url), "utf8")
    .matchAll(/^\s*\["(\w+)", /gm)].map((m) => m[1]).sort();
  check(srvNames.length === 12 && JSON.stringify(srvNames) === JSON.stringify(pageNames), "server and calibrate.js landmark lists match");

  // Pipeline status (pipeline/run.py status --json)
  const sl = await req("GET", "/api/status");
  check(sl.status === 200 && JSON.parse(sl.body).matches.some((m) => m.match === ID2), "status lists matches with a config");
  check((await req("GET", "/api/status?match=BAD!")).status === 400, "status: bad match id refused");
  check((await req("GET", `/api/status?match=${ID}`)).status === 404, "status: match without config -> 404");
  check((await req("GET", "/api/status", { headers: { "Sec-Fetch-Site": "cross-site" } })).status === 403, "status: cross-site fetch refused");
  const st = await req("GET", `/api/status?match=${ID2}`);
  const sd = st.status === 200 ? JSON.parse(st.body) : {};
  check(st.status === 200 && sd.stages?.some((x) => x.name === "fuse" && x.state === "missing"), "status of a new match: fuse missing");
} finally {
  srv.kill();
  rmSync(dir, { recursive: true, force: true }); rmSync(dir2, { recursive: true, force: true });
}
done({ blankLine: false });
