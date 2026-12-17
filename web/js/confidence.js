// How sure the data is about a rally's result and score. Pure functions, no DOM.
// Sources (SCHEMA.md §11): rally.prov.<field>.confidence, else the record's confidence;
// a manual override (prov.<field>.source === "manual") is certain, and so is every field of a
// rally a person verified (rally.verified, SCHEMA.md §5) except the derived score.
import { CONFIDENCE, END_REASON_LABELS } from "./config.js";

// Private copy of analyses/common/num.js isNum: the core modules never import the analyses.
const isNum = (x) => typeof x === "number" && Number.isFinite(x);

/** Confidence (0..1 or null) of one rally field, e.g. "winner_team" or "score_before". */
export function fieldConfidence(r, field) {
  const p = r?.prov?.[field];
  if (p?.source === "manual") return 1;
  if (isVerified(r) && field !== "score_before") return 1;
  if (isNum(p?.confidence)) return p.confidence;
  return isNum(r?.confidence) ? r.confidence : null;
}

/** Did a person watch this rally and confirm its result (review queue)? */
export const isVerified = (r) => r?.verified === true;
export const isManual = (r, field = "winner_team") => r?.prov?.[field]?.source === "manual";
/** Was the result (winner or end reason) corrected by hand? */
export const isCorrected = (r) => isManual(r, "winner_team") || isManual(r, "end_reason");

export const winnerConfidence = (r) => fieldConfidence(r, "winner_team");

/** A rally whose winner is uncertain: low confidence, or no winner although it was not a let. */
export function isTentative(r, threshold = CONFIDENCE.tentative) {
  if (!r || isManual(r, "winner_team") || isVerified(r)) return false;
  if (!r.winner_team) return r.end_reason !== "let";
  const c = winnerConfidence(r);
  return c != null && c < threshold;
}

const CANDIDATE_LABELS = {
  rule: "Last hitter + end rule", astra: "Video model", game_fit: "Game fit",
  score_fit: "Score fit", score_fit_alt_format: "Score fit (golden point)",
};

/**
 * The pipeline's alternative answers for the winner, if recorded
 * (prov.winner_team.candidates = {method: "A" | "B" | null}).
 * Returns [{ id, label, team, chosen }], skipping null answers.
 */
export function winnerCandidates(r) {
  const p = r?.prov?.winner_team;
  const cands = p?.candidates;
  if (!cands || typeof cands !== "object") return [];
  return Object.entries(cands).filter(([, v]) => v === "A" || v === "B")
    .map(([id, team]) => ({ id, label: CANDIDATE_LABELS[id] ?? id.replace(/_/g, " "), team, chosen: id === p.rule }));
}

/** Do the candidates disagree about the winner? */
export const candidatesDisagree = (r) => new Set(winnerCandidates(r).map((c) => c.team)).size > 1;

/** Is score_before trustworthy enough to show without a "?" */
export function scoreSure(r, threshold = CONFIDENCE.score) {
  const c = fieldConfidence(r, "score_before");
  return c == null ? false : c >= threshold;
}

/** "0.35" -> "35%" style label for a confidence, or "?" */
export const confText = (c) => (isNum(c) ? `${Math.round(c * 100)}%` : "?");

export const endReasonLabel = (er) => END_REASON_LABELS[er] ?? er ?? "?";
