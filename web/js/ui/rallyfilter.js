// The Viewer's filter bar semantics (pure): the default filters, whether a rally passes, whether
// any filter is set. Used by the filter bar (ui/filters.js), the store's default, the Player's
// condensed playlist and the ribbon.
import { isTentative, isCorrected } from "../confidence.js";

export const DEFAULT_FILTERS = Object.freeze({ winner: "all", server: "all", endReason: "all", minShots: 0, confidence: "all" });

/** Does a rally pass the filter bar? filters: {winner, server, endReason, minShots, confidence}
 *  confidence: "all" | "unsure" (winner uncertain, confidence.js isTentative) | "checked" (corrected by hand) */
export function rallyPasses(rally, f) {
  if (!f) return true;
  if (f.winner && f.winner !== "all") {
    if (f.winner === "none" ? rally.winner_team != null : rally.winner_team !== f.winner) return false;
  }
  if (f.server && f.server !== "all" && rally.server !== f.server) return false;
  if (f.endReason && f.endReason !== "all" && rally.end_reason !== f.endReason) return false;
  if (f.minShots && rallyLength(rally) < f.minShots) return false;
  if (f.confidence === "unsure" && !isTentative(rally)) return false;
  if (f.confidence === "checked" && !isCorrected(rally)) return false;
  return true;
}

/** Rally length in shots as the Rallies view counts it: no faulted or let serves
 *  (model.js hydrates rally_length; n_shots counts every shot). */
export const rallyLength = (rally) => rally.rally_length ?? rally.n_shots ?? 0;

export function filtersActive(f) {
  return Boolean(f) && (f.winner !== "all" || f.server !== "all" || f.endReason !== "all" || f.minShots > 0 ||
    (f.confidence ?? "all") !== "all");
}
