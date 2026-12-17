// Shared building blocks for the analysis views: DOM/SVG helpers, number
// formatting ("n/a" for anything missing), a hover tooltip, clickable stat cells
// that play clips, filter chips, and a top-down court drawn in SVG.
//
// Court SVGs use metres as user units: svg X = court x, svg Y = -court y, so the
// near (camera) end is at the bottom and the far end at the top.

import { COURT, ZONES, TEAM_COLOURS, PLAYER_COLOURS } from "../config.js";
import { fmtTime as shellFmtTime } from "../ui/dom.js";
import { download } from "../ui/share.js";
import { ralliesCSV, shotsCSV, playerStatsCSV, csvName } from "../ui/csv.js";

// ---------------------------------------------------------------------------
// DOM
// ---------------------------------------------------------------------------

/** h("div.a.b", {attrs, on: {click}}, ...children) */
export function h(spec, attrs, ...children) {
  const [, tag = "div", rest = ""] = /^([a-z0-9-]*)(.*)$/i.exec(spec);
  const el = document.createElement(tag || "div");
  for (const part of rest.match(/[.#][^.#]+/g) ?? []) {
    if (part[0] === ".") el.classList.add(part.slice(1)); else el.id = part.slice(1);
  }
  if (attrs == null || typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs)) {
    if (attrs != null) children.unshift(attrs);
    attrs = {};
  }
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "on") for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  appendAll(el, children);
  return el;
}

const SVGNS = "http://www.w3.org/2000/svg";
/** s("circle", {cx, cy, r, on: {click}}, ...children) */
export function s(tag, attrs = {}, ...children) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs ?? {})) {
    if (v == null || v === false) continue;
    if (k === "on") for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
    else el.setAttribute(k, v);
  }
  appendAll(el, children);
  return el;
}

function appendAll(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

export const clear = (el) => { while (el.firstChild) el.firstChild.remove(); return el; };

// ---------------------------------------------------------------------------
// Formatting
// ---------------------------------------------------------------------------

const isNum = (x) => typeof x === "number" && Number.isFinite(x);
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
/** "11/15" for a pct stat, or "". */
/** "11/15" for a pct stat built from whole counts; "" otherwise (e.g. seconds). */
export const fracText = (st) => (Number.isInteger(st?.num) && Number.isInteger(st?.den) && st.den > 0 ? `${st.num}/${st.den}` : "");

// ---------------------------------------------------------------------------
// Match labels
// ---------------------------------------------------------------------------

export const playerOf = (match, id) => match?.index?.players?.get?.(id) ?? (match?.players ?? []).find((p) => p.id === id) ?? null;
export const playerName = (match, id) => (id ? playerOf(match, id)?.name ?? id : "?");
export const playerColour = (match, id) => playerOf(match, id)?.colour ?? PLAYER_COLOURS[id] ?? "#9aa0a6";
export const teamName = (match, t) => (t ? match?.teams?.[t]?.name ?? `Team ${t}` : "n/a");
export const teamColour = (t) => TEAM_COLOURS[t] ?? "#9aa0a6";
export const playerIds = (match) => (match?.players ?? []).map((p) => p.id);

/** Coloured dot + name: identity is never colour-only. */
export function playerTag(match, id, { short = false } = {}) {
  const name = playerName(match, id);
  return h("span.pv-ptag", h("i.pv-dot", { style: { background: playerColour(match, id) } }),
    short ? id : name);
}
export function teamTag(match, t) {
  return h("span.pv-ptag", h("i.pv-dot.pv-dot-sq", { style: { background: teamColour(t) } }), teamName(match, t));
}

// ---------------------------------------------------------------------------
// Tooltip (one shared element)
// ---------------------------------------------------------------------------

let tipEl = null;
export function showTip(evt, lines) {
  if (!tipEl) { tipEl = h("div.pv-tip", { role: "tooltip" }); document.body.append(tipEl); }
  clear(tipEl);
  for (const [i, l] of (Array.isArray(lines) ? lines : [lines]).entries()) tipEl.append(h(i ? "div" : "div.pv-tip-title", l));
  tipEl.style.display = "block";
  const pad = 14, r = tipEl.getBoundingClientRect();
  let x = evt.clientX + pad, y = evt.clientY + pad;
  if (x + r.width > innerWidth - 4) x = evt.clientX - r.width - pad;
  if (y + r.height > innerHeight - 4) y = evt.clientY - r.height - pad;
  tipEl.style.left = `${Math.max(4, x)}px`;
  tipEl.style.top = `${Math.max(4, y)}px`;
}
export function hideTip() { if (tipEl) tipEl.style.display = "none"; }
/** Attach hover tooltip lines (array or function returning one) to an element. */
export function tip(el, lines) {
  el.addEventListener("pointerenter", (e) => showTip(e, typeof lines === "function" ? lines() : lines));
  el.addEventListener("pointermove", (e) => showTip(e, typeof lines === "function" ? lines() : lines));
  el.addEventListener("pointerleave", hideTip);
  return el;
}

// ---------------------------------------------------------------------------
// Playing clips
// ---------------------------------------------------------------------------

/** Play clip windows [{t0,t1,rally_id}] through the shell player. Returns false if nothing to play. */
export function play(ctx, clips, label) {
  const list = (clips ?? []).filter((c) => c && isNum(c.t0) && isNum(c.t1) && c.t1 > c.t0);
  if (!list.length || !ctx?.player?.playlist) return false;
  hideTip();
  ctx.player.playlist(list, { label });
  return true;
}

/** Make an element play `clips` on click (and keyboard). No clips -> plain element. */
export function playable(el, ctx, clips, label) {
  const n = (clips ?? []).length;
  if (!n) return el;
  el.classList.add("pv-play");
  el.tabIndex = 0;
  el.setAttribute("role", "button");
  el.setAttribute("aria-label", `Play ${n} clip${n === 1 ? "" : "s"}: ${label}`);
  if (!el.title) el.title = `Play ${n} clip${n === 1 ? "" : "s"}`;
  const go = (e) => { e.stopPropagation(); play(ctx, clips, label); };
  el.addEventListener("click", go);
  el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(e); } });
  return el;
}

// ---------------------------------------------------------------------------
// Controls
// ---------------------------------------------------------------------------

/**
 * A row of toggle chips.
 * options: [{id, label, colour?}] ; value: id (single) or Set of ids (multi)
 * onChange(newValue)
 */
export function chips(label, options, value, onChange, { multi = false } = {}) {
  const wrap = h("div.pv-chips", { role: "group", "aria-label": label }, label ? h("span.pv-chips-label", label) : null);
  const render = () => {
    for (const b of wrap.querySelectorAll("button")) {
      const on = multi ? value.has(b.dataset.id) : value === b.dataset.id;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on);
    }
  };
  for (const o of options) {
    const b = h("button.pv-chip", { type: "button", dataset: { id: o.id } },
      o.colour ? h("i.pv-dot", { style: { background: o.colour } }) : null, o.label);
    b.addEventListener("click", () => {
      if (multi) {
        const next = new Set(value);
        if (next.has(o.id)) next.delete(o.id); else next.add(o.id);
        if (!next.size) return;                 // keep at least one selected
        value = next;
      } else value = o.id;
      render();
      onChange(value);
    });
    wrap.append(b);
  }
  render();
  return wrap;
}

/**
 * "Download CSV: ..." buttons. kinds: "stats" (needs the comparison result), "rallies", "shots".
 */
export function exportBar(ctx, kinds, { comparison } = {}) {
  const { match } = ctx;
  const make = {
    stats: ["Player stats", () => playerStatsCSV(match, comparison), "player_stats"],
    rallies: ["Rallies", () => ralliesCSV(match), "rallies"],
    shots: ["Shots", () => shotsCSV(match), "shots"],
  };
  return h("div.pv-export", h("span.pv-export-label", "Download CSV:"), kinds.filter((k) => make[k]).map((k) => {
    const [label, fn, what] = make[k];
    const b = h("button.pv-btn.pv-btn-sm", { type: "button", title: `Download ${label.toLowerCase()} as CSV`, dataset: { export: k } }, label);
    b.addEventListener("click", () => download(csvName(match, what), fn()));
    return b;
  }));
}

export function section(title, ...children) {
  return h("section.pv-section", title ? h("h3.pv-h3", title) : null, ...children);
}

export function empty(msg) { return h("div.pv-empty", msg); }

export function tile(label, value, sub) {
  return h("div.pv-tile", h("div.pv-tile-label", label), h("div.pv-tile-value", value), sub ? h("div.pv-tile-sub", sub) : null);
}

// ---------------------------------------------------------------------------
// Court (top-down SVG)
// ---------------------------------------------------------------------------

export const P = (x, y) => [x, -y];

/**
 * A top-down court.
 * opts.half: "full" | "far" | "near" (one half only) ; opts.zones: draw depth-zone lines ;
 * opts.labels: end labels ; opts.title: aria label
 * Returns { svg, layers: { under, data, over } } — draw into layers.data with court coords via P().
 */
export function court({ half = "full", zones = true, labels = true, title = "Court", className = "" } = {}) {
  const hw = COURT.halfWidth, hl = COURT.halfLength, m = 1.0;
  const vb = half === "far" ? [-hw - m, -hl - m, 2 * (hw + m), hl + 2 * m]
    : half === "near" ? [-hw - m, -m, 2 * (hw + m), hl + 2 * m]
    : [-hw - m, -hl - m, 2 * (hw + m), 2 * (hl + m)];
  const ends = half === "far" ? [1] : half === "near" ? [-1] : [1, -1];   // sign of court y per drawn half
  const svg = s("svg", { viewBox: vb.join(" "), class: `pv-court ${className}`, role: "img", "aria-label": title,
                         preserveAspectRatio: "xMidYMid meet" });
  const [fy0, fy1] = half === "far" ? [-hl, 0.6] : half === "near" ? [-0.6, hl] : [-hl, hl];   // floor, svg Y
  const under = s("g"), lines = s("g", { class: "pv-court-lines" }), data = s("g"), over = s("g");
  svg.append(s("rect", { x: -hw, y: fy0, width: 2 * hw, height: fy1 - fy0, class: "pv-court-floor" }), under, lines, data, over);

  if (zones) {
    for (const z of ZONES) {
      if (!isNum(z.max) || z.max >= hl) continue;
      for (const sg of ends) {
        lines.append(s("line", { x1: -hw, x2: hw, y1: -sg * z.max, y2: -sg * z.max, class: "pv-zone-line" }));
      }
    }
  }
  const SL = COURT.serviceLine;
  for (const sg of ends) {
    lines.append(s("line", { x1: -hw, x2: hw, y1: -sg * SL, y2: -sg * SL, class: "pv-line" }));
    lines.append(s("line", { x1: 0, x2: 0, y1: 0, y2: -sg * SL, class: "pv-line" }));
    // walls: back glass, side glass (|y| 6..10), mesh (|y| < 6)
    lines.append(s("line", { x1: -hw, x2: hw, y1: -sg * hl, y2: -sg * hl, class: "pv-glass" }));
    for (const sx of [-1, 1]) {
      lines.append(s("line", { x1: sx * hw, x2: sx * hw, y1: -sg * COURT.sideGlassLow[0], y2: -sg * hl, class: "pv-glass" }));
      lines.append(s("line", { x1: sx * hw, x2: sx * hw, y1: 0, y2: -sg * COURT.sideGlassLow[0], class: "pv-mesh" }));
    }
  }
  lines.append(s("line", { x1: -hw - 0.25, x2: hw + 0.25, y1: 0, y2: 0, class: "pv-net" }));
  if (labels) {
    if (half !== "near") over.append(s("text", { x: 0, y: -hl - 0.4, class: "pv-court-label", "text-anchor": "middle" }, "far end"));
    if (half !== "far") over.append(s("text", { x: 0, y: hl + 0.75, class: "pv-court-label", "text-anchor": "middle" }, "near end (camera)"));
  }
  return { svg, layers: { under, data, over } };
}

/** Sequential single-hue fill for a magnitude in [0, 1] (heatmaps). Opacity ramp on one hue. */
export function heatOpacity(f) { return isNum(f) && f > 0 ? 0.08 + 0.87 * Math.sqrt(Math.min(1, f)) : 0; }

/** Horizontal scale legend for a heatmap: "0 ... max unit". */
export function heatLegend(max, unit) {
  const w = 160;
  const g = s("svg", { viewBox: `0 0 ${w} 26`, class: "pv-heat-legend", width: w, height: 26, role: "img", "aria-label": `Scale 0 to ${max} ${unit}` });
  const n = 12;
  for (let i = 0; i < n; i++) g.append(s("rect", { x: i * (w / n), y: 0, width: w / n - 1, height: 10, class: "pv-heat", "fill-opacity": heatOpacity((i + 0.5) / n) }));
  g.append(s("text", { x: 0, y: 23, class: "pv-axis-text" }, "0"));
  g.append(s("text", { x: w, y: 23, class: "pv-axis-text", "text-anchor": "end" }, `${max} ${unit}`));
  return g;
}

/** Outcome encoding: colour AND shape, so it never relies on colour alone. */
export const OUTCOMES = [
  { id: "in", label: "In play", shape: "circle", cls: "pv-o-in" },
  { id: "winner", label: "Winner", shape: "diamond", cls: "pv-o-win" },
  { id: "out", label: "Out (left/right/back) or serve fault", shape: "cross", cls: "pv-o-out" },
  { id: "net", label: "Net", shape: "triangle", cls: "pv-o-net" },
  { id: "unknown", label: "Unknown", shape: "ring", cls: "pv-o-unk" },
];
export const outcomeGroup = (o) => (o === "in" || o === "winner" || o === "net" ? o
  : o === "fault" || o?.startsWith?.("out") ? "out" : "unknown");

/** A marker of the given shape centred at (x, y) in svg units; r is the radius. */
export function marker(shape, x, y, r, attrs = {}) {
  switch (shape) {
    case "diamond": return s("path", { d: `M${x} ${y - r * 1.3}L${x + r * 1.3} ${y}L${x} ${y + r * 1.3}L${x - r * 1.3} ${y}Z`, ...attrs });
    case "cross": return s("path", { d: `M${x - r} ${y - r}L${x + r} ${y + r}M${x - r} ${y + r}L${x + r} ${y - r}`, ...attrs, class: `${attrs.class ?? ""} pv-stroke-mark` });
    case "triangle": return s("path", { d: `M${x} ${y - r * 1.2}L${x + r * 1.1} ${y + r * 0.8}L${x - r * 1.1} ${y + r * 0.8}Z`, ...attrs });
    case "ring": return s("circle", { cx: x, cy: y, r, ...attrs, class: `${attrs.class ?? ""} pv-ring` });
    default: return s("circle", { cx: x, cy: y, r, ...attrs });
  }
}

export function legend(items) {
  return h("div.pv-legend", items.map((it) => h("span.pv-legend-item",
    it.svg ?? (it.colour ? h("i.pv-dot", { style: { background: it.colour } }) : null), it.label)));
}

/** Small inline SVG with one marker for legends. */
export function markerSwatch(shape, cls) {
  return s("svg", { viewBox: "-6 -6 12 12", width: 12, height: 12, class: "pv-swatch" }, marker(shape, 0, 0, 3.6, { class: cls }));
}

/** Sort helper for table columns: nulls last regardless of direction. */
export function cmp(a, b, dir = 1) {
  const na = a == null || (typeof a === "number" && !Number.isFinite(a)), nb = b == null || (typeof b === "number" && !Number.isFinite(b));
  if (na && nb) return 0;
  if (na) return 1;
  if (nb) return -1;
  return (typeof a === "string" ? a.localeCompare(b) : a - b) * dir;
}

/** Subscribe to a player event; returns an unsubscribe function (or a no-op). */
export function listen(ctx, evt, cb) {
  try {
    const off = ctx?.player?.on?.(evt, cb);
    return typeof off === "function" ? off : () => {};
  } catch { return () => {}; }
}

/** A view's analysis keys (analyses/jobs.js): its `needs`, an array or a function of the match. */
export const needsOf = (view, match) => (typeof view?.needs === "function" ? view.needs(match) : view?.needs) ?? [];

/**
 * Re-render a view on state signals ("players": a rename, "results": a corrected rally), once
 * its analyses are memoised again (ctx.analyses.ready: after a correction they are recomputed,
 * in the analysis worker when there is one). render() runs only while isMounted(). Returns the
 * unsubscribe functions.
 */
export function rerenderOn(ctx, keys, isMounted, render, events = ["players", "results"]) {
  let ticket = 0;
  return events.map((evt) => {
    const off = ctx.state?.on?.(evt, () => {
      const mine = ++ticket;
      const go = () => { if (mine === ticket && isMounted()) render(ctx); };
      if (ctx.analyses?.ready) ctx.analyses.ready(keys).then(go, (e) => { console.error(e); go(); });
      else go();
    });
    return typeof off === "function" ? off : () => {};
  });
}

// ---------------------------------------------------------------------------
// Uncertainty of a rate (analyses/uncertainty.js, comparison rows' `unc`)
// ---------------------------------------------------------------------------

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
  return h("span.pv-ci", { "aria-hidden": "true" },
    h("i.pv-ci-range", { style: { left: `${(lo * 100).toFixed(1)}%`, width: `${Math.max(0.5, (hi - lo) * 100).toFixed(1)}%` } }),
    h("i.pv-ci-val", { style: { left: `${(st.v * 100).toFixed(1)}%` } }));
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
