// Clip builders shared by the analyses. Pure, no DOM.
import { isNum } from "../util.js";

/**
 * Runs of consecutive rows (sorted by t, sampled every `dt` s) where `pred(row)` holds, as
 * clips. A run breaks at a row that fails, or at a gap longer than 1.5 samples. A run counts
 * when it covers at least `minLen` s (first to last sample plus one sample). Each clip is
 * padded by `pre` / `post` s (t0 never below 0).
 */
export function runClips(rows, pred, { dt, minLen = 1.0, pre = 1, post = 1, rally_id = null, label } = {}) {
  const out = [];
  let start = null, prev = null;
  const close = () => {
    if (start !== null && prev - start + dt >= minLen - 1e-9) out.push({ t0: Math.max(0, start - pre), t1: prev + post, rally_id, label });
    start = null;
  };
  for (const p of rows) {
    if (!isNum(p?.t)) continue;
    if (pred(p)) {
      if (start === null || p.t - prev > 1.5 * dt) { close(); start = p.t; }
      prev = p.t;
    } else close();
  }
  close();
  return out;
}
