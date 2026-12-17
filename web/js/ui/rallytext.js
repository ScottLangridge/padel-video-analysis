// Text about one rally's result, the same everywhere: the rally card, the ribbon tooltip, the
// scoreboard, the result toasts, the review queue and the tables. Pure functions, no DOM.
//
//   resultColour(r)               team colour, let or unknown
//   resultText(match, r, suffix)  "Team A won" / "Not a point" / "No point (let)" / "Result unknown"
//   endReasonLabel(er)            "Net", "?" when missing
//   hitterName(match, id)         the last hitter's name, null when the id is no known player
//   endedText(match, r)           "Error, Ann" (no hitter for a let or an unknown hitter)
//   sureText(r)                   "35% sure, methods disagree"
//   resultSummary(match, r)       "Team A won (unforced error, Ann)" (toasts, review status line)
//   scoreLine(sb)                 "6–4 · 2–1 · 30–15"
import { TEAM_COLOURS, END_REASON_LABELS } from "../config.js";
import { winnerConfidence, candidatesDisagree, confText } from "../confidence.js";
import { rallyTeamLabel } from "../analyses/lineups.js";

/** Colour for a rally's result: the winning team, a let, or unknown (winner_team null
 *  means "let OR unknown"; only end_reason "let" makes it a let). */
export function resultColour(r) {
  if (r.winner_team) return TEAM_COLOURS[r.winner_team];
  return r.end_reason === "let" ? "var(--let)" : "var(--unknown)";
}

/** "Team A won" style text for a rally's result (the pair's names when partners rotate). */
export function resultText(match, r, suffix = "") {
  if (r.winner_team) return `${rallyTeamLabel(match, r, r.winner_team)}${suffix}`;
  if (r.not_a_point === true) return "Not a point";
  return r.end_reason === "let" ? "No point (let)" : "Result unknown";
}

/** Label of an end reason id; "?" when there is none. */
export const endReasonLabel = (er) => END_REASON_LABELS[er] ?? er ?? "?";

/** Name of a player for "who hit last": null when the id names no player of the match. */
export function hitterName(match, id) {
  if (!id) return null;
  return match?.index?.players?.get?.(id)?.name ?? (match?.players ?? []).find((p) => p.id === id)?.name ?? null;
}

/** How the rally ended: "Error, Ann"; the reason alone for a let or when the hitter is unknown. */
export function endedText(match, r) {
  const reason = endReasonLabel(r.end_reason);
  const who = r.end_reason === "let" ? null : hitterName(match, r.last_hitter);
  return who ? `${reason}, ${who}` : reason;
}

/** How sure the detected winner is: "35% sure", plus ", methods disagree" when they do. */
export const sureText = (r) => `${confText(winnerConfidence(r))} sure${candidatesDisagree(r) ? ", methods disagree" : ""}`;

/** One-line summary of a result for status lines and toasts: "Team A won (unforced error, Ann)". */
export function resultSummary(match, r) {
  if (r.not_a_point === true) return "not a point";
  if (!r.winner_team) {
    if (r.end_reason === "let") return "let, point replayed";
    return r.end_reason && r.end_reason !== "unknown" ? `result unknown (${endReasonLabel(r.end_reason).toLowerCase()})` : "result unknown";
  }
  const how = r.end_reason === "winner" ? "winner" : r.error_type ? `${r.error_type} error` : endReasonLabel(r.end_reason).toLowerCase();
  const who = hitterName(match, r.last_hitter);
  return `${rallyTeamLabel(match, r, r.winner_team)} won (${how}${who ? `, ${who}` : ""})`;
}

/** "3–6 7–5 · 1–2 · 30–15" style text of a score_before. */
export function scoreLine(sb) {
  if (!sb) return "";
  const sets = (sb.sets ?? []).map((s) => s.join("–")).join(" ");
  const games = sb.games ? sb.games.join("–") : "";
  const pts = sb.points ? sb.points.join("–") : "";
  return [sets, games, pts].filter(Boolean).join(" · ");
}
