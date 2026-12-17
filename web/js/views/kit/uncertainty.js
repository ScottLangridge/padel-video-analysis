// Uncertainty of a rate (analyses/uncertainty.js, comparison rows' `unc`).

import { isNum } from "./format.js";
import { hAttr } from "./dom.js";
import { tip } from "./tooltip.js";

const BASIS_TEXT = {
  shots: "of these shots have an unsure hit (confidence < 0.6 or a likely phantom)",
  serves: "of these serves have an unsure hit (confidence < 0.6 or a likely phantom)",
  points: "of the points played have an unsure winner",
  bounces: "of the landed shots have an unsure bounce (confidence < 0.6)",
  tracks: "of the play time has no tracked position",
};

/** Tooltip lines for a rate's uncertainty record: N, the 90% interval, the low-confidence share. */
export function uncLines(u) {
  if (!u) return [];
  const pc = (x) => `${Math.round(x * 100)}%`;
  const out = [];
  if (u.counted) {
    out.push(`N = ${u.n}${u.small ? " (fewer than 10: too few to read much into)" : ""}`);
    if (u.ci) out.push(`90% interval ${pc(u.ci[0])}–${pc(u.ci[1])} (Wilson)`);
  } else if (isNum(u.n)) out.push(`Share of ${Math.round(u.n)} s of play: samples are not independent, so no interval`);
  if (isNum(u.low)) out.push(`${pc(u.low)} ${BASIS_TEXT[u.basis] ?? "of the data is low-confidence"}`);
  return out;
}

/**
 * A subtle range bar under a rate: the 90% interval on a 0–100% track with a tick at the value.
 * Null without an interval.
 */
export function uncBar(st, u) {
  if (!u?.ci || !isNum(st?.v)) return null;
  const [lo, hi] = u.ci;
  return hAttr("span.pv-ci", { "aria-hidden": "true" },
    hAttr("i.pv-ci-range", { style: { left: `${(lo * 100).toFixed(1)}%`, width: `${Math.max(0.5, (hi - lo) * 100).toFixed(1)}%` } }),
    hAttr("i.pv-ci-val", { style: { left: `${(st.v * 100).toFixed(1)}%` } }));
}

/** Decorate a cell that shows a rate: range bar, greyed when N < 10, hover lines. */
export function withUncertainty(el, st, u, title) {
  if (!u) return el;
  const bar = uncBar(st, u);
  if (bar) el.append(bar);
  if (u.small) el.classList.add("pv-small-n");
  if (isNum(u.low) && u.low >= 0.25) el.classList.add("pv-lowconf");
  const lines = uncLines(u);
  if (lines.length) {
    el.setAttribute("aria-description", lines.join(". "));
    tip(el, [title, ...lines]);
    el.removeAttribute("title");
  }
  return el;
}
