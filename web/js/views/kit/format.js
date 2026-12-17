// Number formatting for the views: "n/a" for anything missing.

import { fmtTime as shellFmtTime } from "../../ui/dom.js";

export const isNum = (x) => typeof x === "number" && Number.isFinite(x);
export const NA = "n/a";

/** Shell clock format (ui/dom.js), but "n/a" for a missing time like every view value. */
export function fmtTime(t) {
  return isNum(t) ? shellFmtTime(t) : NA;
}

/** Format a raw number by kind: int | pct | m | m1 | s | s2 | ratio | num1 */
export function fmtNum(v, kind = "int") {
  if (!isNum(v)) return NA;
  switch (kind) {
    case "pct": return `${Math.round(v * 100)}%`;
    case "m": return `${Math.round(v).toLocaleString()} m`;
    case "m1": return `${v.toFixed(1)} m`;
    case "s": return v < 60 ? `${v.toFixed(1)} s` : fmtTime(v);
    case "ratio": return v.toFixed(2);
    case "num1": return v.toFixed(1);
    case "s2": return `${v.toFixed(2)} s`;
    default: return Math.round(v).toLocaleString();
  }
}
/** Format a stat cell {v, num, den}. */
export const fmtStat = (st, kind) => fmtNum(st?.v, kind);
/** "11/15" for a pct stat built from whole counts; "" otherwise (e.g. seconds). */
export const fracText = (st) => (Number.isInteger(st?.num) && Number.isInteger(st?.den) && st.den > 0 ? `${st.num}/${st.den}` : "");

/** Sort helper for table columns: nulls last regardless of direction. */
export function cmp(a, b, dir = 1) {
  const na = a == null || (typeof a === "number" && !Number.isFinite(a)), nb = b == null || (typeof b === "number" && !Number.isFinite(b));
  if (na && nb) return 0;
  if (na) return 1;
  if (nb) return -1;
  return (typeof a === "string" ? a.localeCompare(b) : a - b) * dir;
}
