// Python/JS parity for the override merge and the derived fields (SCHEMA.md §5, §9, §12),
// plus regression checks for the review findings H1, H2, H4, M1, M3, M6.
//   node tests/model/run.mjs        (needs python3 on PATH)
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { applyOverrides, normalise, buildModel, upgrade, isPoint } from "../../web/js/model.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const raw = JSON.parse(readFileSync(path.join(root, "data/synthetic/match.json"), "utf8"));
const { cases } = JSON.parse(readFileSync(path.join(root, "tests/model/cases.json"), "utf8"));
const KEYS = ["title", "teams", "players", "rallies", "shots", "events", "segments"];

let fails = 0, passes = 0;
const check = (c, msg) => { if (c) passes++; else { fails++; console.error(`  FAIL ${msg}`); } };

function diff(a, b, where, out) {
  if (out.length > 5) return;
  if (typeof a === "number" && typeof b === "number") { if (a !== b) out.push(`${where}: ${a} != ${b}`); return; }
  if (a === null || b === null || typeof a !== "object" || typeof b !== "object") {
    if (a !== b && !(a === undefined && b === null) && !(a === null && b === undefined)) out.push(`${where}: ${JSON.stringify(a)} != ${JSON.stringify(b)}`);
    return;
  }
  for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) diff(a[k], b[k], `${where}.${k}`, out);
}

// --- parity
const py = JSON.parse(execFileSync("python3", [path.join(root, "tests/model/parity.py")], { encoding: "utf8", maxBuffer: 1 << 28 }));
const base = upgrade(structuredClone({ ...raw, tracks: null }));
const js = cases.map((c) => {
  const warnings = [];
  let m = base;
  for (const layer of c.layers) m = applyOverrides(m, layer, warnings);
  m = normalise(applyOverrides(m, null));
  return { name: c.name, warnings, ...Object.fromEntries(KEYS.map((k) => [k, m[k]])) };
});
console.log("parity: python vs js");
for (let i = 0; i < cases.length; i++) {
  const out = [];
  diff(py[i], js[i], cases[i].name, out);
  check(out.length === 0, `${cases[i].name}\n      ${out.join("\n      ")}`);
}
const res = Object.fromEntries(js.map((r) => [r.name, r]));
const rally = (r, id) => r.rallies.find((x) => x.id === id);
{ // session phases (SCHEMA.md §3.3): v2 upgrades to v3; a practice rally is never a point
  const ph = rally(res["rally moved to the practice phase"], "R003");
  check(ph.phase === "practice" && !isPoint(ph) && !isPoint({ ...ph, winner_team: "A", prov: { winner_team: { source: "manual" } } }), "practice rally is not a point, even with a manual winner");
  check(upgrade({ schema: "padel-match/2" }).schema === "padel-match/3" && upgrade({ schema: "padel-match/1" }).schema === "padel-match/3", "upgrade /1 and /2 -> /3");
}

// --- regressions (JS side; parity makes them hold in Python too)
console.log("regressions");
const h1 = res["H1 segment keyed by a 7-digit t0"];
check(h1.segments.find((s) => s.t0 === 1290.671)?.kind === "break" && h1.warnings.length === 0, "H1: 7-significant-digit segment key applies");
check(res["H1 play segment keyed by rally id"].segments.find((s) => s.rally_id === "R003")?.kind === "dead", "H1: play segment keyed by rally id");
const h2 = res["H2 serve hitter reassigned moves rally.server"];
check(rally(h2, "R005").server === "P2" && rally(h2, "R005").serving_team === "A", "H2: hitter fix reaches rally.server");
check(rally(res["H2 last hitter reassigned moves rally.last_hitter"], "R005").last_hitter === "P4", "H2: hitter fix reaches rally.last_hitter");
check(rally(res["H2 manual rally summary beats derived"], "R005").server === "P2", "H2: manual summary override wins");
const h4 = res["H4 ghost records are skipped"];
check(h4.rallies.length === raw.rallies.length && !rally(h4, "R999") && h4.warnings.length === 4, `H4: ghost records skipped with warnings (${h4.warnings.length})`);
check(rally(res["H4 complete new records are created"], "R900")?.winner_team === "A", "H4: complete record created");
check(res["H4 malformed layer parts"].warnings.length >= 4, "H4: malformed layer parts reported");
let bm;
try { bm = buildModel({ ...raw, tracks: null }, { overrides: [{ players: "x", rallies: { R999: { winner_team: "B" } } }, 42] }); } catch (e) { bm = null; }
check(bm && bm.rallies.length === raw.rallies.length && bm.warnings.length >= 2, "H4: buildModel survives bad layers and reports them");
const m6 = res["M6 shot moved to another rally moves its events"];
check(m6.events.filter((e) => e.shot_id === "R002-S03").every((e) => e.rally_id === "R003"), "M6: events follow their shot's rally");
check(res["delete rally cascades"].events.every((e) => e.rally_id !== "R002") && res["delete rally cascades"].segments.every((s) => s.rally_id !== "R002"), "rally delete cascades");

// Review answers (SCHEMA.md §5 "Hand-checked results"): the fields merge like any rally field
// (parity above covers Python), are marked manual, and a manual last_hitter beats the shots.
const rv = res["review answers: hand-checked result fields"];
const nap = rally(rv, "R004");
check(nap.not_a_point === true && nap.winner_team == null && nap.verified === true && nap.prov.not_a_point?.source === "manual", "review: not_a_point + winner_team null, manual");
check(rally(rv, "R006").error_type === "unforced" && rally(rv, "R006").last_hitter === "P3", "review: error_type (later layer wins), last_hitter set");
check(rally(rv, "R007").last_hitter === "P2" && rally(rv, "R007").prov.last_hitter?.source === "manual", "review: a manual last_hitter beats the derived one");
const rvm = buildModel({ ...raw, tracks: null }, { overrides: [{ rallies: { R004: { not_a_point: true, winner_team: null, verified: true } } }] });
check(!isPoint(rvm.index.rallies.get("R004")), "review: a not_a_point rally is not a point (isPoint)");

// M1: a let keeps the attempt number; M3: the pre-serve bounce is never the serve's bounce
const syn = buildModel({ ...raw, tracks: null });
const letShots = syn.shots.filter((s) => s.outcome === "let");
check(letShots.length > 0, "synthetic data has service lets");
for (const l of letShots) {
  const r = syn.index.rallies.get(l.rally_id);
  const next = r.shots.find((s) => s.index === l.index + 1);
  check(next?.type === "serve" && next.attempt === l.attempt, `M1: serve after the let in ${r.id} keeps attempt ${l.attempt}`);
}
const tricky = structuredClone({ ...raw, tracks: null });
const pre = tricky.events.find((e) => e.pre_serve);
pre.shot_id = tricky.shots.find((s) => s.rally_id === pre.rally_id && s.type === "serve").id;   // mis-assigned
const tm = buildModel(tricky);
const sv = tm.index.shots.get(pre.shot_id);
check(sv.bounce && sv.bounce.event_id !== pre.id && sv.bounce.t >= sv.t, "M3: pre-serve bounce is not the serve's bounce");

console.log(`\n${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
