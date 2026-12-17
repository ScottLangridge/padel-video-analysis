// Shot-type and outcome vocabularies of the analyses and insights. Pure, no imports.

/**
 * Shot types with a name worth coaching on, in display order (the video model's "other" and
 * "unknown" are too vague): the highlights' variety score and the insight rules use them.
 */
export const NAMED_SHOT_TYPES = ["forehand", "backhand", "volley", "smash", "bandeja", "vibora", "lob"];
/** Every shot type in display order (hits per type, shot chains). */
export const SHOT_TYPES = ["serve", ...NAMED_SHOT_TYPES, "other", "unknown"];

export const OUT_OUTCOMES = ["out_left", "out_right", "out_back"];
export const ERROR_END_REASONS = ["error", "out_left", "out_right", "out_back", "net"];
