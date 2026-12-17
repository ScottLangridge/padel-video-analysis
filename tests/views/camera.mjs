// Rally Replay camera maths (web/js/views/camera3d.js).
//   node tests/views/camera.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { makeCamera, orbitEye, projectSegment, projectPolygon, viewFromCalibration, clampPitch, NEAR, MAX_PITCH } from "../../web/js/views/camera3d.js";
import { rodrigues, pxFromCourt3d } from "../../web/js/geometry.js";

let fails = 0, n = 0;
const check = (c, msg) => { n++; if (!c) { fails++; console.error(`  FAIL ${msg}`); } };
const near = (a, b, tol = 1e-6) => Math.abs(a - b) <= tol;
const DEG = Math.PI / 180;

// --- orbit and basis ---------------------------------------------------------------
{
  const v = { target: [0, 0, 1], yaw: 0, pitch: 30 * DEG, dist: 20, fov: 45 * DEG };
  const e = orbitEye(v);
  check(near(e[0], 0) && near(e[1], -20 * Math.cos(30 * DEG)) && near(e[2], 1 + 10), `broadcast eye behind the near baseline, got ${e}`);
  const cam = makeCamera(v, 800, 600);
  const c = cam.project([0, 0, 1]);
  check(near(c[0], 400) && near(c[1], 300) && near(c[2], 20), "the target projects to the centre at depth dist");
  check(cam.project([2, 0, 1])[0] > 400, "+x is to the right from behind the near baseline");
  check(cam.project([0, 5, 0])[1] < cam.project([0, -5, 0])[1], "the far court is higher on screen than the near court");
  check(cam.project([0, 0, 3])[1] < c[1], "up is up");
  const len = (a) => Math.hypot(...a);
  check(near(len(cam.right), 1) && near(len(cam.up), 1) && near(len(cam.fwd), 1), "orthonormal basis");
  check(near(cam.right[0] * cam.up[0] + cam.right[1] * cam.up[1] + cam.right[2] * cam.up[2], 0), "right ⟂ up");
  // Pinhole scale: 1 m sideways at the target depth = focal / dist pixels.
  const f = 300 / Math.tan(22.5 * DEG);
  check(near(cam.project([1, 0, 1])[0] - 400, f / 20, 1e-6), "focal length from the vertical fov");
  check(near(cam.scaleAt(20), f / 20), "scaleAt");
}
// --- side and top-down -------------------------------------------------------------
{
  const side = makeCamera({ target: [0, 0, 0], yaw: 90 * DEG, pitch: 0, dist: 20, fov: 50 * DEG }, 800, 600);
  check(near(side.eye[0], 20) && near(side.eye[1], 0), "yaw 90° puts the camera on the +x side");
  check(side.project([0, 5, 0])[0] > 400, "from the +x side, the far end (+y) is on the right");
  const top = makeCamera({ target: [0, 0, 0], yaw: 0, pitch: 90 * DEG, dist: 40, fov: 30 * DEG }, 600, 800);
  check(top.eye[2] > 39.9, "top-down camera is above");
  const p = top.project([0, 8, 0]), q = top.project([3, 0, 0]);
  check(p && p[1] < 400 && near(p[0], 300, 1e-3), "top-down: far end at the top of the screen");
  check(q && q[0] > 300 && near(q[1], 400, 1e-3), "top-down: +x to the right");
  check(clampPitch(2) === MAX_PITCH && clampPitch(-1) < 0, "pitch clamp");
}
// --- clipping ----------------------------------------------------------------------
{
  const cam = makeCamera({ target: [0, 0, 1], yaw: 0, pitch: 0, dist: 5, fov: 60 * DEG }, 800, 600);
  check(cam.project([0, -10, 1]) === null, "a point behind the camera does not project");
  const seg = projectSegment(cam, [0, -10, 1], [0, 5, 1]);
  check(seg && seg.every((s) => Number.isFinite(s[0]) && Number.isFinite(s[1]) && s[2] >= NEAR - 1e-9), "a segment crossing the camera plane is clipped to NEAR");
  check(projectSegment(cam, [0, -10, 1], [1, -12, 1]) === null, "a segment fully behind is dropped");
  const poly = projectPolygon(cam, [[-5, -10, 0], [5, -10, 0], [5, 10, 0], [-5, 10, 0]]);
  check(poly && poly.length >= 3 && poly.every((s) => Number.isFinite(s[0])), "the floor polygon is clipped, not dropped");
}
// --- the video camera preset -------------------------------------------------------
// A roll-free pinhole calibration built from an orbit view must give back that view, and our
// projection must equal geometry.js pxFromCourt3d (no lens distortion) to the micro-pixel.
function rvecOf(R) {
  const tr = R[0][0] + R[1][1] + R[2][2];
  const th = Math.acos(Math.max(-1, Math.min(1, (tr - 1) / 2)));
  const s = 2 * Math.sin(th);
  return [(R[2][1] - R[1][2]) / s * th, (R[0][2] - R[2][0]) / s * th, (R[1][0] - R[0][1]) / s * th];
}
{
  const W = 1920, H = 1080;
  const v = { target: [0.4, -1, 0.8], yaw: 12 * DEG, pitch: 24 * DEG, dist: 17, fov: 58 * DEG };
  const cam = makeCamera(v, W, H);
  // OpenCV camera axes: x right, y down, z forward.
  const R = [cam.right, cam.up.map((x) => -x), cam.fwd];
  const t = R.map((row) => -(row[0] * cam.eye[0] + row[1] * cam.eye[1] + row[2] * cam.eye[2]));
  const cal = { image_size: [W, H], camera: { rvec: rvecOf(R), tvec: t },
                distortion: { K: [[cam.focal, 0, W / 2], [0, cam.focal, H / 2], [0, 0, 1]], dist: [0, 0, 0, 0, 0] } };
  const back = viewFromCalibration(cal, rodrigues);
  check(back && near(back.yaw, v.yaw, 1e-6) && near(back.pitch, v.pitch, 1e-6) && near(back.fov, v.fov, 1e-6), "calibration -> orbit view recovers yaw, pitch, fov");
  const cam2 = makeCamera(back, W, H);
  check(cam2.eye.every((x, i) => near(x, cam.eye[i], 1e-6)), "same eye");
  let worst = 0;
  for (const p of [[0, 0, 0], [-5, -10, 0], [5, 10, 0], [3, 2, 2.5], [-4, 7, 0.9], [0, -6.95, 0]]) {
    const a = cam2.project(p), b = pxFromCourt3d(cal, p);
    worst = Math.max(worst, Math.hypot(a[0] - b[0], a[1] - b[1]));
  }
  check(worst < 1e-6, `pinhole projection equals pxFromCourt3d (worst ${worst.toExponential(2)} px)`);
  check(viewFromCalibration({ image_size: [W, H] }, rodrigues) === null, "no 3D camera -> no preset");
}
// The real calibration: the preset's eye is the calibrated camera centre.
{
  const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
  const fx = JSON.parse(readFileSync(path.join(root, "tests/geometry/fixture.json"), "utf8"));
  for (const [name, c] of Object.entries(fx.cases)) {
    const cal = c.calibration;
    if (!cal?.camera) continue;
    const v = viewFromCalibration(cal, rodrigues);
    const R = rodrigues(cal.camera.rvec), t = cal.camera.tvec;
    const C = [0, 1, 2].map((i) => -(R[0][i] * t[0] + R[1][i] * t[1] + R[2][i] * t[2]));
    const e = orbitEye(v);
    check(e.every((x, i) => near(x, C[i], 1e-6)), `${name}: video preset eye = camera centre`);
    // The court centre projects near where the real camera sees it (roll and lens ignored).
    const cam = makeCamera(v, cal.image_size[0], cal.image_size[1]);
    const a = cam.project([0, 0, 0]), b = pxFromCourt3d(cal, [0, 0, 0]);
    check(a && b && Math.hypot(a[0] - b[0], a[1] - b[1]) < 0.08 * cal.image_size[0], `${name}: court centre within 8% of the frame of the video's`);
  }
}
console.log(`camera3d: ${n - fails} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
