// Tunable settings of the insights engine and rules. Defaults live here. To change them
// without touching this file, export `INSIGHTS = { engine: { q: 0.05 }, rules: { "lob-follow": { minN: 15 } } }`
// from web/js/config.js (deep-merged over these), or pass `settings` to generate().
import * as CFG from "../config.js";

export const DEFAULTS = {
  engine: {
    q: 0.1,                // Benjamini–Hochberg false discovery rate over every tested candidate
    minN: 10,              // default minimum sample per side of a comparison (a rule may ask for more)
    floorN: 8,             // no rule may go below this
    permutations: 2000,    // iterations of the permutation tests (rates over time)
    lowConfidence: 0.6,    // findings below this data confidence carry a ⚠ note
    perPlayer: 3,          // strengths / things to work on per player card
    top: 6,                // key takeaways
    perRuleTop: 2,         // at most this many takeaways from one rule
  },
  // Per rule: minN (sample per side) and the rule's own constants.
  rules: {
    "partner-compare": { minN: 15 },
    "rally-length": { minN: 12, short: 4, long: 9 },     // short: <= 4 shots; long: >= 9 shots
    "serve-points": { minN: 15 },
    "return-points": { minN: 15 },
    "first-serve": { minN: 15 },
    "formation-points": { minN: 10 },
    "net-presence": { minN: 20 },                         // rallies with both pairs tracked
    "no-mans-land": { minN: 20 },
    "lob-follow": { minN: 10 },
    "lob-follow-match": { minN: 20 },                     // descriptive match-level observation
    "shot-points": { minN: 12 },
    "shot-errors": { minN: 12, minK: 3 },
    "shot-winners": { minN: 12, minK: 3 },
    "shot-replies": { minN: 12, minK: 3 },
    "error-zone": { minN: 15, minK: 3 },
    "error-kind": { minN: 12 },
    "winner-error-balance": { minN: 15 },
    "pressure-points": { minN: 10 },
    "stamina-movement": { minN: 20 },                     // rallies per set with the player and another player tracked
    "stamina-errors": { minN: 30 },
    "return-depth": { minN: 15 },
    "return-side": { minN: 12 },
    "return-depth-payoff": { minN: 10 },
    "pair-sync": { minN: 30 },
    "middle-gap": { minN: 20 },
    "gap-points": { minN: 10 },
    "middle-winners": { minN: 10 },
    "reaction-delay": { minN: 40 },                       // opponent hits with a measured movement onset
    "first-step": { minN: 30 },                           // first steps with a direction to judge
    "recovery": { minN: 30 },                             // own shots the opponents returned
  },
};

function deepMerge(a, b) {
  if (!b || typeof b !== "object" || Array.isArray(b)) return b ?? a;
  const out = { ...a };
  for (const [k, v] of Object.entries(b)) out[k] = v && typeof v === "object" && !Array.isArray(v) ? deepMerge(a?.[k] ?? {}, v) : v;
  return out;
}

/** Effective settings: DEFAULTS <- config.js INSIGHTS <- override. */
export function insightSettings(override = null) {
  return deepMerge(deepMerge(DEFAULTS, CFG.INSIGHTS ?? {}), override ?? {});
}
