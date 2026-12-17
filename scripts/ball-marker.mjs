// Print the video ball marker at given times, by the same code path as scripts/ball-bench.mjs.
// node scripts/ball-marker.mjs data/<match> [tracks.json | ball.json] < times.json
// stdin: a JSON array of times (s). stdout: a JSON array of {t, point: [u, v] | null, conf, run}
// (source px; conf and run of the last trail point at t, null when no marker is drawn).
import fs from "node:fs";
import { markerAt } from "./ballbench-lib.mjs";
import { buildModel } from "../web/js/model.js";
import { LAYERS, ballTrail } from "../web/js/viewer/overlay.js";
import { ballWindow } from "../web/js/ballpath.js";

const [dir, sidecar] = process.argv.slice(2);
const load = path => JSON.parse(fs.readFileSync(path, "utf8"));
const raw = load(dir + "/match.json");
const tracks = load(sidecar ?? dir + "/tracks.json");
raw.tracks = tracks.groups ?? { ball: tracks.group };
const match = buildModel(raw);
const layer = LAYERS.find(l => l.id === "trail");
const times = JSON.parse(fs.readFileSync(0, "utf8"));
const out = times.map(t => {
  const point = markerAt(layer, match, t) ?? null;
  let conf = null, run = null;
  if (point) {
    const win = ballWindow(match, t);
    const pts = win ? ballTrail(match, t, win.t0) : [];
    const cur = pts[pts.length - 1];
    if (cur) ({ conf = null, run = null } = cur);
  }
  return { t, point, conf, run };
});
process.stdout.write(JSON.stringify(out));
