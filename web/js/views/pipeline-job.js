// The Pipeline tab's "Worker" section: the unattended worker's job for the open match (GET /api/jobs/<m>,
// docs/WORKER.md): state, phase, current stage with % and ETA, what it needs from Scott (deep links into
// the Add match wizard), the last error with the log, and retry / run / cancel. Private helper of
// views/pipeline.js.
import { hAttr } from "./kit/dom.js";
import { tile } from "./kit/controls.js";
import { jobStatus, sendRequest } from "../jobs/api.js";
import { headline, workerLine, liveLine, approvalOf, approvalText, wizardUrl, NEED_STEP, PHASE_TEXT, STATE_TEXT } from "../jobs/status.js";

/** The section's content for match `id`; `refresh()` re-renders the whole tab after an action. */
export async function workerCard(id, refresh) {
  let st;
  try { st = await jobStatus(id); }
  catch (e) { return hAttr("p.pv-note", `Worker status unavailable (${e.message}).`); }
  const job = st.job, w = workerLine(st.worker), hl = headline(st), live = liveLine(job);
  const msg = hAttr("p.pv-note", { role: "status" });
  const act = (label, body) => {
    const b = hAttr("button.pv-btn", { type: "button" }, label);
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await sendRequest(id, body); msg.textContent = `${label}: sent to the worker.`; setTimeout(refresh, 1500); }
      catch (e) { msg.textContent = `Not sent: ${e.message}`; b.disabled = false; }
    });
    return b;
  };
  const needs = (job?.needs ?? []).map((n) => hAttr("li", hAttr("a", { href: wizardUrl(id, NEED_STEP[n.id]) }, n.text),
    n.id === "astra_approval" && approvalOf(job) ? ` (${approvalText(approvalOf(job))})` : ""));
  return hAttr("div.pv-card.pv-pipe-worker",
    hAttr(`p.pv-note${w.online ? "" : ".pv-pipe-offline"}`, w.text),
    job ? hAttr("div.pv-tiles",
      tile("Job", STATE_TEXT[job.state] ?? job.state, PHASE_TEXT[job.phase] ?? job.phase),
      live ? tile("Now", live.percent != null ? `${Math.round(live.percent)} %` : live.stage, live.text) : null)
      : hAttr("p.pv-note", `${hl.text}. ${hl.detail}`),
    needs.length ? hAttr("div", hAttr("p.pv-note", "Needs you:"), hAttr("ul.pv-pipe-report", needs)) : null,
    job?.state === "failed" && job.error ? hAttr("pre.pv-pipe-log", job.error.message?.split("\n").slice(-8).join("\n") ?? "") : null,
    st.pending?.length ? hAttr("p.pv-note", `Waiting for the worker: ${st.pending.map((r) => r.kind).join(", ")}`) : null,
    hAttr("p.pv-note",
      st.log ? hAttr("a", { href: st.log, target: "_blank", rel: "noopener" }, "Log") : null, st.log ? " · " : "",
      hAttr("a", { href: wizardUrl(id) }, "Open the Add match wizard")),
    hAttr("div.pv-pipe-actions",
      job?.state === "failed" ? act("Retry", { kind: "retry" }) : null,
      !job || ["done", "cancelled"].includes(job.state) ? act(job ? "Run again" : "Run with the worker", { kind: "run" }) : null,
      job && ["queued", "running", "waiting_credits", "needs_you"].includes(job.state) ? act("Cancel", { kind: "cancel" }) : null),
    msg);
}
