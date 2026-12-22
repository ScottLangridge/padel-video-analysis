// What a worker job means for a person: state and phase texts, live progress, the worker's heartbeat,
// the Astra estimate, and the wizard's step cards. Pure (no DOM, no fetch): shared by the Add match
// wizard (web/wizard.html), the Pipeline tab and the header's match switcher.
// Input: the document of GET /api/jobs/<m> (src/api/jobs.js; the job record is docs/WORKER.md "Status").

export const STATE_TEXT = {
  queued: "Queued",
  running: "Running",
  needs_you: "Needs you",
  waiting_credits: "Waiting for Astra credits",
  done: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
};
export const PHASE_TEXT = {
  new: "Preparing the video (probe, proxies, stills)",
  calib: "AI calibration first pass",
  local: "Local analysis (calibration, players, rallies)",
  gate: "Checking what it needs from you",
  astra: "Astra, ball, shots and fusion",
  end: "Finished",
};
/** Wizard step ids, in order; also the #fragment of a deep link into the wizard. */
export const STEPS = ["upload", "prepare", "calibration", "facts", "players", "astra", "process", "done"];
/** Needs-you ids (jobs/contract.py NEEDS) -> the wizard step that answers them. */
export const NEED_STEP = { calibration: "calibration", facts: "facts", players: "players", astra_approval: "astra", astra_login: "process" };

/** The needs-you text of a calibration that failed the worker's quality gate: pipeline/jobs/contract.py
 * CALIBRATION_QUALITY_TEXT (its owner; tests/server/wizard-api.mjs checks the two agree). */
export const CALIBRATION_QUALITY_TEXT = "Check the court calibration: the fit looks poor (fix the points, or Run to go on as it is)";

export const wizardUrl = (m, step = null) => `/wizard.html?match=${encodeURIComponent(m)}${step ? `#${step}` : ""}`;
export const appUrl = (m) => `/?match=${encodeURIComponent(m)}`;

/** 3725 -> "1 h 2 min", 95 -> "2 min", 20 -> "under a minute". */
export function fmtEta(s) {
  if (s == null || !Number.isFinite(s)) return null;
  if (s < 45) return "under a minute";
  const min = Math.round(s / 60);
  return min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`;
}

/** 1.3e6 -> "1.30M", 52000 -> "52k". */
export const fmtTokens = (n) => (n == null ? "?" : n >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : String(n));

export const needIds = (job) => (job?.needs ?? []).map((n) => n.id);

/** The worker's heartbeat as a line: {online, text}. */
export function workerLine(worker) {
  if (worker?.online) return { online: true, text: worker.running ? `Worker running ${worker.running}` : "Worker idle, ready" };
  return { online: false, text: worker?.heartbeat_at ? `Worker offline (last seen ${worker.heartbeat_at})` : "Worker offline: nothing will run until it starts (docs/WORKER.md \"Ops\")" };
}

/** The live progress of a running job: {stage, percent, text} or null. */
export function liveLine(job) {
  const l = job?.state === "running" ? job.live : null;
  if (!l) return null;
  const pct = Number.isFinite(l.percent) ? Math.max(0, Math.min(100, l.percent)) : null;
  const parts = [`Stage ${l.stage ?? "?"}`];
  if (pct != null) parts.push(`${Math.round(pct)} %${l.total ? ` (${l.done}/${l.total} ${l.unit ?? ""})`.replace(/ \)$/, ")") : ""}`);
  const eta = fmtEta(l.eta_s);
  if (eta) parts.push(eta === "under a minute" ? `${eta} left` : `about ${eta} left`);
  return { stage: l.stage ?? null, percent: pct, text: parts.join(" · ") };
}

/** The job as one headline: {state, text, detail}. */
export function headline(st) {
  const job = st?.job;
  if (!job) {
    if (st?.pending?.length) return { state: "queued", text: "Sent to the worker", detail: "Waiting for the worker to take the request." };
    return { state: "none", text: "No worker job", detail: "This match has no job yet." };
  }
  const phase = PHASE_TEXT[job.phase] ?? job.phase;
  if (job.state === "needs_you") return { state: job.state, text: STATE_TEXT.needs_you, detail: (job.needs ?? []).map((n) => n.text).join(" · ") };
  if (job.state === "failed") return { state: job.state, text: `Failed${job.error?.stage ? ` in ${job.error.stage}` : ""}`, detail: job.error?.message?.split("\n").filter(Boolean).at(-1) ?? "" };
  if (job.state === "waiting_credits") return { state: job.state, text: STATE_TEXT.waiting_credits, detail: job.wait_until ? `Resumes around ${job.wait_until.replace("T", " ").slice(0, 16)}` : "" };
  if (job.state === "running") return { state: job.state, text: phase, detail: liveLine(job)?.text ?? "" };
  return { state: job.state, text: STATE_TEXT[job.state] ?? job.state, detail: job.state === "done" ? "" : phase };
}

/** The Astra estimate of a needs-you `astra_approval`: {calls, input_tokens, output_tokens, usd, rows} or null. */
export function approvalOf(job) {
  const e = (job?.needs ?? []).find((n) => n.id === "astra_approval")?.estimate;
  if (!e) return null;
  return { calls: e.calls, input_tokens: e.input_tokens, output_tokens: e.output_tokens, usd: e.usd_api_equivalent ?? null, rows: e.rows ?? [] };
}

/** One line for the approve button: "12 calls · 1.30M input tokens · ~$11". */
export const approvalText = (a) => `${a.calls} call${a.calls === 1 ? "" : "s"} · ${fmtTokens(a.input_tokens)} input tokens · ${fmtTokens(a.output_tokens)} output${a.usd != null ? ` · ~$${Math.round(a.usd)} at API prices` : ""}`;

/** The calibration need of a job that failed the quality gate (docs/WORKER.md "Calibration"), or null. */
export const qualityNeed = (job) => (job?.needs ?? []).find((x) => x.id === "calibration" && x.quality) ?? null;

/** The needs-you text of the calibration card: the quality gate's reason, the AI proposal's score, or why there is none. */
export function calibrationText(job, cp) {
  const q = qualityNeed(job);
  if (q) return `${CALIBRATION_QUALITY_TEXT}. ${q.error ?? ""}`.trim();
  const n = (job?.needs ?? []).find((x) => x.id === "calibration");
  const p = n?.proposal;
  if (p || cp?.status === "proposed") {
    const score = p ? (p.ok ? ` Its checks passed${p.rms_px != null ? ` (fit ${p.rms_px} px)` : ""}.` : ` Check it closely: ${p.why ?? "its checks failed"}.`) : "";
    return `The AI placed ${p?.points ?? cp?.points ?? "the"} court points.${score} Check them and confirm.`;
  }
  return `Place the court points on the still.${n?.error ? ` (The AI pass failed: ${n.error})` : ""}`;
}

/**
 * The two teams as the facts and players steps name them, from the line-up at the match start (`lineup` of
 * GET /api/jobs/<m> or of the player check: {teams: {A, B}, near}; team A is the pair with P1, as fuse
 * counts winner_team): {A, B, hint}. Before player tracking there is no line-up yet.
 */
export function teamsText(lineup, names = {}) {
  if (!lineup?.teams) return { A: "P1's pair", B: "the other pair", hint: "Team A is the pair with P1; who partners whom is known after player tracking." };
  const who = (ids) => ids.map((id) => names[id] ?? id).join(" + ");
  const { A, B } = lineup.teams;
  return { A: who(A), B: who(B),
    hint: `Team A = ${who(A)}, team B = ${who(B)} (partners at the match start, from the player tracking)${lineup.near ? `; team ${lineup.near} starts at the near end` : ""}.` };
}

const PHASE_ORDER = ["new", "calib", "local", "gate", "astra", "end"];
const past = (job, phase) => job && PHASE_ORDER.indexOf(job.phase) > PHASE_ORDER.indexOf(phase);
const pendingConfirm = (st, item) => (st?.pending ?? []).some((r) => r.kind === "confirm" && r.items?.includes(item));
const pendingKind = (st, kind) => (st?.pending ?? []).some((r) => r.kind === kind);

/**
 * The wizard's cards for a match: [{id, title, state, text}] in STEPS order.
 * state: "done" | "needs" (Scott's turn) | "ready" (can be done now, not yet required) | "running" |
 * "waiting" (nothing to do yet) | "sent" (answered; the worker has not taken it yet) | "failed" | "skipped".
 */
export function steps(st) {
  const job = st?.job ?? null, needs = new Set(needIds(job)), f = st?.files ?? {}, conf = job?.confirmed ?? {};
  const running = job?.state === "running";
  const cards = [];
  const add = (id, title, state, text) => cards.push({ id, title, state, text });

  add("upload", "Upload the video", "done", "Uploaded.");

  const prepDone = Boolean(st?.config?.proxy) || past(job, "new");
  add("prepare", "Prepare the video", prepDone ? "done" : job?.phase === "new" && job.state === "failed" ? "failed" : running && job.phase === "new" ? "running" : "waiting",
    prepDone ? "Proxies and stills made." : "The worker probes the file and makes the proxies (a few minutes per hour of video).");

  // Calibration (docs/WORKER.md "Calibration"): when no earlier match has the same camera the worker runs the
  // AI first pass (phase `calib`) and asks (needs `calibration`, with the proposal's score or the AI's error);
  // a person confirms on /calibrate.html (points status "confirmed"), which the worker notices by itself.
  const cp = f.calibration_points, q = qualityNeed(job);
  // A poor fit: answered by points saved after the need (`at`, the worker's local time) or a `run` ("go on as it is").
  const refined = q && cp?.saved && Date.parse(cp.saved) > Date.parse(q.at ?? "");
  if (q && (refined || pendingKind(st, "run"))) add("calibration", "Calibrate the court", "sent", "Answered; the worker continues next.");
  else if (q) add("calibration", "Calibrate the court", "needs", calibrationText(job, cp));
  else if (needs.has("calibration") && cp && cp.status !== "proposed") add("calibration", "Calibrate the court", "sent", "Confirmed; the worker continues next.");
  else if (needs.has("calibration")) add("calibration", "Calibrate the court", "needs", calibrationText(job, cp));
  else if (running && job.phase === "calib") add("calibration", "Calibrate the court", "running", "The AI places the court points (about a minute).");
  else if (cp?.status === "confirmed") add("calibration", "Calibrate the court", "done", "Confirmed by you.");
  else if (f.calibration) add("calibration", "Calibrate the court", "done", cp ? "Calibrated from the points." : "Calibrated automatically (same camera as an earlier match). You can still check it.");
  else add("calibration", "Calibrate the court", "waiting", prepDone ? "The worker calibrates next (or asks you)." : "After the video is prepared.");

  const factsState = pendingConfirm(st, "facts") ? "sent" : needs.has("facts") ? "needs" : conf.facts ? "done" : prepDone ? "ready" : "waiting";
  add("facts", "Match facts", factsState, {
    needs: "Warm-up, match start and end, format and result.", done: "Confirmed.", sent: "Saved; the worker records it next.",
    ready: "Enter them now (changing them later reruns a few local stages).", waiting: "After the video is prepared.",
  }[factsState]);

  const playersState = pendingConfirm(st, "players") ? "sent" : needs.has("players") ? "needs" : conf.players ? "done" : f.players ? "ready" : "waiting";
  add("players", "Players", playersState, {
    needs: "Check who is who and enter the names.", done: "Confirmed.", sent: "Saved; the worker records it next.",
    ready: "Check who is who and enter the names.", waiting: "After player tracking (part of the local analysis).",
  }[playersState]);

  const appr = approvalOf(job);
  const astraState = job?.astra === false ? "skipped" : needs.has("astra_approval") ? (pendingKind(st, "approve") ? "sent" : "needs")
    : past(job, "gate") || job?.phase === "astra" ? "done" : "waiting";
  add("astra", "Approve the Astra spend", astraState, {
    skipped: "This match runs without Astra.", needs: appr ? approvalText(appr) : "Approve the estimate.", sent: "Approved; the worker continues next.",
    done: "Approved.", waiting: "Asked once the players and facts are confirmed.",
  }[astraState]);

  const procState = job?.state === "done" ? "done" : job?.state === "failed" ? "failed" : needs.has("astra_login") ? "needs"
    : running && !["new", "calib"].includes(job.phase) ? "running" : "waiting";
  add("process", "Analysis", procState, procState === "running" ? liveLine(job)?.text ?? PHASE_TEXT[job.phase] : procState === "failed"
    ? headline(st).detail : procState === "needs" ? (job.needs.find((n) => n.id === "astra_login")?.text ?? "") : job?.state === "waiting_credits"
      ? headline(st).detail : procState === "done" ? "Every stage ran." : PHASE_TEXT[job?.phase] ?? "Waits for the steps above.");

  add("done", "Open the match", f.match && job?.state === "done" ? "done" : f.match ? "ready" : "waiting",
    f.match ? "The match data exists." : "When the analysis is done.");
  return cards;
}

/** The first card that is Scott's turn, else the first one not done; its id. */
export function currentStep(cards) {
  return (cards.find((c) => c.state === "needs") ?? cards.find((c) => !["done", "skipped"].includes(c.state)) ?? cards.at(-1)).id;
}
