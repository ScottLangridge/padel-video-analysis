// A top-down court in SVG, shot markers and the heatmap ramp, for the views.
//
// Court SVGs use metres as user units: svg X = court x, svg Y = -court y, so the near (camera) end
// is at the bottom and the far end at the top.

import { COURT, ZONES } from "../../config.js";
import { isNum } from "./format.js";
import { s } from "./dom.js";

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

/** Small inline SVG with one marker for legends. */
export function markerSwatch(shape, cls) {
  return s("svg", { viewBox: "-6 -6 12 12", width: 12, height: 12, class: "pv-swatch" }, marker(shape, 0, 0, 3.6, { class: cls }));
}
