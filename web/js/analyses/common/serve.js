// Serve and return helpers shared by the serves and returns analyses. Pure, no DOM.
import { courtHalf } from "../../config.js";
import { rallies, rallyClip, pctStat, isNum, sideIn, toNear, decided } from "../util.js";
import { receivingTeam } from "./teams.js";

/**
 * The box a serve had to land in ("deuce" | "ad"), diagonal from the server's half: served
 * from the right half (near-end view x >= 0) -> the receiver's right box = deuce. Falls back
 * to the box it landed in when there is no contact point; null when neither is known.
 */
export function servingBox(match, r, x) {
  const side = sideIn(match, r, x?.player) ?? courtHalf(x?.contact_court?.[1]) ?? null;
  const ok = (pt) => Array.isArray(pt) && isNum(pt[0]) && isNum(pt[1]);
  const nContact = side && ok(x?.contact_court) ? toNear(x.contact_court, side) : null;
  if (nContact) return nContact[0] >= 0 ? "deuce" : "ad";
  const nBounce = side && ok(x?.bounce?.court) ? toNear(x.bounce.court, side) : null;
  return nBounce ? (nBounce[0] < 0 ? "deuce" : "ad") : null;
}

/** Points won by team t on the other team's serve: { v, num, den, clips }. */
export function receivedPoints(match, t) {
  const rec = rallies(match).filter((r) => decided(r) && receivingTeam(r) === t);
  const won = rec.filter((r) => r.winner_team === t);
  return pctStat(won.length, rec.length, won.map((r) => rallyClip(r)).filter(Boolean));
}
