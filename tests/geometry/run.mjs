// Cross-language projection test: web/js/geometry.js must reproduce pipeline/model.py.
//   python3 tests/geometry/make_fixture.py   (after changing the Python geometry or a calibration)
//   node tests/geometry/run.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { pxFromCourt, courtFromPx, pxFromCourt3d, courtFromPxAtHeight, homographyFromPoints, applyH } from "../../web/js/geometry.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const fx = JSON.parse(readFileSync(path.join(here, "fixture.json"), "utf8"));
const PX_TOL = 0.5, M_TOL = 0.005;
let fails = 0, n = 0;
const d = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
function check(name, got, want, tol) {
  n++;
  const ok = want === null ? got === null : got !== null && d(got, want) <= tol;
  if (!ok) { fails++; console.error(`  FAIL ${name}: got ${JSON.stringify(got)} want ${JSON.stringify(want)}`); }
}
let maxPx = 0;
for (const [name, c] of Object.entries(fx.cases)) {
  const cal = c.calibration;
  for (const t of c.px_from_court) { const g = pxFromCourt(cal, t.in); maxPx = Math.max(maxPx, d(g, t.out)); check(`${name} px_from_court ${t.in}`, g, t.out, PX_TOL); }
  for (const t of c.court_from_px) check(`${name} court_from_px ${t.in}`, courtFromPx(cal, t.in), t.out, M_TOL);
  for (const t of c.px_from_court3d) check(`${name} px_from_court3d ${t.in}`, pxFromCourt3d(cal, t.in), t.out, PX_TOL);
  for (const t of c.court_from_px_at_height) check(`${name} court_from_px_at_height ${t.in}`, courtFromPxAtHeight(cal, t.in, t.z), t.out, M_TOL);
  for (const t of c.scaled) check(`${name} scaled ${t.in}`, pxFromCourt(cal, t.in, t.size), t.out, PX_TOL);
}
// homographyFromPoints (web/calibrate.html): recovers a fixture homography from its own points,
// exactly from 4 and in least squares from more
for (const [name, c] of Object.entries(fx.cases)) {
  const Hc = c.calibration.H_court_to_px;
  if (!Hc) continue;
  const court = [[-5, 10], [5, 10], [-5, -6.95], [5, -6.95], [0, 6.95], [0, -6.95]];
  for (const k of [4, 6]) {
    const src = court.slice(0, k), dst = src.map(([x, y]) => applyH(Hc, x, y));
    const Hf = homographyFromPoints(src, dst);
    check(`${name} homographyFromPoints(${k}) at the net post`, applyH(Hf, 5, 0), applyH(Hc, 5, 0), 1e-3);
  }
}
console.log(`geometry: ${n - fails} passed, ${fails} failed (max ground px diff ${maxPx.toExponential(2)})`);
process.exit(fails ? 1 : 0);
