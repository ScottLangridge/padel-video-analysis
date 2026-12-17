// A small perspective camera for the Rally Replay (pure math, no DOM; tests/views/camera.mjs).
//
// World = court metres (SCHEMA §2): x across (+x = right seen from the video camera), y along
// (-y = near half), z up. The camera orbits a target point:
//   yaw   0 = behind the near baseline looking towards +y; positive turns the camera to +x
//   pitch elevation above the horizontal (radians), clamped to [MIN_PITCH, MAX_PITCH]
//   dist  metres from the target;  fov  vertical field of view (radians)
// Screen: x to the right, y down, origin top-left, in canvas pixels.

export const MIN_PITCH = -0.1;
export const MAX_PITCH = Math.PI / 2 - 1e-4;
export const NEAR = 0.2;

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = (a) => { const l = Math.hypot(a[0], a[1], a[2]); return l > 0 ? [a[0] / l, a[1] / l, a[2] / l] : [0, 0, 0]; };

export const clampPitch = (p) => Math.min(MAX_PITCH, Math.max(MIN_PITCH, p));

/** Eye position of an orbit view. */
export function orbitEye({ target, yaw, pitch, dist }) {
  const cp = Math.cos(pitch);
  return [target[0] + dist * cp * Math.sin(yaw), target[1] - dist * cp * Math.cos(yaw), target[2] + dist * Math.sin(pitch)];
}

/**
 * A camera for an orbit view and a viewport size.
 * Returns { eye, right, up, fwd, focal, width, height, toCam(p), project(p), projectCam(c), scaleAt(depth) }.
 * project(p) -> [sx, sy, depth] or null when p is closer than NEAR (or behind the camera).
 */
export function makeCamera(view, width, height) {
  const pitch = clampPitch(view.pitch);
  const eye = orbitEye({ ...view, pitch });
  const fwd = norm(sub(view.target, eye));
  let right = cross(fwd, [0, 0, 1]);
  // Straight down: the world-up cross product vanishes; take "right" from the yaw instead.
  right = Math.hypot(...right) < 1e-6 ? [Math.cos(view.yaw), Math.sin(view.yaw), 0] : norm(right);
  const up = cross(right, fwd);
  const focal = (height / 2) / Math.tan(view.fov / 2);
  const cx = width / 2, cy = height / 2;
  const toCam = (p) => { const d = sub(p, eye); return [dot(d, right), dot(d, up), dot(d, fwd)]; };
  const projectCam = (c) => (c[2] < NEAR ? null : [cx + (focal * c[0]) / c[2], cy - (focal * c[1]) / c[2], c[2]]);
  return {
    eye, right, up, fwd, focal, width, height, toCam, projectCam,
    project: (p) => projectCam(toCam(p)),
    /** Screen pixels per metre at a camera depth. */
    scaleAt: (depth) => focal / Math.max(NEAR, depth),
  };
}

/**
 * Clip a 3D segment to the camera's near plane and project it: [[sx, sy, d], [sx, sy, d]] or null
 * when it is entirely behind. Long court lines need this when the camera is inside the court.
 */
export function projectSegment(cam, a, b) {
  let ca = cam.toCam(a), cb = cam.toCam(b);
  if (ca[2] < NEAR && cb[2] < NEAR) return null;
  if (ca[2] < NEAR || cb[2] < NEAR) {
    const w = (NEAR - ca[2]) / (cb[2] - ca[2]);
    const m = [ca[0] + (cb[0] - ca[0]) * w, ca[1] + (cb[1] - ca[1]) * w, NEAR];
    if (ca[2] < NEAR) ca = m; else cb = m;
  }
  return [cam.projectCam(ca), cam.projectCam(cb)];
}

/** Project a closed 3D polygon, clipped to the near plane (Sutherland-Hodgman on one plane). */
export function projectPolygon(cam, pts) {
  const cs = pts.map(cam.toCam);
  const out = [];
  for (let i = 0; i < cs.length; i++) {
    const a = cs[i], b = cs[(i + 1) % cs.length];
    const ina = a[2] >= NEAR, inb = b[2] >= NEAR;
    if (ina) out.push(a);
    if (ina !== inb) {
      const w = (NEAR - a[2]) / (b[2] - a[2]);
      out.push([a[0] + (b[0] - a[0]) * w, a[1] + (b[1] - a[1]) * w, NEAR]);
    }
  }
  return out.length >= 3 ? out.map(cam.projectCam) : null;
}

/**
 * The orbit view that looks like the calibrated video camera (SCHEMA §3.2: court -> camera is
 * R(rvec)·X + tvec, K gives the focal length). Roll is dropped (an orbit camera keeps the horizon
 * level). null without a 3D camera.
 */
export function viewFromCalibration(cal, rodrigues) {
  const cam = cal?.camera, K = cal?.distortion?.K, size = cal?.image_size;
  if (!cam?.rvec || !cam?.tvec || !K || !size) return null;
  const R = rodrigues(cam.rvec), t = cam.tvec;
  // Camera centre C = -Rᵀ t; optical axis d = Rᵀ [0, 0, 1] (third row of R).
  const C = [0, 1, 2].map((i) => -(R[0][i] * t[0] + R[1][i] * t[1] + R[2][i] * t[2]));
  const d = norm([R[2][0], R[2][1], R[2][2]]);
  // Target: the point of the axis nearest the court centre at 1 m height.
  const s = Math.max(1, dot(sub([0, 0, 1], C), d));
  const target = [C[0] + d[0] * s, C[1] + d[1] * s, C[2] + d[2] * s];
  const pitch = Math.asin(Math.max(-1, Math.min(1, -d[2])));
  const yaw = Math.atan2(-d[0], d[1]);
  const fov = 2 * Math.atan((size[1] / 2) / K[1][1]);
  return { target, yaw, pitch, dist: s, fov };
}
