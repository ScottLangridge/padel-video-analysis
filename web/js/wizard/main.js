// Add match wizard (web/wizard.html): its own page, because the app shell needs a finished match.json and
// a match being added has none yet.
//   /wizard.html                 step 1: pick and upload the video (resumable), then wait for the worker
//   /wizard.html?upload=<id>     an upload sent to the worker: wait until the worker names its match
//   /wizard.html?match=<id>      the match's steps from its worker job (polled), "needs you" cards open
//   #<step>                      open that step (jobs/status.js STEPS; the Pipeline tab links here)
// docs/WEB.md "Add match wizard".
import { h } from "../ui/dom.js";
import { jobStatus, sendRequest, playerNames, listMatches } from "../jobs/api.js";
import { steps, currentStep, headline, workerLine, liveLine, approvalOf, approvalText, fmtTokens, appUrl, wizardUrl, qualityNeed, STATE_TEXT } from "../jobs/status.js";
import { uploadFile, waitForMatch, resubmit, fmtBytes } from "./upload.js";
import { renderFacts } from "./facts.js";
import { renderPlayers } from "./players.js";
import { poller } from "./poll.js";

const POLL_MS = 3000;
const APPROVAL_SCOPE = "Each run asks again: this approval covers this run only, up to the estimate shown. It ends when the run finishes or is cancelled. A retry after a failure or a credits wait uses what is left of it.";
const params = new URLSearchParams(location.search);
const root = document.getElementById("wz-app");
const sub = document.getElementById("wz-sub");

const STATE_LABEL = { done: "Done", needs: "Needs you", ready: "You can do this now", running: "Running", waiting: "Later", sent: "Sent", failed: "Failed", skipped: "Skipped" };

// ------------------------------------------------------------------ step 1: upload
function uploadScreen() {
  sub.textContent = "Add a match";
  const file = h("input", { type: "file", accept: "video/*,.mp4,.mov,.mkv,.m4v,.avi,.ts,.mts", "aria-label": "Match video" });
  const title = h("input.wz-name", { placeholder: "Title (optional, e.g. Thursday doubles)", maxlength: 200 });
  const astra = h("input", { type: "checkbox", checked: true });
  const bar = h("progress.wz-progress", { max: 1, value: 0, hidden: true });
  const info = h("p.wz-msg", { role: "status" });
  const start = h("button.wz-btn.wz-primary", { type: "button" }, "Upload");
  const pause = h("button.wz-btn.wz-ghost", { type: "button", hidden: true }, "Pause");
  let ctl = null, wake = null;
  const run = async () => {
    const f = file.files?.[0];
    if (!f) { info.textContent = "Pick the video file first."; return; }
    ctl = new AbortController();
    start.disabled = true; pause.hidden = false; bar.hidden = false; info.className = "wz-msg";
    wake = await navigator.wakeLock?.request("screen").catch(() => null);   // keep a phone awake while it uploads
    try {
      const up = await uploadFile(f, { title: title.value.trim(), astra: astra.checked, signal: ctl.signal,
        onProgress: ({ received, size, rate, retrying }) => {
          bar.value = received / size;
          info.textContent = retrying ? `Connection lost at ${fmtBytes(received)}: trying again in ${retrying} s…`
            : `${Math.floor((100 * received) / size)} % · ${fmtBytes(received)} of ${fmtBytes(size)}${rate ? ` · ${fmtBytes(rate)}/s · about ${Math.ceil((size - received) / rate / 60)} min left` : ""}`;
        } });
      location.href = up.match ? wizardUrl(up.match) : `/wizard.html?upload=${encodeURIComponent(up.id)}`;
    } catch (e) {
      info.className = "wz-msg wz-error";
      info.textContent = e.name === "AbortError" ? "Paused. Press Upload to go on (it resumes where it stopped)." : `Upload failed: ${e.message}`;
    } finally { start.disabled = false; pause.hidden = true; wake?.release?.(); }
  };
  start.addEventListener("click", run);
  pause.addEventListener("click", () => ctl?.abort());
  const others = h("div.wz-others");
  root.replaceChildren(h("section.wz-card.wz-open",
    h("h2", "1. Upload the video"),
    h("p.wz-hint", "The court system's file (2-3 GB is fine over Wi-Fi). If the upload stops, pick the same file again: it goes on where it stopped, from any device."),
    h("label.wz-field", h("span.wz-label", "Video file"), file),
    h("label.wz-field", h("span.wz-label", "Title"), title),
    h("label.wz-check", astra, "Use Astra (the video model; you approve the spend later)"),
    h("div.wz-actions", start, pause), bar, info), others);
  // Matches already on their way: a way back into their wizard.
  listMatches().then((list) => {
    const busy = list.filter((m) => !m.ready);
    if (busy.length) others.replaceChildren(h("section.wz-card", h("h2", "Matches being added"),
      h("ul.wz-list", busy.map((m) => h("li", h("a", { href: wizardUrl(m.id) }, m.title ?? m.id), " ", h("span.wz-hint", STATE_TEXT[m.job?.state] ?? "not started"))))));
  }, () => {});
}

// ------------------------------------------------------------------ the worker takes the upload
function waitScreen(id) {
  sub.textContent = "Add a match";
  const msg = h("p.wz-msg", { role: "status" }, "Uploaded. Waiting for the worker to take it…");
  root.replaceChildren(h("section.wz-card.wz-open", h("h2", "Sent to the worker"), msg));
  waitForMatch(id, { onTick: (u) => { if (u.pending) msg.textContent = `Uploaded ${u.name}. Waiting for the worker to take it…`; } })
    .then((r) => {
      if (r.match) location.replace(wizardUrl(r.match));
      else {
        // A refusal can be passing ("<match> is running"): the same file can be sent again.
        msg.className = "wz-msg wz-error"; msg.textContent = `The worker refused this upload: ${r.error}`;
        const again = h("button.wz-btn.wz-primary", { type: "button" }, "Send it to the worker again");
        again.addEventListener("click", () => { again.disabled = true; resubmit(id).then(() => waitScreen(id), (e) => { msg.textContent = `Not sent: ${e.message}`; again.disabled = false; }); });
        msg.after(h("div.wz-actions", again));
      }
    });
}

// ------------------------------------------------------------------ a match's steps
function matchScreen(m) {
  let st = null, names = {}, open = location.hash.slice(1) || null;
  const head = h("div.wz-status");
  const list = h("div.wz-steps");
  const bodies = new Map();     // step id -> body element (kept across polls: a form keeps what was typed)
  root.replaceChildren(head, list);

  const astraBody = (el) => {
    const a = approvalOf(st.job);
    if (!a) { el.replaceChildren(h("p.wz-hint", `Asked once the players and the facts are confirmed. ${APPROVAL_SCOPE}`)); return; }
    const msg = h("p.wz-msg", { role: "status" });
    const yes = h("button.wz-btn.wz-primary", { type: "button" }, `Approve: ${approvalText(a)}`);
    yes.addEventListener("click", async () => {
      yes.disabled = true;
      try { await sendRequest(m, { kind: "approve", calls: a.calls, input_tokens: a.input_tokens }); msg.textContent = "Approved."; refresh(); }
      catch (e) { msg.textContent = `Not sent: ${e.message}`; msg.className = "wz-msg wz-error"; yes.disabled = false; }
    });
    el.replaceChildren(
      h("table.wz-table", h("tr", h("th", "Stage"), h("th", "Calls"), h("th", "Input"), h("th", "Output")),
        a.rows.map((r) => h("tr", h("td", r.stage), h("td", r.calls), h("td", fmtTokens(r.input_tokens)), h("td", fmtTokens(r.output_tokens))))),
      h("p.wz-hint", `Credits come from the Codex plan; the dollars are the API list price, for scale. Cached answers are never paid twice. ${APPROVAL_SCOPE}`),
      h("div.wz-actions", yes), msg);
  };

  const processBody = (el) => {
    const job = st.job, live = liveLine(job);
    const msg = h("p.wz-msg", { role: "status" });
    const act = (label, body, cls = "wz-ghost") => {
      const b = h(`button.wz-btn.${cls}`, { type: "button" }, label);
      b.addEventListener("click", async () => {
        b.disabled = true;
        try { await sendRequest(m, body); msg.textContent = `${label}: sent.`; refresh(); }
        catch (e) { msg.textContent = `Not sent: ${e.message}`; msg.className = "wz-msg wz-error"; b.disabled = false; }
      });
      return b;
    };
    el.replaceChildren(...[   // replaceChildren would print a null child as "null"
      live?.percent != null ? h("progress.wz-progress", { max: 100, value: live.percent }) : null,
      h("p", headline(st).detail || headline(st).text),
      job?.error?.message ? h("pre.wz-log", job.error.message.split("\n").slice(-12).join("\n")) : null,
      st.log ? h("p", h("a", { href: st.log, target: "_blank", rel: "noopener" }, "Open the log")) : null,
      h("div.wz-actions",
        job?.state === "failed" ? act("Retry", { kind: "retry" }, "wz-primary") : null,
        ["cancelled", "done"].includes(job?.state) || !job ? act("Run again", { kind: "run" }) : null,
        ["queued", "running", "waiting_credits", "needs_you"].includes(job?.state) ? act("Cancel", { kind: "cancel" }) : null),
      msg].filter(Boolean));
  };

  const fill = (id, el) => {
    if (id === "facts") return renderFacts(el, st, { names, onSaved: refresh });
    if (id === "players") return renderPlayers(el, st, { names, onSaved: () => { playerNames(m).then((n) => { names = n; }); refresh(); } });
    if (id === "astra") return astraBody(el);
    if (id === "process" || id === "prepare") return processBody(el);
    if (id === "calibration" && qualityNeed(st.job)) {
      // The fit failed the worker's quality gate: refine the points, or go on as it is (`run`).
      const msg = h("p.wz-msg", { role: "status" });
      const go = h("button.wz-btn.wz-ghost", { type: "button" }, "Go on as it is");
      go.addEventListener("click", async () => {
        go.disabled = true;
        try { await sendRequest(m, { kind: "run" }); msg.textContent = "Sent: the worker goes on with this calibration."; refresh(); }
        catch (e) { msg.textContent = `Not sent: ${e.message}`; msg.className = "wz-msg wz-error"; go.disabled = false; }
      });
      return el.replaceChildren(h("p.wz-hint", "Moving or adding points on the calibration page and confirming them makes the worker fit the court again."),
        h("div.wz-actions", h("a.wz-btn.wz-primary", { href: `/calibrate.html?match=${encodeURIComponent(m)}` }, "Open the calibration page"), go), msg);
    }
    if (id === "calibration") {
      return el.replaceChildren(h("p.wz-hint", "On the calibration page the AI's proposal is pre-placed on a still of the empty court (dashed rings, marked AI): drag a point that is off, add or remove points, then press Confirm points. The worker continues by itself."),
        h("div.wz-actions", h("a.wz-btn.wz-primary", { href: `/calibrate.html?match=${encodeURIComponent(m)}` }, "Open the calibration page")));
    }
    if (id === "done") return el.replaceChildren(st.files?.match ? h("a.wz-btn.wz-primary", { href: appUrl(m) }, "Open the match") : h("p.wz-hint", "When the analysis is done."));
    el.replaceChildren();
  };
  // Bodies whose content follows the job (re-rendered on every poll); forms are kept.
  const LIVE = new Set(["process", "prepare", "astra", "done"]);

  const draw = () => {
    const cards = steps(st);
    if (!open || !cards.some((c) => c.id === open)) open = currentStep(cards);
    const hl = headline(st), w = workerLine(st.worker);
    sub.textContent = st.config?.title ?? m;
    document.title = `Add match: ${st.config?.title ?? m} | Padel Video Coach`;
    const err = (st.outcomes ?? []).filter((o) => !o.ok).at(-1);
    head.replaceChildren(...[
      h(`p.wz-worker${w.online ? "" : ".wz-offline"}`, w.text),
      h(`div.wz-headline.wz-state-${hl.state}`, h("strong", hl.text), hl.detail ? h("span", ` · ${hl.detail}`) : null),
      err ? h("p.wz-error", `The worker refused a request (${err.kind}): ${err.error}`) : null,
      st.pending?.length ? h("p.wz-hint", `${st.pending.length} request${st.pending.length > 1 ? "s" : ""} waiting for the worker: ${st.pending.map((r) => r.kind).join(", ")}`) : null].filter(Boolean));
    list.replaceChildren(...cards.map((c, i) => {
      const isOpen = c.id === open;
      const toggle = h("button.wz-card-head", { type: "button", "aria-expanded": String(isOpen) },
        h("span.wz-n", String(i + 1)), h("span.wz-title", c.title), h(`span.wz-pill.wz-${c.state}`, STATE_LABEL[c.state] ?? c.state));
      toggle.addEventListener("click", () => { open = isOpen ? null : c.id; history.replaceState(null, "", open ? `#${open}` : location.pathname + location.search); draw(); });
      const card = h(`section.wz-card.wz-step-${c.state}${isOpen ? ".wz-open" : ""}`, { id: `step-${c.id}` }, toggle, h("p.wz-text", c.text));
      if (isOpen) {
        // A form keeps what was typed across polls; it is built again when its step's state changes.
        let body = bodies.get(c.id);
        if (!body || LIVE.has(c.id) || body.dataset.state !== c.state) {
          body = body ?? h("div.wz-body"); body.dataset.state = c.state; bodies.set(c.id, body); fill(c.id, body);
        }
        card.append(body);
      }
      return card;
    }));
  };

  // One polling loop, however often refresh() is called (a button, onSaved, the tab coming back).
  const { refresh } = poller(async () => {
    try {
      [st, names] = await Promise.all([jobStatus(m), Object.keys(names).length ? names : playerNames(m)]);
      draw();
    } catch (e) {
      head.replaceChildren(h("p.wz-error", e.status === 404 ? `No match "${m}" (no job and no match_config.json).` : `Status unavailable: ${e.message}`));
    }
  }, () => (document.hidden ? POLL_MS * 5 : POLL_MS));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  window.addEventListener("hashchange", () => { open = location.hash.slice(1) || open; if (st) draw(); });
  refresh();
}

const m = params.get("match"), up = params.get("upload");
if (m && /^[a-z0-9][a-z0-9_-]*$/.test(m)) matchScreen(m);
else if (up) waitScreen(up);
else uploadScreen();
