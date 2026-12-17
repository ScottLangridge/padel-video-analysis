"""The canonical lens-aware projection between image pixels and court metres (SCHEMA.md §3.2):
court_from_px, px_from_court, px_from_court3d, court_from_px_at_height, plus the lens model and
homography helpers. web/js/geometry.js is its port. Stdlib only."""

from __future__ import annotations

import math
import os
import sys
from typing import Optional

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from schema import ZONES  # noqa: E402

# ---------------------------------------------------------------------------
# Geometry (SCHEMA.md §3.2). The ONE Python implementation of the projection; web/js/geometry.js
# is its port and tests/geometry checks the two agree. pipeline/calibrate.py imports these.
#
# The lens functions use only arithmetic and comparisons, so they work elementwise on numpy
# arrays as well as on floats (calibrate.py passes arrays; the rest of the pipeline floats).
# ---------------------------------------------------------------------------

UNDISTORT_ITERS = 20       # Newton steps; converges to < 1e-12 px well inside the fold radius


def mat3_inv(m: list) -> list:
    """Inverse of a 3x3 matrix (row-major nested lists)."""
    (a, b, c), (d, e, f), (g, h, i) = m
    A, B, C = e * i - f * h, -(d * i - f * g), d * h - e * g
    det = a * A + b * B + c * C
    if abs(det) < 1e-12:
        raise ValueError("singular homography")
    inv = [[A, -(b * i - c * h), b * f - c * e],
           [B, a * i - c * g, -(a * f - c * d)],
           [C, -(a * h - b * g), a * e - b * d]]
    return [[v / det for v in row] for row in inv]


def apply_h(H: list, x, y) -> tuple:
    u = H[0][0] * x + H[0][1] * y + H[0][2]
    v = H[1][0] * x + H[1][1] * y + H[1][2]
    w = H[2][0] * x + H[2][1] * y + H[2][2]
    return (u / w, v / w)


def homography_from_points(src: list, dst: list) -> list:
    """DLT homography mapping 4+ src points [x,y] to dst points (least squares if >4).

    Solves the normal equations of the 8-unknown linear system with h33 = 1.
    """
    rows, rhs = [], []
    for (x, y), (u, v) in zip(src, dst):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); rhs.append(u)
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y]); rhs.append(v)
    # normal equations: (A^T A) h = A^T b
    n = 8
    ata = [[sum(r[i] * r[j] for r in rows) for j in range(n)] for i in range(n)]
    atb = [sum(r[i] * b for r, b in zip(rows, rhs)) for i in range(n)]
    # Gaussian elimination with partial pivoting
    M = [ata[i] + [atb[i]] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        M[col], M[piv] = M[piv], M[col]
        for r in range(n):
            if r != col:
                f = M[r][col] / M[col][col]
                M[r] = [a - f * b for a, b in zip(M[r], M[col])]
    h = [M[i][n] / M[i][i] for i in range(n)] + [1.0]
    return [h[0:3], h[3:6], h[6:9]]


# -- lens: OpenCV's 5-coefficient model [k1, k2, p1, p2, k3] on normalised coordinates --

def _pick(cond, a, b):
    """a where cond else b, for floats or numpy arrays (no numpy import needed)."""
    if isinstance(cond, bool):
        return a if cond else b
    c = cond * 1.0
    return c * a + (1 - c) * b


def lens_fold_radius(dist) -> float:
    """Normalised radius where the radial polynomial stops being monotone (d r_d / d r < 0.2),
    capped at 5. Beyond 0.95 of it the model is meaningless, so points there are left as they are."""
    k1, k2, k3 = dist[0], dist[1], dist[4]
    for i in range(2001):
        r = 5.0 * i / 2000
        if 1 + 3 * k1 * r ** 2 + 5 * k2 * r ** 4 + 7 * k3 * r ** 6 < 0.2:
            return r
    return 5.0


def distort_normalised(x, y, dist, fold_radius=None):
    """Ideal normalised image coordinates -> distorted normalised coordinates."""
    k1, k2, p1, p2, k3 = (list(dist) + [0.0] * 5)[:5]
    r2 = x * x + y * y
    rad = 1 + r2 * (k1 + r2 * (k2 + r2 * k3))
    xd = x * rad + 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
    yd = y * rad + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y
    lim = 0.95 * (fold_radius if fold_radius is not None else lens_fold_radius(dist))
    ok = r2 < lim * lim
    return _pick(ok, xd, x), _pick(ok, yd, y)


def undistort_normalised(xd, yd, dist, fold_radius=None):
    """Distorted normalised coordinates -> ideal ones (Newton's method on distort_normalised)."""
    k1, k2, p1, p2, k3 = (list(dist) + [0.0] * 5)[:5]
    fr = fold_radius if fold_radius is not None else lens_fold_radius(dist)
    x, y = xd, yd
    for _ in range(UNDISTORT_ITERS):
        r2 = x * x + y * y
        rad = 1 + r2 * (k1 + r2 * (k2 + r2 * k3))
        drad = k1 + r2 * (2 * k2 + 3 * k3 * r2)            # d rad / d r2
        fx = x * rad + 2 * p1 * x * y + p2 * (r2 + 2 * x * x) - xd
        fy = y * rad + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y - yd
        a = rad + 2 * x * x * drad + 2 * p1 * y + 6 * p2 * x
        b = 2 * x * y * drad + 2 * p1 * x + 2 * p2 * y
        d = rad + 2 * y * y * drad + 6 * p1 * y + 2 * p2 * x
        det = a * d - b * b
        x, y = x - (d * fx - b * fy) / det, y - (a * fy - b * fx) / det
    lim = 0.95 * fr
    ok = x * x + y * y < lim * lim       # outside: distort_normalised is the identity there
    return _pick(ok, x, xd), _pick(ok, y, yd)


def distort_px(u, v, K, dist, fold_radius=None) -> tuple:
    """Ideal (undistorted) pinhole px -> raw image px."""
    fx, fy, cx, cy = K[0][0], K[1][1], K[0][2], K[1][2]
    x, y = distort_normalised((u - cx) / fx, (v - cy) / fy, dist, fold_radius)
    return (x * fx + cx, y * fy + cy)


def undistort_px(u, v, K, dist, fold_radius=None) -> tuple:
    """Raw image px -> ideal (undistorted) pinhole px with the same K."""
    fx, fy, cx, cy = K[0][0], K[1][1], K[0][2], K[1][2]
    x, y = undistort_normalised((u - cx) / fx, (v - cy) / fy, dist, fold_radius)
    return (x * fx + cx, y * fy + cy)


def rodrigues(rvec) -> list:
    """Rotation vector -> 3x3 rotation matrix (as cv2.Rodrigues)."""
    rx, ry, rz = rvec
    th = math.sqrt(rx * rx + ry * ry + rz * rz)
    if th < 1e-12:
        return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    kx, ky, kz = rx / th, ry / th, rz / th
    c, s, C = math.cos(th), math.sin(th), 1 - math.cos(th)
    return [[c + kx * kx * C, kx * ky * C - kz * s, kx * kz * C + ky * s],
            [ky * kx * C + kz * s, c + ky * ky * C, ky * kz * C - kx * s],
            [kz * kx * C - ky * s, kz * ky * C + kx * s, c + kz * kz * C]]


# -- calibration-level helpers: the canonical px <-> court API --

def _cal(cal) -> dict:
    """A calibration dict, or a record with to_dict() (model.Calibration)."""
    return cal if isinstance(cal, dict) else cal.to_dict()


def _scale_px(px, from_size, to_size):
    if not from_size or list(from_size) == list(to_size):
        return (px[0], px[1])
    return (px[0] * to_size[0] / from_size[0], px[1] * to_size[1] / from_size[1])


def _lens(c: dict):
    d = c.get("distortion")
    return d if d and d.get("K") and d.get("dist") else None


def court_from_px(cal: dict, px, image_size=None) -> tuple:
    """Image pixel [u, v] -> court [x, y] metres on the ground plane (lens-aware).

    image_size: size of the image `px` refers to, if not the calibration's.
    """
    c = _cal(cal)
    u, v = _scale_px(px, image_size, c["image_size"])
    lens = _lens(c)
    if not lens:
        return apply_h(c["H_px_to_court"], u, v)
    u, v = undistort_px(u, v, lens["K"], lens["dist"], lens.get("fold_radius"))
    return apply_h(lens["H_undistorted_px_to_court"], u, v)


def px_from_court(cal: dict, court, image_size=None) -> tuple:
    """Court [x, y] metres (ground plane) -> image pixel [u, v] (lens-aware)."""
    c = _cal(cal)
    lens = _lens(c)
    if not lens:
        u, v = apply_h(c["H_court_to_px"], court[0], court[1])
    else:
        u, v = apply_h(lens["H_court_to_undistorted_px"], court[0], court[1])
        u, v = distort_px(u, v, lens["K"], lens["dist"], lens.get("fold_radius"))
    return _scale_px((u, v), c["image_size"], image_size) if image_size else (u, v)


def px_from_court3d(cal: dict, xyz, image_size=None) -> Optional[tuple]:
    """Court [x, y, z] metres (z up) -> image pixel [u, v] through the 3D camera and the lens.

    None if the calibration has no camera or the point is behind the camera. Without a camera
    a point on the ground (z = 0) falls back to px_from_court.
    """
    c = _cal(cal)
    cam, lens = c.get("camera"), _lens(c)
    if not (cam and lens):
        return px_from_court(c, xyz[:2], image_size) if (len(xyz) < 3 or not xyz[2]) else None
    R, t = rodrigues(cam["rvec"]), cam["tvec"]
    X = [R[i][0] * xyz[0] + R[i][1] * xyz[1] + R[i][2] * xyz[2] + t[i] for i in range(3)]
    if X[2] <= 1e-9:
        return None
    K = lens["K"]
    x, y = distort_normalised(X[0] / X[2], X[1] / X[2], lens["dist"], lens.get("fold_radius"))
    u, v = x * K[0][0] + K[0][2], y * K[1][1] + K[1][2]
    return _scale_px((u, v), c["image_size"], image_size) if image_size else (u, v)


def court_from_px_at_height(cal: dict, px, z: float, image_size=None) -> Optional[tuple]:
    """Image pixel [u, v] -> court [x, y] where the viewing ray meets the plane at height z (metres).

    Needs calibration.camera; without it only z = 0 works (court_from_px). None if the ray does not
    reach the plane in front of the camera.
    """
    c = _cal(cal)
    cam, lens = c.get("camera"), _lens(c)
    if not (cam and lens):
        return court_from_px(c, px, image_size) if not z else None
    u, v = _scale_px(px, image_size, c["image_size"])
    K = lens["K"]
    x, y = undistort_normalised((u - K[0][2]) / K[0][0], (v - K[1][2]) / K[1][1],
                                lens["dist"], lens.get("fold_radius"))
    R, t = rodrigues(cam["rvec"]), cam["tvec"]
    ray = [R[0][i] * x + R[1][i] * y + R[2][i] for i in range(3)]          # R^T [x, y, 1]
    C = [-(R[0][i] * t[0] + R[1][i] * t[1] + R[2][i] * t[2]) for i in range(3)]   # -R^T t
    if abs(ray[2]) < 1e-12:
        return None
    s = (z - C[2]) / ray[2]
    if s <= 0:
        return None
    return (C[0] + s * ray[0], C[1] + s * ray[1])


def depth_zone(y: float, zones=ZONES) -> str:
    """'net' | 'mid' | 'back' from distance to the net |y|."""
    d = abs(y)
    for name, upper in zones:
        if d < upper:
            return name
    return zones[-1][0]


def court_half(y: float) -> str:
    return "near" if y < 0 else "far"


def hitter_left_right(x: float, hitter_side: str) -> str:
    """'left' | 'right' of a court x as seen by a hitter on `hitter_side`, facing the opponent.
    A near-side hitter's left is -x; a far-side hitter's left is +x."""
    return "left" if (x < 0) == (hitter_side == "near") else "right"


def out_side(x_wall: float, hitter_side: str) -> str:
    """Error outcome for a ball whose first contact after the net was a side wall at court x."""
    return "out_" + hitter_left_right(x_wall, hitter_side)
