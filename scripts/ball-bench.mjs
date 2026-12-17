// Measure the video marker itself in source px. Counts misses and missing markers alike.
// node scripts/ball-bench.mjs data/<match> [tracks.json | ball.json] [--errors] [--validation]
// node scripts/ball-bench.mjs data/<match> [tracks.json | ball.json] --random [--split tune|test] [--errors]
import fs from "node:fs";
import { scoreSample, summarize, rateText, markerAt } from "./ballbench-lib.mjs";
import { buildModel } from "../web/js/model.js";
import { LAYERS } from "../web/js/viewer/overlay.js";

const args = process.argv.slice(2);
const [dir, sidecar] = args.filter((a, i) => !a.startsWith("--") && args[i - 1] !== "--split");
const load = path => JSON.parse(fs.readFileSync(path, "utf8"));
const random = args.includes("--random");
const labels = load(dir + (random ? "/labels/ball_random.json"
  : args.includes("--validation") ? "/labels/ball_validation.json" : "/labels/ball_stills.json"));
const raw = load(dir + "/match.json");
const tracks = load(sidecar ?? dir + "/tracks.json");
raw.tracks = tracks.groups ?? { ball: tracks.group };
const match = buildModel(raw);
const layer = LAYERS.find(l => l.id === "trail");

const marker = t => markerAt(layer, match, t);

if (random) benchRandom(); else benchFixed();

// Blind random set (docs/BALL_BENCH.md "Random blind set"). The test split stays blind: it is
// only scored when --split test is given explicitly.
function benchRandom() {
  const i = args.indexOf("--split");
  const split = i >= 0 ? args[i + 1] : "tune";
  if (!["tune", "test"].includes(split)) throw new Error("--split tune|test");
  const rows = labels.samples.filter(s => s.split === split).map(s => {
    const point = s.status === "ball" || s.status === "none" ? marker(s.t) : undefined;
    return { ...s, point, ...scoreSample(s, point) };
  });
  console.log(`Random blind set, split ${split}: ${rows.length} samples`);
  for (const [name, subset] of [["all", rows], ["match", rows.filter(s => s.phase === "match")],
                                ["practice", rows.filter(s => s.phase === "practice")]]) {
    if (!subset.length) continue;
    const c = summarize(subset);
    console.log(`${name}: ball ${c.ball}, none ${c.none}, ambiguous ${c.ambiguous}, unlabelled ${c.unlabelled}`);
    console.log(`  ≤24px  ${rateText(c.within24, c.ball)}`);
    console.log(`  ≤12px  ${rateText(c.within12, c.ball)}`);
    console.log(`  ball misses: wrong place (>24px) ${c.wrong}, missing ${c.missing}`);
    console.log(`  false marker on none ${rateText(c.falseMarker, c.none)}`);
  }
  // Ball samples per label source ("how"): proposal / refined / zoom are blind agent labels,
  // human_* the user, adjudicated_* the tracker-assisted adjudicators (not blind).
  console.log("ball samples by label source (how):");
  const balls = rows.filter(s => s.status === "ball");
  for (const [how, n] of countBy(balls, s => s.how ?? "?")) {
    const c = summarize(balls.filter(s => (s.how ?? "?") === how));
    console.log(`  ${how.padEnd(20)} n ${String(n).padStart(3)}  ≤24px ${rateText(c.within24, c.ball)}`);
  }
  const blind = rows.filter(s => !String(s.how ?? "").startsWith("adjudicated_"));
  const cb = summarize(blind);
  console.log(`  without adjudicated_*: ball ${cb.ball}  ≤24px ${rateText(cb.within24, cb.ball)}`);
  if (args.includes("--errors")) {
    for (const s of rows) {
      if (s.status === "ball" && !(s.d <= 12))
        console.log(s.id, s.rally, s.t, s.u, s.v, "->", s.point?.map(Math.round) ?? "missing",
                    Number.isFinite(s.d) ? Math.round(s.d) : "");
      if (s.cls === "false") console.log(s.id, s.rally, s.t, "none ->", s.point.map(Math.round));
    }
  }
}

function countBy(rows, key) {
  const m = new Map();
  for (const r of rows) m.set(key(r), (m.get(key(r)) ?? 0) + 1);
  return [...m].sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0])));
}

function benchFixed() {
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
}
