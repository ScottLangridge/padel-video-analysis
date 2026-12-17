// Shot-level helpers for the coaching analyses (chains, net-gaining, insights summary): the
// next shot of a rally and how sure a shot's type is. Pure functions, no DOM.
// Formations and positions are in common/formation.js, teams in common/teams.js, the point
// helpers (decided, lastShot, endingShot) in util.js.
import { isNum, rallyById } from "./util.js";

/** The next shot in the same rally (by index), or null. */
export function nextShot(match, shot) {
  const r = rallyById(match, shot?.rally_id);
  return (r?.shots ?? []).find((x) => isNum(x?.index) && x.index > shot.index) ?? null;
}

/** Confidence of a shot's type (prov.type, else the shot's own), or null. */
export function typeConfidence(shot) {
  const c = shot?.prov?.type?.confidence;
  if (shot?.prov?.type?.source === "manual") return 1;
  return isNum(c) ? c : isNum(shot?.confidence) ? shot.confidence : null;
}
