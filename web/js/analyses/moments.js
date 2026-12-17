// Shared helpers for the coaching analyses (formations, net-gaining, chains, pressure,
// error map): where the players stood at one instant, the pair formation at that
// instant, and the shots that matter in a rally. Pure functions, no DOM.
import { sampleTrack } from "../model.js";
import { zoneOf } from "../config.js";
import { isNum, rallyById } from "./util.js";
import { rallyLineup, pairId } from "./lineups.js";

export const FORMATIONS = [
  { id: "bothNet", label: "both at the net" },
  { id: "split", label: "split (one up, one back)" },
  { id: "bothBack", label: "both back" },
  { id: "other", label: "in transition (someone in no-man's land)" },
];
export const FORMATION_IDS = FORMATIONS.map((f) => f.id);

/** Formation of a pair from the two depth zones. */
export function formationOf(za, zb) {
  if (!za || !zb) return null;
  if (za === "net" && zb === "net") return "bothNet";
  if (za === "back" && zb === "back") return "bothBack";
  if ((za === "net" && zb === "back") || (za === "back" && zb === "net")) return "split";
  return "other";
}

/** Court position {x, y} of a player at time t from the tracks (interpolated), or null. */
export function positionAt(match, pid, t, group = "players") {
  if (!isNum(t) || !match?.tracks?.[group]) return null;
  let smp = null;
  try { smp = sampleTrack(match, group, pid, t); } catch { return null; }
  return smp && isNum(smp.x) && isNum(smp.y) ? { x: smp.x, y: smp.y } : null;
}

/** The pair (sorted ids) playing as `team` in rally r (rally.teams first, else players[].team). */
export const rallyPair = (match, r, team) => rallyLineup(match, r)[team] ?? [];
export const rallyPairId = (match, r, team) => pairId(rallyPair(match, r, team));

/** Formation of `team` in rally r at time t, or null (untracked partner, unknown pair). */
export function formationAt(match, r, team, t, zones) {
  const pair = rallyPair(match, r, team);
  if (pair.length !== 2) return null;
  const [a, b] = pair.map((p) => positionAt(match, p, t));
  if (!a || !b) return null;
  return formationOf(zoneOf(a.y, zones), zoneOf(b.y, zones));
}

/** The rally's last shot with a time (the shot that ended the point), or null. */
export function lastShot(r) {
  const list = (r?.shots ?? []).filter((x) => isNum(x?.t));
  return list.length ? list[list.length - 1] : null;
}

/** The shot that ended the rally, attributed to `last_hitter` (as in outcomes.js). */
export function endingShot(r) {
  const list = r?.shots ?? [];
  for (let i = list.length - 1; i >= 0; i--) if (!r.last_hitter || list[i].player === r.last_hitter) return list[i];
  return list[list.length - 1] ?? null;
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

/** Is a rally decided (a winner A/B)? */
export const decided = (r) => r?.winner_team === "A" || r?.winner_team === "B";
