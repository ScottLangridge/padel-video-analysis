// The Add match wizard's logic without a browser: job -> step cards and texts (web/js/jobs/status.js),
// the facts form <-> match_config phases (wizard/facts.js), the player crops and names (wizard/players.js),
// the resumable upload against a stubbed server (wizard/upload.js), the header switcher (ui/matchswitch.js).
//   node tests/views/wizard.mjs
import { steps, currentStep, headline, workerLine, liveLine, approvalOf, approvalText, fmtEta, wizardUrl, teamsText } from "../../web/js/jobs/status.js";
import { poller } from "../../web/js/wizard/poll.js";
import { parseTime, showTime, formToPhases, phasesToForm } from "../../web/js/wizard/facts.js";
import { cropStyle, namesPatch } from "../../web/js/wizard/players.js";
import { uploadFile, nextChunk, backoff } from "../../web/js/wizard/upload.js";
import { matchLabel, switchTarget, firstReady } from "../../web/js/ui/matchswitch.js";
import { check, done } from "../lib/harness.mjs";

// --- status texts
const base = { match: "court3_x", worker: { online: true, running: null }, pending: [], outcomes: [],
  config: { title: "T", duration: 3600, proxy: "/work/court3_x/proxy/match_720p25.mp4", phases: null },
  files: { match: false, players: false, calibration: false, calibration_points: null } };
const job = (over) => ({ match: "court3_x", state: "running", phase: "local", astra: true, needs: [], confirmed: {}, ...over });
const byId = (cards) => Object.fromEntries(cards.map((c) => [c.id, c]));

let c = byId(steps({ ...base, job: job({ phase: "new", live: { stage: "proxy", percent: 40, eta_s: 300 } }), config: { ...base.config, proxy: null } }));
check(c.prepare.state === "running" && c.facts.state === "waiting" && c.players.state === "waiting", "phase new: preparing, facts and players later");
c = byId(steps({ ...base, job: job({ live: { stage: "players", percent: 41.7, done: 25, total: 60, unit: "chunks", eta_s: 2900 } }) }));
check(c.prepare.state === "done" && c.facts.state === "ready" && c.process.state === "running", "local phase: facts can be entered early");
check(/players · 42 % \(25\/60 chunks\) · about 48 min left/.test(c.process.text), `live line: ${c.process.text}`);
c = byId(steps({ ...base, job: job({ state: "needs_you", phase: "local", needs: [{ id: "calibration", text: "Calibrate the court" }] }),
  files: { ...base.files, calibration_points: { status: "proposed" } } }));
check(c.calibration.state === "needs" && /The AI placed the court points/.test(c.calibration.text), "needs calibration: an AI proposal to confirm");
c = byId(steps({ ...base, job: job({ state: "needs_you", phase: "local", needs: [{ id: "calibration", text: "Check", proposal: { ok: false, why: "far_T far off", rms_px: 4.1, points: 9 } }] }),
  files: { ...base.files, calibration_points: { status: "proposed", points: 9 } } }));
check(c.calibration.text === "The AI placed 9 court points. Check it closely: far_T far off. Check them and confirm.", `proposal score: ${c.calibration.text}`);
c = byId(steps({ ...base, job: job({ state: "needs_you", phase: "local", needs: [{ id: "calibration", text: "Calibrate", error: "claude timed out" }] }) }));
check(c.calibration.state === "needs" && /AI pass failed: claude timed out/.test(c.calibration.text), "AI pass failed: place the points");
c = byId(steps({ ...base, job: job({ state: "needs_you", phase: "local", needs: [{ id: "calibration", text: "Check" }] }),
  files: { ...base.files, calibration_points: { status: "confirmed" } } }));
check(c.calibration.state === "sent", "confirmed on the page, the worker has not noticed yet: sent");
const qJob = job({ state: "needs_you", phase: "local", needs: [{ id: "calibration", text: "x", quality: true, error: "landmark RMS 3.1 px > 2.5", at: "2026-12-22T10:00:00" }] });
c = byId(steps({ ...base, job: qJob, files: { ...base.files, calibration: true, calibration_points: { status: "confirmed", saved: "2026-12-01T10:00:00Z" } } }));
check(c.calibration.state === "needs" && /fit looks poor.*RMS 3\.1/.test(c.calibration.text), `poor fit: needs you with the reason (${c.calibration.text})`);
c = byId(steps({ ...base, job: qJob, files: { ...base.files, calibration: true, calibration_points: { status: "confirmed", saved: "2026-12-23T10:00:00Z" } } }));
check(c.calibration.state === "sent", "poor fit: points saved after it = sent");
c = byId(steps({ ...base, job: qJob, pending: [{ kind: "run" }] }));
check(c.calibration.state === "sent", "poor fit: go on as it is (run pending) = sent");
c = byId(steps({ ...base, job: job({ phase: "calib" }) }));
check(c.calibration.state === "running" && c.prepare.state === "done" && c.process.state === "waiting", "the AI pass runs");
check(currentStep(steps({ ...base, job: job({ state: "needs_you", needs: [{ id: "calibration" }] }) })) === "calibration", "the open step is the one that needs you");
c = byId(steps({ ...base, job: job({ phase: "gate" }), files: { ...base.files, calibration: true, calibration_points: { status: "confirmed" } } }));
check(c.calibration.state === "done" && /Confirmed/.test(c.calibration.text), "calibration confirmed on the page");
c = byId(steps({ ...base, job: job({ phase: "gate" }), files: { ...base.files, calibration: true } }));
check(c.calibration.state === "done" && /automatically/.test(c.calibration.text), "same-camera calibration: done, can be checked");
const est = { calls: 12, input_tokens: 1300000, output_tokens: 50000, usd_api_equivalent: 10.6, rows: [{ stage: "astra_annotate", calls: 10 }] };
const gateJob = job({ state: "needs_you", phase: "gate", needs: [{ id: "players", text: "Confirm the players" }, { id: "facts", text: "Confirm the match facts" }, { id: "astra_approval", text: "Approve", estimate: est }] });
c = byId(steps({ ...base, job: gateJob, files: { ...base.files, players: true } }));
check(c.players.state === "needs" && c.facts.state === "needs" && c.astra.state === "needs", "gate: players, facts and Astra need you");
check(c.astra.text === "12 calls · 1.30M input tokens · 50k output · ~$11 at API prices", `approval text: ${c.astra.text}`);
check(approvalOf(gateJob).usd === 10.6 && approvalOf(job()) === null, "approvalOf");
check(approvalText({ ...approvalOf(gateJob), usd: null }).endsWith("50k output"), "approval without dollars (an older worker)");
c = byId(steps({ ...base, job: gateJob, pending: [{ kind: "confirm", items: ["facts"] }, { kind: "approve" }] }));
check(c.facts.state === "sent" && c.astra.state === "sent" && c.players.state === "needs", "pending confirm / approve show as sent");
c = byId(steps({ ...base, job: job({ state: "queued", phase: "gate", confirmed: { facts: "x" } }), pending: [{ kind: "confirm", items: ["players"] }], files: { ...base.files, players: true } }));
check(c.facts.state === "done" && c.players.state === "sent", "confirmed and sent");
c = byId(steps({ ...base, job: job({ astra: false, phase: "end", state: "done" }), files: { ...base.files, match: true } }));
check(c.astra.state === "skipped" && c.process.state === "done" && c.done.state === "done", "no Astra: skipped; done: open the match");
c = byId(steps({ ...base, job: job({ state: "failed", phase: "local", error: { stage: "players", message: "boom\nTraceback\nValueError: x" } }) }));
check(c.process.state === "failed" && c.process.text === "ValueError: x", "failed: the last line of the error");
check(headline({ ...base, job: null, pending: [{ kind: "new" }] }).text === "Sent to the worker", "headline: sent, no job yet");
check(headline({ ...base, job: job({ state: "waiting_credits", wait_until: "2026-12-22T15:00:00" }) }).detail === "Resumes around 2026-12-22 15:00", "headline: credits");
check(!workerLine({ online: false, heartbeat_at: null }).online && /offline/.test(workerLine(null).text), "worker offline");
check(workerLine({ online: true, running: "court3_x" }).text === "Worker running court3_x", "worker running a match");
check(liveLine(job({ state: "queued", live: { stage: "x" } })) === null, "no live line unless running");
check(fmtEta(30) === "under a minute" && fmtEta(3725) === "1 h 2 min" && fmtEta(null) === null, "fmtEta");
check(wizardUrl("a_b", "facts") === "/wizard.html?match=a_b#facts", "wizard deep link");

// --- facts form
check(parseTime("1:02:03") === 3723 && parseTime("62:03") === 3723 && parseTime("90.5") === 90.5 && parseTime("") === null && Number.isNaN(parseTime("1h")), "parseTime");
check(showTime(3723) === "1:02:03" && showTime(90.5) === "1:30.5" && showTime(null) === "", "showTime");
const form = { warmupEnd: 537.5, matchStart: 540, matchEnd: 3872.2, bestOf: "3", finalSet: "set", complete: true, winner: "A", setsA: 2, setsB: 0, practiceAfter: true, note: "" };
const r = formToPhases(form, 5354.04);
check(!r.error && r.phases.length === 3 && r.phases[0].t1 === 537.5 && r.phases[2].t0 === 3872.2 && r.phases[2].t1 === 5354.04, "form -> warm-up, match, practice");
check(JSON.stringify(r.phases[1].result) === JSON.stringify({ winner_team: "A", sets_won: [2, 0], source: "the players (web wizard)" }) && r.phases[1].format.best_of === 3, "result and format");
check(/agree/.test(formToPhases({ ...form, winner: "B" }, 6000).error), "winner vs sets");
check(/before the match/.test(formToPhases({ ...form, warmupEnd: 600 }, 6000).error), "warm-up after the start refused");
check(/needed/.test(formToPhases({ ...form, matchEnd: null }, 6000).error), "match end needed");
check(/outside/.test(formToPhases({ ...form, matchEnd: 9000 }, 6000).error), "outside the video refused");
check(formToPhases({ ...form, warmupEnd: null, winner: "", setsA: null, setsB: null, practiceAfter: false }, 6000).phases.length === 1, "only a match phase");
const back = phasesToForm(r.phases);
check(back.warmupEnd === 537.5 && back.matchStart === 540 && back.setsA === 2 && back.winner === "A" && back.practiceAfter && back.complete, "phases -> form round trip");
check(phasesToForm(null).bestOf === 3 && phasesToForm(null).matchStart === null, "no phases: defaults");

// --- teams: from the line-up at the match start, not P1 + P2
const tt = teamsText({ teams: { A: ["P1", "P4"], B: ["P2", "P3"] }, near: "B" }, { P1: "Scott", P4: "Dave" });
check(tt.A === "Scott + Dave" && tt.B === "P2 + P3" && /team B starts at the near end/.test(tt.hint), `teams from the line-up: ${tt.hint}`);
check(!/near end/.test(teamsText({ teams: { A: ["P1", "P2"], B: ["P3", "P4"] }, near: null }).hint), "no near end when the line-up does not say");
check(/pair with P1/.test(teamsText(null).hint) && teamsText(null).A === "P1's pair", "before player tracking: team A is P1's pair");

// --- players
const cs = cropStyle([1354, 774, 195, 228], [1920, 1080], 150);
check(cs.height === "150px" && parseFloat(cs.width) > 100 && cs.backgroundPosition.startsWith("-"), `crop style ${JSON.stringify(cs)}`);
const edge = cropStyle([0, 0, 40, 80], [1920, 1080], 100);
check(edge.backgroundPosition === "0px 0px" || edge.backgroundPosition === "-0px -0px", "crop at the picture's edge stays inside");
check(JSON.stringify(namesPatch({ P1: " Scott ", P2: "", P3: "Dave" }, { P3: "Dave" })) === JSON.stringify({ players: { P1: { name: "Scott" } } }), "names patch: only typed changes");
check(namesPatch({ P1: "" }, {}) === null, "nothing typed: no patch");

// --- upload against a stub server that drops a chunk and loses the connection once
check(nextChunk(10, 25, 8).end === 18 && nextChunk(24, 25, 8).end === 25 && backoff(1) === 1 && backoff(10) === 30, "chunk plan, backoff");
{
  const data = new Uint8Array(100).map((_, i) => i);
  const store = { received: 0, bytes: [], submitted: false };
  let calls = 0;
  const reply = (status, body) => new Response(JSON.stringify(body), { status });
  const fetchImpl = async (url, opts = {}) => {
    calls++;
    if (url === "/api/uploads" && opts.method === "POST") return reply(201, { id: "u1", received: 0, complete: false });
    if (url.endsWith("/submit")) { store.submitted = true; return reply(200, { id: "u1", request: "r.json", match: null }); }
    if (url.startsWith("/api/uploads/u1?offset=")) {
      if (calls === 4) throw new TypeError("network down");                    // Wi-Fi drop
      const off = Number(url.split("=")[1]), buf = new Uint8Array(await opts.body.arrayBuffer());
      if (off !== store.received) return reply(409, { received: store.received });
      if (calls === 3) { store.bytes.push(...buf.slice(0, 5)); store.received += 5; return reply(500, "half a chunk"); }   // server got part
      store.bytes.push(...buf); store.received += buf.length;
      return reply(200, { received: store.received, complete: store.received === 100 });
    }
    if (url === "/api/uploads/u1") return reply(200, { received: store.received });
    throw new Error(`unexpected ${url}`);
  };
  const progress = [];
  const origSetTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn) => origSetTimeout(fn, 0);                         // no real waiting for the backoff
  const res = await uploadFile(Object.assign(new Blob([data]), { name: "m.mp4" }), { fetchImpl, chunk: 30, onProgress: (p) => progress.push(p) });
  globalThis.setTimeout = origSetTimeout;
  check(store.submitted && res.request === "r.json", "upload submitted at the end");
  check(store.bytes.length === 100 && store.bytes.every((b, i) => b === i), "every byte once, in order, after a partial chunk and a lost connection");
  check(progress.some((p) => p.retrying) && progress.at(-1).received === 100, "progress reports the retry and the end");
}

{
  // A full disk (507) stops the upload with the server's message instead of retrying forever.
  const fetchImpl = async (url) => (url === "/api/uploads" ? new Response(JSON.stringify({ id: "u2", received: 0, complete: false }), { status: 201 })
    : new Response(JSON.stringify({ error: "Not enough disk space: 1.0 GB free" }), { status: 507 }));
  const err = await uploadFile(Object.assign(new Blob([new Uint8Array(10)]), { name: "m.mp4" }), { fetchImpl, chunk: 5 }).then(() => null, (e) => e);
  check(/disk space/.test(err?.message), "507: the upload stops with the disk message");
}

// --- polling: refresh() during an in-flight poll does not start a second loop
{
  const timers = new Map();
  let nextId = 1, ticks = 0, release = null;
  const setTimer = (fn) => { const id = nextId++; timers.set(id, fn); return id; };
  const clearTimer = (id) => timers.delete(id);
  const p = poller(() => { ticks++; return new Promise((res) => { release = res; }); }, () => 3000, { setTimer, clearTimer });
  const first = p.refresh();
  p.refresh(); p.refresh();                       // a button and the tab coming back, while the poll waits
  release(); await Promise.resolve(); await new Promise((r) => setImmediate(r));
  release(); await first;
  check(ticks === 2 && timers.size === 1, `overlapping refreshes: one more tick, one timer (${ticks} ticks, ${timers.size} timers)`);
  const [[id, fn]] = timers; timers.delete(id);
  const t = fn(); release(); await t;
  check(ticks === 3 && timers.size === 1, "the timer's poll schedules exactly one next one");
  p.stop();
  check(timers.size === 0, "stop clears the timer");
}

// --- match switcher
const list = [{ id: "new1", title: "Court 3", ready: false, job: { state: "needs_you" } }, { id: "court7", title: "Court 7", ready: true }];
check(matchLabel(list[0]) === "Court 3 (needs you)" && matchLabel(list[1]) === "Court 7", "switcher labels");
check(switchTarget(list[0], "http://h/?match=court7&view=stats") === "/wizard.html?match=new1", "a match being added opens the wizard");
check(/match=court7/.test(switchTarget(list[1], "http://h/?match=x&t=5")) && !/t=5/.test(switchTarget(list[1], "http://h/?match=x&t=5")), "a ready match opens in the app");
check(firstReady(list).id === "court7" && firstReady([list[0]]) === null, "first ready match");

done({ blankLine: false });
