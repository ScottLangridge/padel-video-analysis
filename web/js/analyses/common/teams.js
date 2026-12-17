// Team resolution shared by the analyses. Pure, no DOM.
//
// Two ways to know who played together, and when each is right:
//   * per rally: `rallyLineup(match, r)` (rally.teams, else the starting line-up). Always right.
//   * per match: `startingTeams(match)` = players[].team. Right only while the line-up is fixed:
//     on a whole match whose partners rotate it returns null, so an analysis reports no team
//     values instead of lumping different pairs under one letter. Run the analysis on a line-up
//     slice (lineups.js sliceMatch / teamColumns) for per-pair team values.
import { teamPlayers, TEAMS, otherTeam } from "../util.js";
import { rallyLineup, pairId, rotates } from "../lineups.js";

export { rallyLineup, pairId };

/** { A: [..], B: [..] } by players[].team, or null on a whole match with rotating partners. */
export function startingTeams(match) {
  if (!match?.lineup && rotates(match)) return null;
  return teamPlayers(match);
}

/** Team values per letter with `fn(t, players)`, or {} when startingTeams is null (see above). */
export function perTeam(match, fn) {
  const tp = startingTeams(match);
  return tp ? Object.fromEntries(TEAMS.map((t) => [t, fn(t, tp[t])])) : {};
}

/** The team letter serving a rally (rally.serving_team, derived from the deciding serve), or null. */
export const servingTeam = (r) => (TEAMS.includes(r?.serving_team) ? r.serving_team : null);
/** The team letter receiving a rally, or null. */
export const receivingTeam = (r) => otherTeam(servingTeam(r));

/** The pair (sorted ids) playing as `team` in rally r. */
export const rallyPair = (match, r, team) => rallyLineup(match, r)[team] ?? [];
export const rallyPairId = (match, r, team) => pairId(rallyPair(match, r, team));
