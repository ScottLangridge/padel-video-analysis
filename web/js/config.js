// Central UI + geometry configuration. Change things here, not in views/analyses.
// Court conventions: docs/SCHEMA.md §2 (metres, origin at net centre,
// x across -5..5 (+x = camera right), y along -10..10 (-y = near/camera half)).

export const COURT = Object.freeze({
  width: 10,
  length: 20,
  halfWidth: 5,
  halfLength: 10,
  serviceLine: 6.95,        // |y| of the service lines
  netHeightCentre: 0.88,
  netHeightPost: 0.92,
  backGlassHeight: 3,
  sideGlassTall: [8, 10],   // |y| range of 3 m side glass
  sideGlassLow: [6, 8],     // |y| range of 2 m side glass
  meshHeight: 4,
});

// Depth zones by distance from the net d = |y| (metres). Ordered; `max` is exclusive.
// Tweak the boundaries here and every zone stat follows (zones are derived at load).
export const ZONES = [
  { id: "net",  label: "Net",            max: 3 },
  { id: "mid",  label: "No-man's land",  max: 7 },
  { id: "back", label: "Back",           max: Infinity },
];

// Condensed playback: how much video to keep around each play segment (seconds).
export const PLAYBACK = { padBefore: 1.5, padAfter: 1.5, mergeGapBelow: 2.0 };

export const TEAM_COLOURS = { A: "#e6553a", B: "#3a8fe6" };
export const TEAM_NAMES = { A: "Team A", B: "Team B" };   // defaults; match.teams / overrides win

// Fallback player colours if match.json has none.
export const PLAYER_COLOURS = { P1: "#e6553a", P2: "#f2a93b", P3: "#3a8fe6", P4: "#46c2a5" };

export const OUTCOME_LABELS = {
  in: "In", winner: "Winner", net: "Net",
  out_left: "Out left", out_right: "Out right", out_back: "Out back",
  fault: "Fault", let: "Let (serve replayed)", unknown: "?",
};

export const FAULT_REASON_LABELS = {
  net: "Net", long: "Long", wrong_box: "Wrong box", wall_first: "Wall before bounce",
  mesh: "Fence after bounce", foot_fault: "Foot fault", other: "Other", unknown: "?",
};

export const END_REASON_LABELS = {
  winner: "Winner", error: "Error", out_left: "Out left", out_right: "Out right",
  out_back: "Out back", net: "Net", double_fault: "Double fault", let: "Let (point replayed)", unknown: "?",
};

// Confidence thresholds (0..1). A rally whose winner confidence is below `tentative` is drawn
// as tentative (hatched) on the ribbon and offered first for correction; a score below `score`
// is shown with a "?".
export const CONFIDENCE = { tentative: 0.5, score: 0.6 };

// Paths the app fetches (served by src/server.js from the repo root).
export const DATA_BASE = "/data";

// ---------------------------------------------------------------------------
// Geometry helpers
// ---------------------------------------------------------------------------

/** Depth zone id ("net" | "mid" | "back") for a court y (or [x, y]). */
export function zoneOf(yOrCourt, zones = ZONES) {
  const y = Array.isArray(yOrCourt) ? yOrCourt[1] : yOrCourt;
  if (y == null || Number.isNaN(y)) return null;
  const d = Math.abs(y);
  for (const z of zones) if (d < z.max) return z.id;
  return zones[zones.length - 1].id;
}

/** "near" (y < 0, camera half) or "far". */
export function courtHalf(y) {
  if (y == null || Number.isNaN(y)) return null;
  return y < 0 ? "near" : "far";
}

/** Lane from a player's own point of view on their end: "left" | "right". */
export function laneOf(x, side) {
  const rightIsPositive = side === "near";
  return (x >= 0) === rightIsPositive ? "right" : "left";
}

/** Is a court point inside the playing area (inside the walls)? */
export function inCourt([x, y]) {
  return Math.abs(x) <= COURT.halfWidth && Math.abs(y) <= COURT.halfLength;
}

/** Which service box a serve must land in: { xMin, xMax, yMin, yMax } (court metres). */
export function serviceBox(receiverSide, boxLane) {
  const s = receiverSide === "near" ? -1 : 1;
  const xPositive = (boxLane === "right") === (receiverSide === "near");
  return {
    xMin: xPositive ? 0 : -COURT.halfWidth, xMax: xPositive ? COURT.halfWidth : 0,
    yMin: s < 0 ? -COURT.serviceLine : 0, yMax: s < 0 ? 0 : COURT.serviceLine,
  };
}
