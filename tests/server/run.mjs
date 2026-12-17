// Server behaviour tests. Plain node, no dependencies:
//   node tests/server/run.mjs
// Spawns src/server.js on a free port with a temporary match folder and checks the
// security and HTTP behaviours from the 2026-12-17 review (M8, L1, /api/matches).
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync, readFileSync, rmSync, existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import http from "node:http";
import net from "node:net";
import path from "node:path";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const ID = `zz-servertest-${process.pid}`;
const ID2 = `zz-servertest-${process.pid}-nomatch`;
const dir = path.join(root, "data", ID), dir2 = path.join(root, "data", ID2);
mkdirSync(dir, { recursive: true }); mkdirSync(dir2, { recursive: true });
writeFileSync(path.join(dir, "match.json"), JSON.stringify({ id: ID, title: "Server test", rallies: [] }));
writeFileSync(path.join(dir2, "calibration.json"), "{}");

let failures = 0, passes = 0;
const check = (c, msg) => { if (c) passes++; else { failures++; console.error(`  FAIL ${msg}`); } };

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
} finally {
  srv.kill();
  rmSync(dir, { recursive: true, force: true }); rmSync(dir2, { recursive: true, force: true });
}
console.log(`${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
