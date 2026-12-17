// Measure the video marker itself in source px. Counts misses and missing markers alike.
// node scripts/ball-bench.mjs data/<match> [tracks.json | ball.json] [--errors] [--validation]
import fs from "node:fs";
import { buildModel } from "../web/js/model.js";
import { LAYERS } from "../web/js/viewer/overlay.js";

const args = process.argv.slice(2);
const [dir, sidecar] = args.filter(a => !a.startsWith("--"));
const load = path => JSON.parse(fs.readFileSync(path, "utf8"));
const labels = load(dir + (args.includes("--validation") ? "/labels/ball_validation.json" : "/labels/ball_stills.json"));
const raw = load(dir + "/match.json");
const tracks = load(sidecar ?? dir + "/tracks.json");
raw.tracks = tracks.groups ?? { ball: tracks.group };
const match = buildModel(raw);
const layer = LAYERS.find(l => l.id === "trail");

function marker(t) {
  let point;
  const noop = () => {};
  const context = {
    beginPath: noop, setLineDash: noop, moveTo: noop, lineTo: noop, stroke: noop, fill: noop,
    arc(u, v) { point = [u, v]; }
  };
  layer.draw(context, { t, match, scale: 1 });
  return point;
}

const rows = labels.samples.filter(s => s.u != null).map(s => {
  const point = marker(s.t);
  const d = point ? Math.hypot(s.u - point[0], s.v - point[1]) : Infinity;
  if (args.includes("--errors") && d > 12)
    console.log(s.rally, s.t, s.u, s.v, "->", point?.map(Math.round) ?? "missing", Math.round(d));
  return { ...s, d };
});
function report(name, subset) {
  const n = subset.length;
  if (!n) return;
  const count = limit => subset.filter(s => s.d <= limit).length;
  const rate = limit => (100 * count(limit) / n).toFixed(1) + "%";
  console.log(name, "n", n, "shown", rate(Number.MAX_VALUE), "≤12px", count(12), rate(12), "≤24px", count(24), rate(24));
}
console.log("Labelled", rows.length, "of", labels.samples.length, "sampled frames");
for (const rally of new Set(rows.map(s => s.rally))) report(rally, rows.filter(s => s.rally === rally));
report("all", rows);
report("easy", rows.filter(s => s.easy));
report("random stills", rows.filter(s => s.random));
report("easy outside original verifier training",
       rows.filter(s => s.easy && labels.outsideTraining.includes(s.rally)));
