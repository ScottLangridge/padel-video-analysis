// Playback speed policy shared by the Viewer (transport bar, keys) and the Rally replay view.

export const SPEEDS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2];
export const SLOW_MO = 0.25;

/** One step faster (dir 1) or slower (dir -1) through SPEEDS; an unlisted rate counts as 1×. */
export function stepSpeed(state, dir) {
  const i = SPEEDS.indexOf(state.get("rate"));
  state.set("rate", SPEEDS[Math.max(0, Math.min(SPEEDS.length - 1, (i < 0 ? SPEEDS.indexOf(1) : i) + dir))]);
}

let rateBeforeSlow = 1;
/** Slow motion on/off (the S key): SLOW_MO, then back to the rate it replaced. */
export function toggleSlowMo(state) {
  const r = state.get("rate");
  if (r === SLOW_MO) state.set("rate", rateBeforeSlow === SLOW_MO ? 1 : rateBeforeSlow);
  else { rateBeforeSlow = r; state.set("rate", SLOW_MO); }
}
