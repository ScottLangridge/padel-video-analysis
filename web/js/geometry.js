// Projection between image pixels and court metres (SCHEMA.md §3.2).
//
// This is the JS port of the geometry section of pipeline/model.py, which is the reference.
// tests/geometry/run.mjs checks both give the same pixels (fixture written by
// tests/geometry/make_fixture.py). Keep the two in step: same lens model, same Newton
// iteration count, same fold-radius rule.
//
// All functions take a schema `calibration` object. Pixels are source-video pixels
// (calibration.image_size) unless an imageSize is given.

export const UNDISTORT_ITERS = 20;

export function applyH(H, x, y) {
  const w = H[2][0] * x + H[2][1] * y + H[2][2];
  return [(H[0][0] * x + H[0][1] * y + H[0][2]) / w, (H[1][0] * x + H[1][1] * y + H[1][2]) / w];
}

/** DLT homography mapping 4+ src points [x, y] to dst points (least squares if > 4): normal
 *  equations of the 8-unknown system with h33 = 1 (port of model.py homography_from_points). */
export function homographyFromPoints(src, dst) {
  const rows = [], rhs = [];
  src.forEach(([x, y], i) => {
    const [u, v] = dst[i];
    rows.push([x, y, 1, 0, 0, 0, -u * x, -u * y]); rhs.push(u);
    rows.push([0, 0, 0, x, y, 1, -v * x, -v * y]); rhs.push(v);
  });
  const n = 8;
  const M = Array.from({ length: n }, (_, i) => [
    ...Array.from({ length: n }, (_, j) => rows.reduce((a, r) => a + r[i] * r[j], 0)),
    rows.reduce((a, r, k) => a + r[i] * rhs[k], 0)]);
  for (let col = 0; col < n; col++) {
    let piv = col;
    for (let r = col + 1; r < n; r++) if (Math.abs(M[r][col]) > Math.abs(M[piv][col])) piv = r;
    [M[col], M[piv]] = [M[piv], M[col]];
    for (let r = 0; r < n; r++) {
      if (r === col) continue;
      const f = M[r][col] / M[col][col];
      M[r] = M[r].map((a, k) => a - f * M[col][k]);
    }
  }
  const h = [...Array.from({ length: n }, (_, i) => M[i][n] / M[i][i]), 1];
  return [h.slice(0, 3), h.slice(3, 6), h.slice(6, 9)];
}

/** Normalised radius where the radial polynomial stops being monotone (capped at 5). */
export function lensFoldRadius(dist) {
  const [k1, k2, , , k3] = dist;
  for (let i = 0; i <= 2000; i++) {
    const r = 5.0 * i / 2000;
    if (1 + 3 * k1 * r ** 2 + 5 * k2 * r ** 4 + 7 * k3 * r ** 6 < 0.2) return r;
  }
  return 5.0;
}

const coeffs = (dist) => { const d = [...dist, 0, 0, 0, 0, 0]; return d.slice(0, 5); };

/** Ideal normalised coordinates -> distorted normalised coordinates (OpenCV [k1,k2,p1,p2,k3]). */
export function distortNormalised(x, y, dist, foldRadius = null) {
  const [k1, k2, p1, p2, k3] = coeffs(dist);
  const r2 = x * x + y * y;
  const lim = 0.95 * (foldRadius ?? lensFoldRadius(dist));
  if (!(r2 < lim * lim)) return [x, y];
  const rad = 1 + r2 * (k1 + r2 * (k2 + r2 * k3));
  return [x * rad + 2 * p1 * x * y + p2 * (r2 + 2 * x * x),
          y * rad + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y];
}

/** Distorted normalised coordinates -> ideal ones (Newton's method). */
export function undistortNormalised(xd, yd, dist, foldRadius = null) {
  const [k1, k2, p1, p2, k3] = coeffs(dist);
  const fr = foldRadius ?? lensFoldRadius(dist);
  let x = xd, y = yd;
  for (let i = 0; i < UNDISTORT_ITERS; i++) {
    const r2 = x * x + y * y;
    const rad = 1 + r2 * (k1 + r2 * (k2 + r2 * k3));
    const drad = k1 + r2 * (2 * k2 + 3 * k3 * r2);
    const fx = x * rad + 2 * p1 * x * y + p2 * (r2 + 2 * x * x) - xd;
    const fy = y * rad + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y - yd;
    const a = rad + 2 * x * x * drad + 2 * p1 * y + 6 * p2 * x;
    const b = 2 * x * y * drad + 2 * p1 * x + 2 * p2 * y;
    const d = rad + 2 * y * y * drad + 6 * p1 * y + 2 * p2 * x;
    const det = a * d - b * b;
    [x, y] = [x - (d * fx - b * fy) / det, y - (a * fy - b * fx) / det];
  }
  const lim = 0.95 * fr;
  return x * x + y * y < lim * lim ? [x, y] : [xd, yd];
}

export function distortPx(u, v, K, dist, foldRadius = null) {
  const [x, y] = distortNormalised((u - K[0][2]) / K[0][0], (v - K[1][2]) / K[1][1], dist, foldRadius);
  return [x * K[0][0] + K[0][2], y * K[1][1] + K[1][2]];
}

export function undistortPx(u, v, K, dist, foldRadius = null) {
  const [x, y] = undistortNormalised((u - K[0][2]) / K[0][0], (v - K[1][2]) / K[1][1], dist, foldRadius);
  return [x * K[0][0] + K[0][2], y * K[1][1] + K[1][2]];
}

/** Rotation vector -> 3x3 matrix (as cv2.Rodrigues). */
export function rodrigues([rx, ry, rz]) {
  const th = Math.hypot(rx, ry, rz);
  if (th < 1e-12) return [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
  const kx = rx / th, ky = ry / th, kz = rz / th, c = Math.cos(th), s = Math.sin(th), C = 1 - c;
  return [[c + kx * kx * C, kx * ky * C - kz * s, kx * kz * C + ky * s],
          [ky * kx * C + kz * s, c + ky * ky * C, ky * kz * C - kx * s],
          [kz * kx * C - ky * s, kz * ky * C + kx * s, c + kz * kz * C]];
}

const lensOf = (cal) => (cal?.distortion?.K && cal.distortion.dist ? cal.distortion : null);
const scale = ([u, v], from, to) => (!from || (from[0] === to[0] && from[1] === to[1]) ? [u, v]
  : [u * to[0] / from[0], v * to[1] / from[1]]);

/** Image px [u, v] -> court [x, y] on the ground (lens-aware). null without a calibration. */
export function courtFromPx(cal, px, imageSize = null) {
  if (!cal) return null;
  let [u, v] = scale(px, imageSize, cal.image_size);
  const lens = lensOf(cal);
  if (!lens) return applyH(cal.H_px_to_court, u, v);
  [u, v] = undistortPx(u, v, lens.K, lens.dist, lens.fold_radius);
  return applyH(lens.H_undistorted_px_to_court, u, v);
}

/** Court [x, y] on the ground -> image px [u, v] (lens-aware). */
export function pxFromCourt(cal, [x, y], imageSize = null) {
  if (!cal) return null;
  const lens = lensOf(cal);
  let p;
  if (!lens) p = applyH(cal.H_court_to_px, x, y);
  else {
    const [u, v] = applyH(lens.H_court_to_undistorted_px, x, y);
    p = distortPx(u, v, lens.K, lens.dist, lens.fold_radius);
  }
  return imageSize ? scale(p, cal.image_size, imageSize) : p;
}

/** Court [x, y, z] (z up, metres) -> image px through the 3D camera, or null (no camera, behind it). */
export function pxFromCourt3d(cal, [x, y, z = 0], imageSize = null) {
  if (!cal) return null;
  const lens = lensOf(cal), cam = cal.camera;
  if (!(lens && cam)) return z ? null : pxFromCourt(cal, [x, y], imageSize);
  const R = rodrigues(cam.rvec), t = cam.tvec;
  const X = [0, 1, 2].map((i) => R[i][0] * x + R[i][1] * y + R[i][2] * z + t[i]);
  if (X[2] <= 1e-9) return null;
  const [xn, yn] = distortNormalised(X[0] / X[2], X[1] / X[2], lens.dist, lens.fold_radius);
  const p = [xn * lens.K[0][0] + lens.K[0][2], yn * lens.K[1][1] + lens.K[1][2]];
  return imageSize ? scale(p, cal.image_size, imageSize) : p;
}

/** Image px -> court [x, y] where the viewing ray meets the plane at height z, or null. */
export function courtFromPxAtHeight(cal, px, z, imageSize = null) {
  if (!cal) return null;
  const lens = lensOf(cal), cam = cal.camera;
  if (!(lens && cam)) return z ? null : courtFromPx(cal, px, imageSize);
  const [u, v] = scale(px, imageSize, cal.image_size);
  const K = lens.K;
  const [x, y] = undistortNormalised((u - K[0][2]) / K[0][0], (v - K[1][2]) / K[1][1], lens.dist, lens.fold_radius);
  const R = rodrigues(cam.rvec), t = cam.tvec;
  const ray = [0, 1, 2].map((i) => R[0][i] * x + R[1][i] * y + R[2][i]);
  const C = [0, 1, 2].map((i) => -(R[0][i] * t[0] + R[1][i] * t[1] + R[2][i] * t[2]));
  if (Math.abs(ray[2]) < 1e-12) return null;
  const s = (z - C[2]) / ray[2];
  return s > 0 ? [C[0] + s * ray[0], C[1] + s * ray[1]] : null;
}
