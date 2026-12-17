// Correcting rally results from the UI: apply in place, refresh everything that shows
// results (state signal "results"), save (corrections.js persist), toast with Undo.
import { resultFields, applyResult, revertResult, snapshotResult, restoreResult, persist } from "../corrections.js";
import { rallyTeamLabel } from "../analyses/lineups.js";
import { endReasonLabel } from "../confidence.js";
import { toast } from "./toast.js";

function describe(match, r) {
  if (r.winner_team) return `${rallyTeamLabel(match, r, r.winner_team)} won (${endReasonLabel(r.end_reason)})`;
  return r.end_reason === "let" ? "let, point replayed" : `result unknown (${endReasonLabel(r.end_reason)})`;
}

async function commit(match, state, r, patch, message, undo) {
  // Loaded lazily: the analyses are not needed to start the Viewer.
  (await import("../analyses/index.js")).invalidate(match);
  state.emit("results", r);
  const res = await persist(match.id, patch);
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
