// Print the video ball marker at given times, by the same code path as scripts/ball-bench.mjs.
// node scripts/ball-marker.mjs data/<match> [tracks.json | ball.json] < times.json
// stdin: a JSON array of times (s). stdout: a JSON array of {t, point: [u, v] | null, conf, run}
// (source px; conf and run of the last trail point at t, null when no marker is drawn).
import fs from "node:fs";
import { loadBenchMatch } from "./ballbench-lib.mjs";
import { ballMarker } from "../web/js/balltrail.js";

const [dir, sidecar] = process.argv.slice(2);
const match = loadBenchMatch(dir, sidecar);
const times = JSON.parse(fs.readFileSync(0, "utf8"));
const out = times.map(t => {
  const cur = ballMarker(match, t);
  if (!cur) return { t, point: null, conf: null, run: null };
  const { conf = null, run = null } = cur;
  return { t, point: [cur.u, cur.v], conf, run };
});
process.stdout.write(JSON.stringify(out));
