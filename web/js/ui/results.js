// Correcting rally results from the UI: apply in place, refresh everything that shows
// results (state signal "results"), save (corrections.js persist), toast with Undo.
import { resultFields, applyResult, revertResult, snapshotResult, restoreResult, removeFields, persist, REVIEW_FIELDS } from "../corrections.js";
import { rallyTeamLabel } from "../analyses/lineups.js";
import { endReasonLabel } from "../confidence.js";
import { toast } from "./toast.js";
import { rescore } from "../score.js";
import { rallyChanged } from "../analyses/client.js";

function describe(match, r) {
  if (r.winner_team) return `${rallyTeamLabel(match, r, r.winner_team)} won (${endReasonLabel(r.end_reason)})`;
  return r.end_reason === "let" ? "let, point replayed" : `result unknown (${endReasonLabel(r.end_reason)})`;
}

/**
 * Save a change, re-tally the score, recompute the analyses (in the worker when there is one,
 * analyses/client.js), signal "results". Views showing analyses wait for theirs (views/kit/lifecycle.js
 * rerenderOn).
 */
async function apply(match, state, r, change) {
  const saving = persist(match.id, change);
  try { rescore(match, match.pipelineScore); } catch (e) { console.error(e); }   // the score follows the winners
  try { await rallyChanged(match, r); } catch (e) { console.error(e); }
  state.emit("results", r);
  return saving;
}

async function commit(match, state, r, patch, message, undo) {
  const res = await apply(match, state, r, patch);
  const where = res.saved === "server" ? "" : ` (saved in this browser only: ${res.why})`;
  toast(`${message}${where}`, { kind: res.saved === "server" ? "info" : "warn", ms: undo ? 6000 : 3500,
                                action: undo ? { label: "Undo", fn: undo } : null });
}

/** choice: { winner?: "A" | "B" | "let" | "unknown", endReason?: string } */
export function setResult(match, state, r, choice) {
  const before = snapshotResult(r);
  const fields = resultFields(r, choice);
  if (!Object.keys(fields).length) return;
  const patch = applyResult(r, fields);
  const undo = () => {
    const back = restoreResult(r, before);
    commit(match, state, r, back, `Rally ${r.index}: back to ${describe(match, r)}`);
  };
  return commit(match, state, r, patch, `Rally ${r.index}: ${describe(match, r)}`, undo);
}

/** Drop the manual result: the pipeline's values come back. */
export function revertToPipeline(match, state, r) {
  const before = snapshotResult(r);
  const patch = revertResult(match, r);
  const undo = () => {
    const back = restoreResult(r, before);
    commit(match, state, r, back, `Rally ${r.index}: ${describe(match, r)}`);
  };
  return commit(match, state, r, patch, `Rally ${r.index}: pipeline result restored, ${describe(match, r)}`, undo);
}

/**
 * Review queue writes (views/review.js): set and/or remove REVIEW_FIELDS of one rally in place,
 * save, refresh everything. No toast (the queue shows its own status). Returns
 * { before, saved } where `before` is the snapshot that undoRallyFields takes back and
 * `saved` resolves to persist's { saved: "server" | "local", why? }.
 */
export function writeRallyFields(match, state, r, set = {}, remove = []) {
  const before = snapshotResult(r, REVIEW_FIELDS);
  const change = { rallyId: r.id, set: {}, remove: [] };
  if (remove.length) change.remove = removeFields(match, r, remove).remove;
  if (Object.keys(set).length) change.set = applyResult(r, set).set;
  return { before, saved: apply(match, state, r, change) };
}

/** Undo a writeRallyFields: back to the snapshot, in place and on disk. */
export function undoRallyFields(match, state, r, before) {
  return apply(match, state, r, restoreResult(r, before));
}
