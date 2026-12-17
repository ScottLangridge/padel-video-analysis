// Helpers for scripts/ball-bench.mjs and scripts/ball-marker.mjs (the scoring helpers are unit
// tested in tests/viewer/ball-random.mjs).
import fs from "node:fs";
import { buildModel } from "../web/js/model.js";

// The viewer's match model of data/<match> (dir) with a ball sidecar: tracks.json (default) or a
// ball.json (its single track group).
export function loadBenchMatch(dir, sidecar) {
  const load = path => JSON.parse(fs.readFileSync(path, "utf8"));
  const raw = load(dir + "/match.json");
  const tracks = load(sidecar ?? dir + "/tracks.json");
  raw.tracks = tracks.groups ?? { ball: tracks.group };
  return buildModel(raw);
}

// Wilson score interval for k successes in n trials, z = 1.96 for 95 %. Returns [lo, hi] in 0..1.
export function wilson(k, n, z = 1.96) {
  if (!n) return [0, 1];
  const p = k / n, z2 = z * z, den = 1 + z2 / n;
  const mid = (p + z2 / (2 * n)) / den;
  const half = (z / den) * Math.sqrt(p * (1 - p) / n + z2 / (4 * n * n));
  return [Math.max(0, mid - half), Math.min(1, mid + half)];
}

// One labelled sample against the marker point ([u, v] source px, or undefined when none is drawn).
// ball: hit12 | hit24 | wrong (drawn > 24 px away) | missing; none: false (a marker) | clear.
export function scoreSample(s, point) {
  if (s.status === "ball") {
    if (!point) return { cls: "missing", d: Infinity };
    const d = Math.hypot(s.u - point[0], s.v - point[1]);
    return { cls: d <= 12 ? "hit12" : d <= 24 ? "hit24" : "wrong", d };
  }
  if (s.status === "none") return { cls: point ? "false" : "clear", d: null };
  return { cls: s.status, d: null };  // ambiguous / unlabelled: not scored
}

// Counts for a set of scored rows ({status, cls}).
export function summarize(rows) {
  const ball = rows.filter(r => r.status === "ball"), none = rows.filter(r => r.status === "none");
  const n = cls => rows.filter(r => cls.includes(r.cls)).length;
  return {
    ball: ball.length, within12: n(["hit12"]), within24: n(["hit12", "hit24"]),
    wrong: n(["wrong"]), missing: n(["missing"]),
    none: none.length, falseMarker: n(["false"]),
    ambiguous: rows.filter(r => r.status === "ambiguous").length,
    unlabelled: rows.filter(r => r.status === "unlabelled").length,
  };
}

// "k/n 83.3% [76.1, 88.7]"
export function rateText(k, n) {
  if (!n) return `${k}/0`;
  const [lo, hi] = wilson(k, n);
  return `${k}/${n} ${(100 * k / n).toFixed(1)}% [${(100 * lo).toFixed(1)}, ${(100 * hi).toFixed(1)}]`;
}

// The point at which an overlay layer draws its ball marker at time t ([u, v] source px), or
// undefined when it draws none. Captures the layer's arc() call on a no-op canvas context.
export function markerAt(layer, match, t) {
  let point;
  const noop = () => {};
  const context = {
    beginPath: noop, setLineDash: noop, moveTo: noop, lineTo: noop, stroke: noop, fill: noop,
    arc(u, v) { point = [u, v]; }
  };
  layer.draw(context, { t, match, scale: 1 });
  return point;
}
