// Shot navigation within a rally and shot-type confidence, shared by the analyses and insights.
// Pure, no DOM.
import { isNum } from "./num.js";
import { rallyById } from "../util.js";

/** The shot played just before this one in the same rally (or null). */
export function prevShot(match, shot) {
  const r = rallyById(match, shot?.rally_id);
  const list = (r?.shots ?? []).filter((x) => isNum(x?.index) && x.index < shot.index);
  return list.length ? list[list.length - 1] : null;
}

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
