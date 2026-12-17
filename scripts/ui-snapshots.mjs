#!/usr/bin/env node
// UI regression snapshots: prove a refactor of web/ does not change what the user sees.
//
//   node scripts/ui-snapshots.mjs record [--url http://localhost:3000] [--only <substr>]
//   node scripts/ui-snapshots.mjs check  [--url ...] [--only <substr>] [--tolerance 0] [--max-diff-pixels 0]
//
// record writes the baseline ($UI_REF, default work/golden/ui/baseline/); check writes
// $UI_OUT/current/ (default work/golden/ui/) and compares it with the baseline: DOM text and logs
// exactly, screenshots pixel by pixel (diff images in $UI_OUT/diff/). Exit code 1 on any
// difference. A git worktree sets UI_REF to the main checkout's baseline and its own UI_OUT; check
// writes nothing else. See docs/WEB.md "UI regression snapshots".
//
// Determinism: a fresh browser context per match and size (empty localStorage), fixed Date,
// seeded Math.random, HTMLMediaElement.play() disabled (nothing ever plays; the clock is moved only
// by exact seeks to mid-frame times), every <video> painted black (decode jitter), animations,
// transitions and the caret off, toasts hidden from pixels (their texts are logged instead), the
// mouse parked, and every screenshot repeated until two in a row are identical.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { mkdir, readFile, writeFile, readdir, rm } from "node:fs/promises";
import { existsSync, realpathSync, createReadStream, statSync } from "node:fs";
import http from "node:http";
import { homedir } from "node:os";
import net from "node:net";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
// UI_REF: the baseline to read (record writes it). UI_OUT: where current/ and diff/ go.
const REF = path.resolve(process.env.UI_REF || path.join(ROOT, "work/golden/ui/baseline"));
const UI_OUT = path.resolve(process.env.UI_OUT || path.join(ROOT, "work/golden/ui"));
const MATCHES = ["synthetic", "court7_2026-12-16"];
const SIZES = [{ width: 1280, height: 800 }, { width: 1920, height: 1080 }];
const FIXED_DATE = new Date("2026-12-17T12:00:00Z");

// --- args ---------------------------------------------------------------------------
const argv = process.argv.slice(2);
const mode = argv[0];
const opt = (name, dflt) => { const i = argv.indexOf(`--${name}`); return i > 0 ? argv[i + 1] : dflt; };
if (!["record", "check"].includes(mode)) {
  console.error("usage: node scripts/ui-snapshots.mjs record|check [--url <base>] [--only <substr>] [--tolerance <0-255>] [--max-diff-pixels <n>]");
  process.exit(2);
}
const ONLY = opt("only", null);
const TOL = Number(opt("tolerance", 0));            // per-channel difference ignored
const MAX_DIFF = Number(opt("max-diff-pixels", 0)); // differing pixels allowed per image
const OUT = mode === "record" ? REF : path.join(UI_OUT, "current");

/** realpath of p, or of its nearest existing ancestor plus the rest (p may not exist yet). */
function realish(p) {
  let head = p, tail = [];
  while (!existsSync(head)) { tail.unshift(path.basename(head)); head = path.dirname(head); }
  return path.join(realpathSync(head), ...tail);
}
if (mode === "record") {
  const root = realpathSync(ROOT), ref = realish(REF);
  if (!ref.startsWith(root + path.sep)) {
    // In a worktree whose work/ links to the main checkout, the default resolves outside too.
    console.error(`ui-snapshots record: the baseline ${ref} is outside this repo (${root}); refusing to overwrite a shared baseline`);
    process.exit(2);
  }
}

// --- server -------------------------------------------------------------------------
const freePort = () => new Promise((res, rej) => {
  const s = net.createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); }).on("error", rej);
});

// The repo's server refuses files whose real path leaves the repo, so in a worktree whose work/
// is a symlink to the main checkout it cannot serve the proxy video. A small front server
// forwards everything to it except GET / HEAD /work/**, which it serves read-only (with Range)
// from work/'s real directory.
const MEDIA_TYPES = { ".mp4": "video/mp4", ".webm": "video/webm", ".jpg": "image/jpeg", ".png": "image/png", ".json": "application/json" };
function serveWork(req, res) {
  const workDir = realpathSync(path.join(ROOT, "work"));
  let file;
  try {
    file = realpathSync(path.join(workDir, decodeURIComponent(new URL(req.url, "http://x").pathname.slice("/work/".length))));
  } catch { res.writeHead(404).end(); return; }
  if (!file.startsWith(workDir + path.sep)) { res.writeHead(403).end(); return; }
  const st = statSync(file);
  if (!st.isFile()) { res.writeHead(404).end(); return; }
  const headers = { "Content-Type": MEDIA_TYPES[path.extname(file).toLowerCase()] ?? "application/octet-stream", "Accept-Ranges": "bytes", "Last-Modified": st.mtime.toUTCString() };
  const m = /^bytes=(\d*)-(\d*)$/.exec(req.headers.range ?? "");
  let start = 0, end = st.size - 1, status = 200;
  if (m && (m[1] || m[2])) {
    if (m[1]) { start = Number(m[1]); if (m[2]) end = Math.min(end, Number(m[2])); }
    else start = Math.max(0, st.size - Number(m[2]));
    if (start > end) { res.writeHead(416, { "Content-Range": `bytes */${st.size}` }).end(); return; }
    status = 206; headers["Content-Range"] = `bytes ${start}-${end}/${st.size}`;
  }
  headers["Content-Length"] = end - start + 1;
  res.writeHead(status, headers);
  if (req.method === "HEAD") { res.end(); return; }
  createReadStream(file, { start, end }).pipe(res);
}

async function startFront(backendPort) {
  const port = await freePort();
  const srv = http.createServer((req, res) => {
    if ((req.method === "GET" || req.method === "HEAD") && req.url.startsWith("/work/") && existsSync(path.join(ROOT, "work"))) {
      try { return serveWork(req, res); } catch { if (!res.headersSent) res.writeHead(500); return res.end(); }
    }
    const up = http.request({ host: "127.0.0.1", port: backendPort, method: req.method, path: req.url, headers: { ...req.headers, host: `localhost:${backendPort}` } }, (r) => {
      res.writeHead(r.statusCode, r.headers); r.pipe(res);
    });
    up.on("error", () => { if (!res.headersSent) res.writeHead(502); res.end(); });
    req.pipe(up);
  });
  await new Promise((r) => srv.listen(port, "127.0.0.1", r));
  return { base: `http://localhost:${port}`, stop: () => srv.close() };
}

async function startServer() {
  const port = await freePort();
  const proc = spawn(process.execPath, ["src/server.js"], { cwd: ROOT, env: { ...process.env, PORT: String(port), HOST: "127.0.0.1" }, stdio: ["ignore", "ignore", "pipe"] });
  let stderr = "";
  proc.stderr.on("data", (d) => { stderr += d; });
  const base = `http://localhost:${port}`;
  for (let i = 0; i < 100; i++) {
    if (proc.exitCode != null) throw new Error(`server exited: ${stderr}`);
    try {
      if ((await fetch(`${base}/api/matches`)).ok) {
        const front = await startFront(port);
        return { base: front.base, stop: () => { front.stop(); proc.kill(); } };
      }
    } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 100));
  }
  proc.kill();
  throw new Error(`server did not start: ${stderr}`);
}

// --- PNG (8-bit RGB/RGBA, non-interlaced: what Chromium writes) ------------------------
function decodePng(buf) {
  let p = 8, w, h, ct, idat = [];
  while (p < buf.length) {
    const len = buf.readUInt32BE(p), type = buf.toString("ascii", p + 4, p + 8), data = buf.subarray(p + 8, p + 8 + len);
    if (type === "IHDR") {
      w = data.readUInt32BE(0); h = data.readUInt32BE(4); ct = data[9];
      if (data[8] !== 8 || (ct !== 2 && ct !== 6) || data[12] !== 0) throw new Error("unsupported PNG");
    } else if (type === "IDAT") idat.push(data);
    else if (type === "IEND") break;
    p += 12 + len;
  }
  const bpp = ct === 6 ? 4 : 3, stride = w * bpp, raw = zlib.inflateSync(Buffer.concat(idat));
  const out = Buffer.alloc(w * h * 4), cur = Buffer.alloc(stride), prev = Buffer.alloc(stride);
  for (let y = 0; y < h; y++) {
    const f = raw[y * (stride + 1)], row = raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1));
    for (let i = 0; i < stride; i++) {
      const a = i >= bpp ? cur[i - bpp] : 0, b = prev[i], c = i >= bpp ? prev[i - bpp] : 0;
      let v = row[i];
      if (f === 1) v += a; else if (f === 2) v += b; else if (f === 3) v += (a + b) >> 1;
      else if (f === 4) { const pp = a + b - c, pa = Math.abs(pp - a), pb = Math.abs(pp - b), pc = Math.abs(pp - c); v += pa <= pb && pa <= pc ? a : pb <= pc ? b : c; }
      cur[i] = v & 255;
    }
    for (let x = 0; x < w; x++) {
      const o = (y * w + x) * 4;
      out[o] = cur[x * bpp]; out[o + 1] = cur[x * bpp + 1]; out[o + 2] = cur[x * bpp + 2]; out[o + 3] = bpp === 4 ? cur[x * bpp + 3] : 255;
    }
    cur.copy(prev);
  }
  return { width: w, height: h, data: out };
}

const CRC = new Int32Array(256).map((_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c; });
const crc32 = (b) => { let c = -1; for (const x of b) c = CRC[(c ^ x) & 255] ^ (c >>> 8); return (c ^ -1) >>> 0; };
function encodePng({ width, height, data }) {
  const chunk = (type, body) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(body.length);
    const tb = Buffer.concat([Buffer.from(type, "ascii"), body]);
    const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(tb));
    return Buffer.concat([len, tb, crc]);
  };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(width, 0); ihdr.writeUInt32BE(height, 4); ihdr[8] = 8; ihdr[9] = 6;
  const raw = Buffer.alloc(height * (width * 4 + 1));
  for (let y = 0; y < height; y++) data.copy(raw, y * (width * 4 + 1) + 1, y * width * 4, (y + 1) * width * 4);
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ihdr), chunk("IDAT", zlib.deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
}

/** Pixels differing by more than TOL on any channel; a diff image (red on a dimmed copy). */
function comparePng(aBuf, bBuf) {
  const a = decodePng(aBuf), b = decodePng(bBuf);
  if (a.width !== b.width || a.height !== b.height) return { diff: Infinity, note: `size ${a.width}x${a.height} -> ${b.width}x${b.height}` };
  const img = Buffer.alloc(a.data.length);
  let diff = 0;
  for (let i = 0; i < a.data.length; i += 4) {
    const d = Math.max(Math.abs(a.data[i] - b.data[i]), Math.abs(a.data[i + 1] - b.data[i + 1]), Math.abs(a.data[i + 2] - b.data[i + 2]), Math.abs(a.data[i + 3] - b.data[i + 3]));
    if (d > TOL) { diff++; img[i] = 255; img[i + 1] = 0; img[i + 2] = 0; }
    else { const g = (a.data[i] + a.data[i + 1] + a.data[i + 2]) / 9; img[i] = img[i + 1] = img[i + 2] = g; }
    img[i + 3] = 255;
  }
  return { diff, ratio: diff / (a.width * a.height), image: diff ? encodePng({ width: a.width, height: a.height, data: img }) : null };
}

// --- page hooks ---------------------------------------------------------------------
// Injected before any app script: deterministic randomness, no playback.
function initHooks() {
  let s = 0x2545f491;
  Math.random = () => { s ^= s << 13; s ^= s >>> 17; s ^= s << 5; return (s >>> 0) / 4294967296; };
  HTMLMediaElement.prototype.play = function () { return Promise.resolve(); };
  // Toast texts: kept in a list (toasts are timed, so they are hidden from screenshots).
  window.__toasts = [];
  new MutationObserver((muts) => {
    for (const m of muts) for (const n of m.addedNodes) if (n.nodeType === 1 && n.classList?.contains("toast")) window.__toasts.push(n.innerText || n.textContent);
  }).observe(document, { childList: true, subtree: true });
}

const FREEZE_CSS = `
*, *::before, *::after { animation: none !important; transition: none !important; caret-color: transparent !important; }
video { filter: brightness(0) !important; }
.toasts { visibility: hidden !important; }
/* Dotted underlines rasterise with one of two dot phases from run to run: draw them solid. */
* { text-decoration-style: solid !important; }
`;

// Text of what is on screen: header, tab row (and what overflowed into More), visible panes, open menus.
function domDump() {
  const vis = (el) => el && !el.hidden && el.offsetParent !== null;
  const out = [`url: ${location.pathname}${location.search}`];
  const tabs = [...document.querySelectorAll("nav.tabs button.tab:not(.tab-more)")];
  out.push("tabs: " + tabs.filter((b) => !b.hidden).map((b) => b.textContent + (b.getAttribute("aria-selected") === "true" ? "*" : "")).join(" | "));
  const more = document.querySelector("nav.tabs .tab-more");
  out.push("more: " + (more && !more.hidden ? `[${more.innerText}] ` + tabs.filter((b) => b.hidden).map((b) => b.textContent).join(" | ") : "(none)"));
  const head = document.querySelector("header.app-head");
  if (head) out.push("--- header", head.querySelector(".match-meta")?.innerText ?? "", head.querySelector(".scoreboard")?.innerText ?? "");
  for (const p of document.querySelectorAll("main .pane")) if (vis(p)) out.push(`--- pane ${p.id}`, p.innerText);
  for (const m of document.querySelectorAll(".tab-menu, [role=dialog], [role=menu]")) if (vis(m)) out.push(`--- open ${m.className || m.getAttribute("role")}`, m.innerText);
  return out.join("\n") + "\n";
}

// --- run ----------------------------------------------------------------------------
const require = createRequire(import.meta.url);
const { chromium } = require(require.resolve("playwright", { paths: [path.join(ROOT, "scripts"), ROOT, path.join(homedir(), "browser-tools")] }));

async function session(browser, base, matchId, size, stats) {
  const dir = path.join(OUT, matchId, `${size.width}x${size.height}`);
  await mkdir(dir, { recursive: true });
  const context = await browser.newContext({ viewport: size, deviceScaleFactor: 1, locale: "en-GB", timezoneId: "UTC", reducedMotion: "reduce", colorScheme: "dark" });
  await context.addInitScript(initHooks);
  const page = await context.newPage();
  await page.clock.setFixedTime(FIXED_DATE);

  const log = { console: [], pageerror: [], requestfailed: [], http_errors: [] };
  const rel = (u) => u.replace(base, "");
  page.on("console", (m) => { if (["error", "warning"].includes(m.type())) log.console.push(`${m.type()}: ${m.text().replace(/https?:\/\/localhost:\d+/g, "")}`); });
  page.on("pageerror", (e) => log.pageerror.push(String(e.stack || e).replace(/https?:\/\/localhost:\d+/g, "")));
  let inflight = 0;
  const isMedia = (r) => r.resourceType() === "media";
  page.on("request", (r) => { if (!isMedia(r)) inflight++; });
  page.on("requestfinished", (r) => { if (!isMedia(r)) inflight--; });
  page.on("requestfailed", (r) => {
    if (!isMedia(r)) inflight--;
    const err = r.failure()?.errorText ?? "";
    if (isMedia(r) && /ABORTED/.test(err)) return;   // seeking a <video> aborts its range requests
    log.requestfailed.push(`${r.method()} ${rel(r.url())} ${err}`);
  });
  page.on("response", (r) => { if (r.status() >= 400) log.http_errors.push(`${r.status()} ${r.request().method()} ${rel(r.url())}`); });

  async function settle() {
    await page.waitForFunction(() => document.fonts.status === "loaded" && !document.querySelector(".view-loading"), null, { timeout: 120000 });
    let quiet = 0;
    for (let i = 0; i < 600 && quiet < 3; i++) { quiet = inflight === 0 ? quiet + 1 : 0; await page.waitForTimeout(100); }
    await page.waitForFunction(() => [...document.images].every((i) => i.complete) && [...document.querySelectorAll("video")].every((v) => !v.seeking), null, { timeout: 30000 });
    let prev = null;
    for (let i = 0; i < 50; i++) {                      // DOM text stable for 200 ms
      const cur = await page.evaluate(domDump);
      if (cur === prev) break;
      prev = cur; await page.waitForTimeout(200);
    }
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
    await page.mouse.move(size.width - 1, size.height - 1);
  }

  let step = "load";
  async function shoot(name, selector = null) {
    step = name;
    if (ONLY && !`${matchId}/${size.width}x${size.height}/${name}`.includes(ONLY)) return;
    const target = selector ? page.locator(selector).first() : page;
    if (selector && !(await target.isVisible())) { log.console.push(`snapshot: ${name}: ${selector} not visible`); return; }
    // Sticky elements get their own compositing layer some of the time, and dotted underlines and
    // fractional borders then rasterise a pixel differently. The page is not scrolled, so sticky
    // and relative place them the same: make them relative for the screenshot.
    await page.evaluate(() => {
      for (const el of document.querySelectorAll("body *")) if (getComputedStyle(el).position === "sticky") { el.dataset.snapSticky = ""; el.style.setProperty("position", "relative", "important"); }
    });
    let last = null, buf = null, tries = 0;
    for (; tries < 8; tries++) {                         // until two screenshots in a row agree
      buf = await target.screenshot({ animations: "disabled", caret: "hide", scale: "css", ...(selector ? {} : { fullPage: true }) });
      if (last && buf.equals(last)) break;
      last = buf; await page.waitForTimeout(150);
    }
    await page.evaluate(() => {
      for (const el of document.querySelectorAll("[data-snap-sticky]")) { el.style.removeProperty("position"); delete el.dataset.snapSticky; }
    });
    if (tries >= 8) stats.unstable.push(`${matchId}/${size.width}x${size.height}/${name}`);
    stats.retries += Math.max(0, tries - 1);
    await writeFile(path.join(dir, `${name}.png`), buf);
    if (!selector) await writeFile(path.join(dir, `${name}.txt`), await page.evaluate(domDump));
    stats.shots++;
  }

  /** Seek the Player to t with the media clock and wait for that picture. */
  async function seek(t) {
    await page.evaluate((t) => window.padel.player.seek(t), t);
    await page.waitForFunction((t) => {
      const c = window.padel.player.clock;
      if (Math.abs(c.t - t) > 1e-6 || c.seeking) return false;
      return !c.hasVideo || (c.pictureTime != null && Math.abs(c.pictureTime - t) < 0.04);
    }, t, { timeout: 30000 }).catch(() => log.console.push(`snapshot: picture for t=${t} not presented`));
  }

  async function openTab(id) {
    step = `open tab ${id}`;
    const btn = page.locator(`nav.tabs button.tab[data-id="${id}"]`);
    if (await btn.isVisible()) await btn.click();
    else { await page.locator("nav.tabs .tab-more").click(); await page.locator(`.tab-menu-item[data-id="${id}"]`).click(); }
    await settle();
  }

  // /api/status reports the pipeline's files on disk, which other work changes: record keeps the
  // answer next to the baseline and check replays it, so the Pipeline tab compares the UI only.
  const statusFile = path.join(REF, matchId, `${size.width}x${size.height}`, "api-status.json");
  await page.route((u) => u.pathname === "/api/status", async (route) => {
    if (mode === "check" && existsSync(statusFile)) {
      const { status, body } = JSON.parse(await readFile(statusFile, "utf8"));
      return route.fulfill({ status, contentType: "application/json", body });
    }
    const res = await route.fetch();
    const body = await res.text();
    if (mode === "record") await writeFile(statusFile, JSON.stringify({ status: res.status(), body }) + "\n");
    return route.fulfill({ response: res, body });
  });

  // Never write data/ from a snapshot run: a write is logged (and compared) instead of sent.
  await page.route((u) => u.pathname.startsWith("/data/"), (route) => {
    const r = route.request();
    if (r.method() === "GET" || r.method() === "HEAD") return route.continue();
    log.console.push(`snapshot: blocked ${r.method()} ${rel(r.url())}`);
    return route.fulfill({ status: 503, body: "" });
  });

  try {
    await page.goto(`${base}/?match=${encodeURIComponent(matchId)}`);
    await page.addStyleTag({ content: FREEZE_CSS });
    await page.waitForFunction(() => window.padel?.player, null, { timeout: 120000 });
    await page.waitForFunction(() => { const c = window.padel.player.clock; return (c.hasVideo && c.video.readyState >= 1) || c.error; }, null, { timeout: 60000 });
    const info = await page.evaluate(() => ({ hasVideo: window.padel.player.clock.hasVideo, error: window.padel.player.clock.error }));
    if (!info.hasVideo) log.console.push(`snapshot: no video (${info.error})`);
    // A fixed time inside the third rally, at the middle of a 25 fps frame.
    const T = await page.evaluate(() => {
      const r = window.padel.match.rallies[Math.min(2, window.padel.match.rallies.length - 1)];
      return (Math.round((r.start_t + 1.5) * 25) + 0.5) / 25;
    });
    await page.evaluate(() => window.padel.state.patch("layers", { court: true, boxes: true, players: true, trail: true, bounces: true, hits: true }));
    await seek(T);
    await settle();
    await shoot("viewer");
    await shoot("viewer-overlay", "canvas.overlay");
    await shoot("viewer-minimap", "svg.minimap");

    await page.keyboard.press("n");                       // Next rally (N)
    await page.waitForFunction(() => !window.padel.player.clock.seeking);
    const tn = await page.evaluate(() => window.padel.player.clock.t);
    await seek(tn);
    await settle();
    await shoot("viewer-next-rally");
    await shoot("viewer-next-rally-overlay", "canvas.overlay");

    if (await page.locator("nav.tabs .tab-more").isVisible()) {
      await page.locator("nav.tabs .tab-more").click();
      await settle();
      await shoot("more-menu");
      await page.keyboard.press("Escape");
    }

    await seek(T);
    const ids = await page.$$eval("nav.tabs button.tab:not(.tab-more)", (bs) => bs.map((b) => b.dataset.id).filter((x) => x !== "viewer"));
    for (const id of ids) {
      await openTab(id);
      await shoot(`view-${id}`);
      if (id === "replay") await shoot("view-replay-canvas", "#pane-replay canvas");
      if (id === "playercard") {                          // another player's card
        const chip = page.locator('#pane-playercard .pv-chips[aria-label="Player"] .pv-chip').nth(1);
        if (await chip.count()) { await chip.click(); await settle(); await shoot("view-playercard-2nd"); }
      }
    }
    await openTab("viewer");
    await shoot("viewer-back");

    if (size === SIZES[0]) {                              // a narrow window: tabs overflow into "More"
      await page.setViewportSize({ width: 1024, height: size.height });
      await settle();
      await shoot("narrow-viewer");
      const more = page.locator("nav.tabs .tab-more");
      if (await more.isVisible()) {
        await more.click();
        await settle();
        await shoot("narrow-more-menu");
        const last = page.locator(".tab-menu-item").last();
        const id = await last.getAttribute("data-id");
        await last.click();                               // the More button now shows that tab's title
        await settle();
        await shoot(`narrow-more-active-${id}`);
      } else log.console.push("snapshot: no More menu at 1024 px");
      await page.setViewportSize(size);
    }

    log.toasts = await page.evaluate(() => window.__toasts);
  } catch (err) {
    throw new Error(`${step}: ${String(err.message ?? err).split("\n")[0]}`);
  } finally {
    await context.close();
  }
  for (const k of Object.keys(log)) log[k] = [...new Set(log[k])].sort();
  await writeFile(path.join(dir, "log.json"), JSON.stringify(log, null, 1) + "\n");
  return log;
}

async function listFiles(dir) {
  if (!existsSync(dir)) return [];
  const out = [];
  for (const e of await readdir(dir, { withFileTypes: true, recursive: true })) if (e.isFile()) out.push(path.relative(dir, path.join(e.parentPath ?? e.path, e.name)));
  return out.sort();
}

async function compare() {
  const B = REF, C = path.join(UI_OUT, "current"), D = path.join(UI_OUT, "diff");
  await rm(D, { recursive: true, force: true });
  const inScope = (f) => !f.endsWith("api-status.json") && ran.some((k) => f.startsWith(k + path.sep)) && (!ONLY || f.includes(ONLY) || f.endsWith("log.json"));
  const base = (await listFiles(B)).filter(inScope), cur = new Set((await listFiles(C)).filter(inScope));
  const fails = [];
  for (const f of base) {
    if (!cur.has(f)) { fails.push(`missing: ${f}`); continue; }
    cur.delete(f);
    const [a, b] = await Promise.all([readFile(path.join(B, f)), readFile(path.join(C, f))]);
    if (f.endsWith(".png")) {
      if (a.equals(b)) continue;
      const r = comparePng(a, b);
      if (r.diff > MAX_DIFF) {
        fails.push(`pixels: ${f}: ${r.note ?? `${r.diff} px (${(r.ratio * 100).toFixed(3)} %)`}`);
        if (r.image) { await mkdir(path.dirname(path.join(D, f)), { recursive: true }); await writeFile(path.join(D, f), r.image); }
      }
    } else if (!a.equals(b)) {
      const la = a.toString().split("\n"), lb = b.toString().split("\n");
      const i = la.findIndex((l, k) => l !== lb[k]);
      fails.push(`text: ${f} line ${i + 1}:\n    - ${la[i]?.slice(0, 200)}\n    + ${lb[i]?.slice(0, 200)}`);
    }
  }
  for (const f of cur) fails.push(`new (not in baseline): ${f}`);
  return { fails, compared: base.length };
}

const t0 = Date.now();
let server = null;
if (!opt("url")) server = await startServer();
const base = (opt("url") ?? server.base).replace(/\/$/, "");
const browser = await chromium.launch({ args: ["--font-render-hinting=none", "--disable-gpu", "--force-color-profile=srgb", "--hide-scrollbars", "--disable-partial-raster", "--num-raster-threads=1", "--disable-lcd-text"] });
const stats = { shots: 0, retries: 0, unstable: [], flaky: [] };
const ran = [];
let code = 0;
const NO_RETRY = argv.includes("--no-retry");
const sessions = [];
for (const m of MATCHES) for (const sz of SIZES) {
  // --only that names another match or size skips the whole session.
  if (ONLY && (MATCHES.some((x) => x !== m && ONLY.includes(x)) || (/\d+x\d+/.test(ONLY) && !ONLY.includes(`${sz.width}x${sz.height}`)))) continue;
  sessions.push({ m, sz, key: `${m}/${sz.width}x${sz.height}` });
}
ran.push(...sessions.map((x) => x.key));
const logs = {};
async function runSession({ m, sz, key }) {
  for (let attempt = 1; ; attempt++) {
    process.stdout.write(`${key} ... `);
    const ts = Date.now();
    try {
      logs[key] = await session(browser, base, m, sz, stats);
      console.log(`${((Date.now() - ts) / 1000).toFixed(1)} s`);
      return true;
    } catch (err) {
      console.log(`failed (${String(err.message ?? err).split("\n")[0]})`);
      stats.flaky.push(`${key}: session error on attempt ${attempt}: ${String(err.message ?? err).split("\n")[0]}`);
      if (attempt >= 2) return false;
    }
  }
}
try {
  if (!ONLY) await rm(OUT, { recursive: true, force: true });
  for (const x of sessions) if (!(await runSession(x))) code = 1;
  if (mode === "check" && !code) {
    let { fails, compared } = await compare();
    if (fails.length && !NO_RETRY) {
      // A difference that a second run does not repeat is flakiness, not a regression: re-run the
      // sessions that differ once and keep the result only if it matches the baseline exactly.
      const first = fails;
      const again = sessions.filter((x) => first.some((f) => f.includes(x.key + "/")));
      console.log(`${first.length} difference(s); re-running ${again.map((x) => x.key).join(", ")} once`);
      for (const x of again) if (!(await runSession(x))) code = 1;
      ({ fails, compared } = await compare());
      const cleared = first.filter((f) => !fails.some((g) => g.split(":")[1] === f.split(":")[1]));
      if (cleared.length) stats.flaky.push(...cleared.map((f) => `passed on retry: ${f.split("\n")[0]}`));
    }
    if (fails.length) { console.log(`FAIL: ${fails.length} difference(s) against the baseline (diff images in ${path.join(UI_OUT, "diff")}):\n  ${fails.join("\n  ")}`); code = 1; }
    else console.log(`OK: ${compared} files match the baseline`);
  }
  const problems = Object.entries(logs).flatMap(([k, l]) => [...l.console, ...l.pageerror, ...l.requestfailed, ...l.http_errors].map((x) => `  ${k}: ${x}`));
  if (problems.length) console.log(`console / network problems recorded (compared exactly in check):\n${[...new Set(problems)].join("\n")}`);
  if (stats.unstable.length) { console.log(`never stable (8 screenshots differ): ${stats.unstable.join(", ")}`); code = 1; }
  if (stats.flaky.length) console.log(`flakiness seen:\n  ${stats.flaky.join("\n  ")}`);
  console.log(`${stats.shots} screenshots (${stats.retries} extra for stability) in ${OUT}`);
} finally {
  await browser.close();
  server?.stop();
}
console.log(`done in ${((Date.now() - t0) / 1000).toFixed(1)} s`);
process.exit(code);
