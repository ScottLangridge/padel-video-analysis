#!/usr/bin/env python3
"""Court calibration for a fixed padel camera (stage `calibrate`).

Semi-automatic. A human (or Claude, from zoomed stills) places a rough guide segment on each
visible court line in `data/<match>/calibration_guides.json`. This script then:

  1. builds a player-free background: the per-pixel median of frames sampled across the match;
  2. refines every guide line: perpendicular intensity profiles within `band` px of the guide,
     sub-pixel peak (painted white lines, dark net cable) or strongest saturation step
     (floor / wall boundary), then a RANSAC + least-squares line fit;
  3. intersects the refined lines to get landmarks with known court coordinates;
  4. fits the ground homography (cv2.findHomography, least squares over all landmarks) in
     SOURCE pixels, and reports the reprojection error per landmark;
  5. fits a lens model (radial k1, k2, k3; plumb-line: the court lines must be straight) and a
     pinhole camera (f, principal point, pose) to the ground landmarks plus the net tape top
     (0.88-0.92 m), alternating the two -> 3x4 projection matrix for 3D points (ball height);
  6. builds court mask polygons (floor + margin; floor + walls up to a height);
  7. re-fits the lines on individual frames across the match to measure camera drift;
  8. draws overlays to work/calib_check/ for visual verification.

Outputs
  data/<match>/calibration.json   (schema §3.2 `calibration` object + extras under `ext`)
  work/<match>/calibration.json   (identical copy, the pipeline cache location)
  work/calib_check/*.jpg          (overlays)

Usage
  python pipeline/calibrate.py [--match court7_2026-12-16] [--video PATH] [--frames N]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from dataclasses import dataclass

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import model as M  # noqa: E402  (the canonical projection code: lens, homography, 3D camera)
import match_cli  # noqa: E402
import media  # noqa: E402  ffmpeg / ffprobe
import jsonio  # noqa: E402  atomic JSON writes
from schema import COURT  # noqa: E402

# str and abspath on purpose (not artefacts.ROOT, a resolved Path): calibrate builds and reports
# os.path strings from the unresolved location, as it always has.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = "1.0"

# Court geometry (metres, docs/SCHEMA.md §2; schema.COURT is the one source)
HW, HL, SL = COURT["half_width"], COURT["half_length"], COURT["service_line"]
NET_H_CENTRE, NET_H_POST = COURT["net_height_centre"], COURT["net_height_post"]
# Lens / pose alternation (fit_camera): at most this many rounds, stop when K moves less than this
LENS_POSE_ROUNDS = 4
K_CONVERGED_PX = 0.5
# Standard court landmarks (names as in calibration_guides.json), for the not_visible report
COURT_LANDMARKS = {f"{end}_{side}_corner": (sx * HW, sy * HL) for end, sy in (("near", -1), ("far", 1))
                   for side, sx in (("left", -1), ("right", 1))}


# ---------------------------------------------------------------------------
# Frames
# ---------------------------------------------------------------------------

def grab_frame(video: str, t: float) -> np.ndarray:
    """One full-resolution BGR frame at time t (s), via ffmpeg (fast input seek)."""
    raw = media.grab_frame_raw(video, t, log_flag="-loglevel")
    w, h = media.probe_size(video)
    return np.frombuffer(raw, np.uint8)[: w * h * 3].reshape(h, w, 3).copy()


def video_duration(video: str) -> float:
    return media.probe_duration(video, of="csv=p=0")


# ---------------------------------------------------------------------------
# Line refinement
# ---------------------------------------------------------------------------

def _signal(img: np.ndarray, kind: str) -> np.ndarray:
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.float32)
    s, v = hsv[..., 1], hsv[..., 2]
    if kind == "white":      # bright and unsaturated
        sig = v - s
    elif kind == "dark":     # dark cable on a blue floor
        sig = 255.0 - v
    elif kind == "edge":     # bright blue floor vs the dark navy base strip of the walls
        sig = v
    else:
        raise ValueError(kind)
    return cv2.GaussianBlur(sig, (5, 5), 1.2)


def _profile_peak(prof: np.ndarray, kind: str) -> float | None:
    if kind == "edge":
        g = np.abs(np.gradient(prof))
        i = int(np.argmax(g))
        if g[i] < 12:            # no clear step
            return None
        arr = g
    else:
        i = int(np.argmax(prof))
        if prof[i] - np.median(prof) < (8 if kind == "dark" else 25):
            return None
        arr = prof
    if 0 < i < len(arr) - 1:     # parabolic sub-pixel refinement
        a, b, c = arr[i - 1], arr[i], arr[i + 1]
        den = a - 2 * b + c
        if den != 0:
            return i + 0.5 * (a - c) / den
    return float(i)


def refine_line(img: np.ndarray, spec: dict, sig_cache: dict, step: float = 3.0):
    """Refine one guide segment. Returns (point_on_line, unit_direction, inliers, samples)."""
    kind, band = spec["kind"], float(spec.get("band", 10))
    if kind not in sig_cache:
        sig_cache[kind] = _signal(img, kind)
    sig = sig_cache[kind]
    p0, p1 = np.array(spec["p0"], float), np.array(spec["p1"], float)
    d = p1 - p0
    L = np.linalg.norm(d)
    d /= L
    n = np.array([-d[1], d[0]])
    offs = np.arange(-band, band + 0.5, 0.5)
    pts = []
    for s in np.arange(0, L, step):
        c = p0 + d * s
        xy = c[None, :] + offs[:, None] * n[None, :]
        prof = cv2.remap(sig, xy[:, 0].astype(np.float32)[None, :],
                         xy[:, 1].astype(np.float32)[None, :], cv2.INTER_LINEAR)[0]
        k = _profile_peak(prof, kind)
        if k is None or k < 2 or k > len(offs) - 3:
            continue
        pts.append(c + n * (-band + 0.5 * k))
    pts = np.array(pts)
    if len(pts) < 8:
        raise RuntimeError(f"line refinement failed ({len(pts)} samples)")
    c, direction, best = fit_line_ransac(pts)
    return c, direction, best, pts


def fit_line_ransac(pts: np.ndarray, tol: float = 1.5, iters: int = 300):
    """RANSAC line, then total least squares on the inliers. Returns (centroid, unit dir, mask)."""
    rng = np.random.default_rng(0)
    best = None
    for _ in range(iters):
        i, j = rng.choice(len(pts), 2, replace=False)
        dd = pts[j] - pts[i]
        if np.linalg.norm(dd) < 20:
            continue
        nn = np.array([-dd[1], dd[0]]) / np.linalg.norm(dd)
        inl = np.abs((pts - pts[i]) @ nn) < tol
        if best is None or inl.sum() > best.sum():
            best = inl
    inl_pts = pts[best]
    c = inl_pts.mean(0)
    _, _, vt = np.linalg.svd(inl_pts - c)
    return c, vt[0], best


def intersect(l1, l2) -> np.ndarray:
    (c1, d1), (c2, d2) = l1, l2
    A = np.array([d1, -d2]).T
    s = np.linalg.solve(A, c2 - c1)
    return c1 + s[0] * d1


def straightness(pts: np.ndarray, c, d) -> float:
    """Max deviation (px) of a quadratic fit from the straight line: a lens-distortion hint."""
    n = np.array([-d[1], d[0]])
    s, e = (pts - c) @ d, (pts - c) @ n
    if len(s) < 10:
        return float("nan")
    q = np.polyfit(s, e, 2)
    ss = np.linspace(s.min(), s.max(), 50)
    lin = np.polyfit(s, e, 1)
    return float(np.max(np.abs(np.polyval(q, ss) - np.polyval(lin, ss))))


def detect_landmarks(img: np.ndarray, guides: dict):
    cache = {}
    lines, info, samples = {}, {}, {}
    for name, spec in guides["lines"].items():
        c, d, inl, pts = refine_line(img, spec, cache)
        lines[name] = (c, d)
        n = np.array([-d[1], d[0]])
        # loose set: keeps a lens-curved tail of the line, drops occluders and clutter
        samples[name] = pts[np.abs((pts - c) @ n) < 25]
        info[name] = {"samples": int(len(pts)), "inliers": int(inl.sum()),
                      "bow_px": round(straightness(pts[inl], c, d), 2)}
    lm = landmarks_from_lines(lines, guides)
    return lm, lines, info, samples


def landmarks_from_lines(lines: dict, guides: dict) -> dict:
    return {name: intersect(lines[spec["lines"][0]], lines[spec["lines"][1]])
            for name, spec in guides["landmarks"].items()}


# ---------------------------------------------------------------------------
# Lens distortion (plumb-line: court lines must be straight)
# ---------------------------------------------------------------------------

def undistort_px(pts, K, dist):
    """Raw px (N x 2) -> ideal pinhole px (same K). The lens model itself lives in pipeline/model.py."""
    pts = np.asarray(pts, np.float64).reshape(-1, 2)
    u, v = M.undistort_px(pts[:, 0], pts[:, 1], K, dist)
    return np.c_[u, v]


def distort_px(pts, K, dist):
    """Ideal pinhole px (N x 2) -> raw px. The lens model itself lives in pipeline/model.py."""
    pts = np.asarray(pts, np.float64).reshape(-1, 2)
    u, v = M.distort_px(pts[:, 0], pts[:, 1], K, dist)
    return np.c_[u, v]


def fit_lens(samples: dict, K: np.ndarray):
    """Radial k1, k2, k3 (centre fixed at K's principal point) that make every sampled line straight.
    Returns (dist[5], {line: residual stats px after undistortion})."""
    from scipy.optimize import least_squares

    def resid(p):
        dist = np.array([p[0], p[1], 0, 0, p[2]])
        out = []
        for pts in samples.values():
            q = undistort_px(pts, K, dist)
            c = q.mean(0)
            _, _, vt = np.linalg.svd(q - c)
            out.append((q - c) @ vt[1])
        return np.concatenate(out)

    sol = least_squares(resid, [0.0, 0.0, 0.0], loss="soft_l1", f_scale=1.5)
    dist = np.array([sol.x[0], sol.x[1], 0, 0, sol.x[2]])
    r, i, stats = resid(sol.x), 0, {}
    r0 = resid([0, 0, 0])
    for name, pts in samples.items():
        a, b = np.abs(r[i:i + len(pts)]), np.abs(r0[i:i + len(pts)])
        stats[name] = {"median_px": round(float(np.median(a)), 2), "p90_px": round(float(np.percentile(a, 90)), 2),
                       "p90_px_without_lens_model": round(float(np.percentile(b, 90)), 2)}
        i += len(pts)
    return dist, stats


def lines_undistorted(samples: dict, K, dist) -> dict:
    out = {}
    for name, pts in samples.items():
        c, d, _ = fit_line_ransac(undistort_px(pts, K, dist), tol=1.5)
        out[name] = (c, d)
    return out


# ---------------------------------------------------------------------------
# Homography, intrinsics, pose
# ---------------------------------------------------------------------------

def fit_homography(lm: dict, guides: dict):
    names = list(lm)
    px = np.array([lm[k] for k in names], np.float64)
    court = np.array([guides["landmarks"][k]["court"] for k in names], np.float64)
    H_c2p, _ = cv2.findHomography(court, px, 0)       # least squares over all points
    H_c2p /= H_c2p[2, 2]
    H_p2c = np.linalg.inv(H_c2p)
    H_p2c /= H_p2c[2, 2]
    proj = cv2.perspectiveTransform(court[None], H_c2p)[0]
    err = np.linalg.norm(proj - px, axis=1)
    back = cv2.perspectiveTransform(px[None], H_p2c)[0]
    err_m = np.linalg.norm(back - court, axis=1)
    return H_p2c, H_c2p, names, px, court, err, err_m


def focal_from_homography(H: np.ndarray, size) -> float:
    """Focal length (px) from a plane homography, assuming square pixels, zero skew and the
    principal point at the image centre (Zhang's constraints, least squares over both)."""
    cx, cy = size[0] / 2, size[1] / 2
    T = np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1]], float)
    h = T @ H
    h1, h2 = h[:, 0], h[:, 1]
    # with K = diag(f, f, 1): w = diag(1/f^2, 1/f^2, 1); constraints h1' w h2 = 0, h1' w h1 = h2' w h2
    a1 = h1[0] * h2[0] + h1[1] * h2[1]; b1 = h1[2] * h2[2]
    a2 = (h1[0] ** 2 + h1[1] ** 2) - (h2[0] ** 2 + h2[1] ** 2); b2 = h1[2] ** 2 - h2[2] ** 2
    # a/f^2 + b = 0  ->  x = 1/f^2 = -(a1 b1 + a2 b2) / (a1^2 + a2^2)
    x = -(a1 * b1 + a2 * b2) / (a1 ** 2 + a2 ** 2)
    return float(1 / np.sqrt(x)) if x > 0 else float("nan")


def camera_pose(px, court, f, size):
    K = np.array([[f, 0, size[0] / 2], [0, f, size[1] / 2], [0, 0, 1]], float)
    obj = np.c_[court, np.zeros(len(court))].astype(np.float64)
    ok, rvec, tvec = cv2.solvePnP(obj, px.astype(np.float64), K, None, flags=cv2.SOLVEPNP_ITERATIVE)
    if not ok:
        return None
    rvec, tvec = cv2.solvePnPRefineLM(obj, px.astype(np.float64), K, None, rvec, tvec)
    R, _ = cv2.Rodrigues(rvec)
    P = K @ np.c_[R, tvec]
    C = (-R.T @ tvec).ravel()
    proj, _ = cv2.projectPoints(obj, rvec, tvec, K, None)
    err = np.linalg.norm(proj[:, 0] - px, axis=1)
    # camera looks along R's third row; tilt below horizontal
    fwd = R[2]
    tilt = float(np.degrees(np.arcsin(-fwd[2])))
    return {"K": K, "R": R, "rvec": rvec, "tvec": tvec, "P": P, "C": C, "err": err, "tilt_deg": tilt}


def project3d(P: np.ndarray, pts3: np.ndarray) -> np.ndarray:
    X = np.c_[pts3, np.ones(len(pts3))]
    u = (P @ X.T).T
    return u[:, :2] / u[:, 2:3]


# ---------------------------------------------------------------------------
# Camera model: court (x, y, z) -> raw image px
# ---------------------------------------------------------------------------

class CameraModel:
    """Pinhole + radial distortion. P maps court metres to IDEAL (undistorted) px; raw px add the
    lens distortion. Points far outside the frame are left undistorted (the polynomial folds there)."""

    def __init__(self, P, K, dist, size):
        self.P, self.K, self.dist, self.size = P, K, dist, size
        self.r_fold = M.lens_fold_radius(dist)   # normalised radius where the lens stops being monotone

    def ideal(self, pts3):
        return project3d(self.P, np.asarray(pts3, float))

    def depth(self, pts3):
        X = np.c_[np.asarray(pts3, float), np.ones(len(pts3))]
        return (self.P @ X.T)[2]

    def raw(self, pts3, return_valid=False):
        u = self.ideal(pts3)
        nrm = (u - self.K[:2, 2]) / self.K[0, 0]
        ok = (np.hypot(nrm[:, 0], nrm[:, 1]) < 0.95 * self.r_fold) & (self.depth(pts3) > 0)
        out = u.copy()
        if ok.any():
            out[ok] = distort_px(u[ok], self.K, self.dist)
        return (out, ok) if return_valid else out

    def raw_ground(self, pts2, return_valid=False):
        pts2 = np.asarray(pts2, float)
        return self.raw(np.c_[pts2, np.zeros(len(pts2))], return_valid)


# ---------------------------------------------------------------------------
# Masks and drawing
# ---------------------------------------------------------------------------

def clamp_poly(poly: np.ndarray, size) -> list:
    w, h = size
    p = np.asarray(poly, float).copy()
    p[:, 0] = np.clip(p[:, 0], 0, w - 1)
    p[:, 1] = np.clip(p[:, 1], 0, h - 1)
    keep = [0] + [i for i in range(1, len(p)) if np.linalg.norm(p[i] - p[i - 1]) > 0.5]
    p = p[keep]
    return [[round(float(x), 1), round(float(y), 1)] for x, y in p]


def rect_outline(m: float, y_min: float = None):
    y0 = -HL - m if y_min is None else y_min
    xs = np.linspace(-HW - m, HW + m, 21)
    ys = np.linspace(y0, HL + m, 41)
    return np.array([(x, y0) for x in xs] + [(HW + m, y) for y in ys] +
                    [(x, HL + m) for x in xs[::-1]] + [(-HW - m, y) for y in ys[::-1]], float)


def camera_centre(cam: CameraModel) -> np.ndarray:
    """Camera position in court metres (null space of P)."""
    return -np.linalg.solve(cam.P[:, :3], cam.P[:, 3])


def _inside(uv: np.ndarray, ok: np.ndarray, size) -> np.ndarray:
    return ok & (uv[:, 0] >= 0) & (uv[:, 0] < size[0]) & (uv[:, 1] >= 0) & (uv[:, 1] < size[1])


def mask_geometry(cam: CameraModel, size, margin=0.3, wall_h=2.0) -> dict:
    """Where the court leaves the frame, from the camera and the frame edges:
    floor_y_min: the floor outline's near edge. If the near baseline (+ margin) is in view, that;
                 otherwise halfway between the first visible ground row (x = 0) and the camera,
                 i.e. below the frame but in front of the camera, so clamping runs the outline
                 along the frame edge (here: frame bottom at y ~ -9.0, camera at -9.7 -> -9.35).
    wall_y_min:  the nearest y from which both side walls (0..wall_h) are inside the frame width;
                 nearer than that they leave the frame (here ~ -7)."""
    c = camera_centre(cam)
    ys = np.linspace(-HL - margin, HL + margin, 413)
    ground = np.c_[np.zeros_like(ys), ys]
    uv, ok = cam.raw_ground(ground, return_valid=True)
    vis = _inside(uv, ok, size) & (ys > c[1])
    y_vis = float(ys[vis][0]) if vis.any() else -HL - margin
    floor_y_min = -HL - margin if y_vis <= -HL - margin + 1e-9 else max((y_vis + c[1]) / 2, c[1] + 0.1)
    wall_y_min = HL
    for y in ys:
        pts = np.array([(sx * (HW + margin), y, z) for sx in (-1, 1) for z in (0.0, wall_h)])
        u, okw = cam.raw(pts, return_valid=True)
        if okw.all() and (u[:, 0] >= 0).all() and (u[:, 0] < size[0]).all():
            wall_y_min = float(y)
            break
    return {"floor_y_min": round(float(floor_y_min), 2), "first_visible_ground_y": round(y_vis, 2),
            "camera_y": round(float(c[1]), 2), "wall_y_min": round(wall_y_min, 2)}


def court_masks(cam: CameraModel, size, margin=0.3, wall_h=2.0, geo: dict | None = None):
    """floor: the court floor + `margin` m, through the full lens model, clamped to the frame.
    volume: convex hull of that floor and the walls up to `wall_h` m for y >= wall_y_min (nearer
    than that the side walls leave the frame). Rejects players and balls on the neighbouring courts
    seen through the side walls while keeping a lobbed ball against the far glass. Where the court
    leaves the frame comes from mask_geometry."""
    geo = geo or mask_geometry(cam, size, margin, wall_h)
    wall_y_min = geo["wall_y_min"]
    floor = cam.raw_ground(rect_outline(margin, y_min=geo["floor_y_min"]))
    out = {"floor": clamp_poly(floor, size)}
    ys = np.linspace(wall_y_min, HL + margin, 30)
    xs = np.linspace(-HW - margin, HW + margin, 21)
    walls = [(sx * (HW + margin), y, z) for sx in (-1, 1) for y in ys for z in (0, wall_h)]
    walls += [(x, HL + margin, z) for x in xs for z in (0, 3.0)]     # far back glass is 3 m
    walls = np.array(walls, float)
    pts = np.r_[np.clip(floor, -5000, 5000), cam.raw(walls)]
    hull = cv2.convexHull(pts.astype(np.float32))[:, 0]
    out["volume"] = clamp_poly(hull, size)
    return out


def court_lines_m():
    """Court line polylines (metres) for drawing."""
    return {
        "outline": [(-HW, -HL), (HW, -HL), (HW, HL), (-HW, HL), (-HW, -HL)],
        "far_service": [(-HW, SL), (HW, SL)],
        "near_service": [(-HW, -SL), (HW, -SL)],
        "centre": [(0, -SL), (0, SL)],
        "net_base": [(-HW, 0), (HW, 0)],
    }


def _poly(img, uv, col, closed=False, th=1):
    uv = np.asarray(uv)
    ok = np.all(np.abs(uv) < 1e5, axis=1)
    cv2.polylines(img, [np.round(uv[ok]).astype(np.int32)], closed, col, th, cv2.LINE_AA)


def draw_overlay(img, H_c2p, cam, lm_detected, lm_court, masks, label):
    """Red: raw-px homography (the schema H). Green: full camera model (lens + pose).
    Yellow: net tape and posts in 3D. Magenta: far back glass to 3 m. Cyan circles: landmarks
    detected on this image; red crosses: landmarks through H."""
    out = img.copy()
    for pl in court_lines_m().values():
        pts = np.array(pl, float)
        dense = np.concatenate([np.linspace(pts[i], pts[i + 1], 80) for i in range(len(pts) - 1)])
        _poly(out, cv2.perspectiveTransform(dense[None], H_c2p)[0], (0, 0, 255))
        if cam is not None:
            _poly(out, cam.raw_ground(dense), (0, 255, 0))
    if cam is not None:
        xs = np.linspace(-HW, HW, 41)
        zt = NET_H_CENTRE + (NET_H_POST - NET_H_CENTRE) * (xs / HW) ** 2
        _poly(out, cam.raw(np.c_[xs, np.zeros_like(xs), zt]), (0, 255, 255))
        for x in (-HW, HW):
            _poly(out, cam.raw(np.array([[x, 0, 0], [x, 0, NET_H_POST]])), (0, 255, 255))
        g = np.array([[-HW, HL, 0], [-HW, HL, 3], [HW, HL, 3], [HW, HL, 0]], float)
        _poly(out, cam.raw(np.concatenate([np.linspace(g[i], g[i + 1], 30) for i in range(3)])), (255, 0, 255))
    for key, col in (("floor", (255, 255, 0)), ("volume", (255, 160, 0))):
        if key in masks:
            _poly(out, masks[key], col, closed=True)
    for name, p in lm_detected.items():
        q = cv2.perspectiveTransform(np.array([[lm_court[name]]], float), H_c2p)[0, 0]
        cv2.circle(out, tuple(np.round(p).astype(int)), 7, (255, 255, 0), 1, cv2.LINE_AA)
        cv2.drawMarker(out, tuple(np.round(q).astype(int)), (0, 0, 255), cv2.MARKER_CROSS, 10, 1)
    cv2.putText(out, label, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)
    return out


def net_tape_height(x):
    """Net tape top height (m) across the court: 0.92 at the posts, 0.88 at the centre."""
    return NET_H_CENTRE + (NET_H_POST - NET_H_CENTRE) * (np.asarray(x, float) / HW) ** 2


def detect_net_tape(img, cam: CameraModel, search=15):
    """Top edge of the white net tape, column by column near the camera model's prediction (raw px)."""
    sig = _signal(img, "white")
    obs = []
    h, w = sig.shape[:2]
    for x in np.linspace(-4.6, 4.6, 47):
        if abs(x) < 0.4:
            continue                                   # centre strap and centre line
        (u, v), = cam.raw(np.array([[x, 0, net_tape_height(x)]]))
        ui = int(round(u))
        ys = np.arange(int(v) - search, int(v) + search + 1)
        if not (0 <= ui < w and ys[0] >= 0 and ys[-1] < h):
            continue                                   # tape point outside the frame
        g = np.diff(sig[ys, ui])                       # dark -> bright going down = top edge
        k = int(np.argmax(g))
        if g[k] >= 15:
            obs.append((ui, ys[k] + 0.5))
    return np.array(obs, float)


def refine_camera(px_u, court, tape_u, K, rvec, tvec, fix_K=False):
    """Least squares over f, cx, cy (unless fix_K) and the pose: the ground landmarks (both
    coordinates) plus the net tape (vertical distance to the predicted tape curve) in undistorted px.
    The tape is what separates f from the principal point; a plane alone cannot."""
    from scipy.optimize import least_squares
    ground = np.c_[court, np.zeros(len(court))]
    xs = np.linspace(-HW, HW, 201)
    tape3 = np.c_[xs, np.zeros_like(xs), net_tape_height(xs)]

    def unpack(p):
        if fix_K:
            return K, p[0:3], p[3:6]
        Kp = np.array([[p[0], 0, p[1]], [0, p[0], p[2]], [0, 0, 1]], float)
        return Kp, p[3:6], p[6:9]

    def resid(p):
        Kp, rv, tv = unpack(p)
        g, _ = cv2.projectPoints(ground, rv, tv, Kp, None)
        r1 = (g.reshape(-1, 2) - px_u).ravel()
        t, _ = cv2.projectPoints(tape3, rv, tv, Kp, None)
        t = t.reshape(-1, 2)
        o = np.argsort(t[:, 0])                        # np.interp needs rising u (mirrored cameras)
        r2 = np.interp(tape_u[:, 0], t[o, 0], t[o, 1]) - tape_u[:, 1]
        return np.r_[r1, r2]

    p0 = np.r_[rvec.ravel(), tvec.ravel()] if fix_K else np.r_[K[0, 0], K[0, 2], K[1, 2], rvec.ravel(), tvec.ravel()]
    xsc = np.r_[[] if fix_K else [10, 10, 10], [0.01] * 3, [0.1] * 3]
    sol = least_squares(resid, p0, x_scale=xsc)
    Kp, rv, tv = unpack(sol.x)
    r = resid(sol.x)
    n = 2 * len(px_u)
    stats = {"ground_rms_px": round(float(np.sqrt(np.mean(r[:n] ** 2))), 3),
             "net_tape_rms_px": round(float(np.sqrt(np.mean(r[n:] ** 2))), 3),
             "net_tape_points": int(len(tape_u))}
    return Kp, rv.reshape(3, 1), tv.reshape(3, 1), stats, r[:n].reshape(-1, 2)


def pose_dict(K, rvec, tvec):
    R, _ = cv2.Rodrigues(rvec)
    return {"K": K, "R": R, "rvec": rvec, "tvec": tvec, "P": K @ np.c_[R, tvec],
            "C": (-R.T @ tvec).ravel(), "tilt_deg": float(np.degrees(np.arcsin(-R[2, 2])))}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def r(v, n=3):
    return np.round(np.asarray(v, float), n).tolist()


def Kmat(f, size):
    return np.array([[f, 0, size[0] / 2], [0, f, size[1] / 2], [0, 0, 1]], float)


def median_background(video: str, dur: float, n_frames: int, size) -> tuple[np.ndarray, np.ndarray]:
    """Step 1: per-pixel median of n_frames frames spread over the match (players move, the court
    does not). Returns (background, frame times)."""
    times = np.linspace(60, dur - 60, n_frames)
    frames = [grab_frame(video, t) for t in times]
    if frames[0].shape[1::-1] != size:
        raise SystemExit("image_size in guides does not match the video")
    bg = np.median(np.stack(frames), axis=0).astype(np.uint8)
    return bg, times


@dataclass
class CameraFit:
    """Everything fit_camera fitted (steps 2-5) that the outputs report. Raw px unless `_u`
    (undistorted px); court metres for `court`."""
    lm: dict                    # landmark name -> raw px (detect_landmarks)
    line_info: dict             # guide line -> detection info
    H_p2c: np.ndarray           # raw-px floor homography (the schema H), px -> court
    H_c2p: np.ndarray           # ... court -> px
    names: list                 # landmark names used by the homography, in row order
    px: np.ndarray              # their raw px
    court: np.ndarray           # their court positions (m)
    err: np.ndarray             # homography residual per landmark (px)
    err_m: np.ndarray           # ... in metres on the court
    rms: float                  # RMS of err (px)
    K: np.ndarray               # intrinsics (final, principal point = lens centre)
    dist: object                # lens distortion coefficients (fit_lens)
    lens_stats: dict            # plumb-line residual stats per line
    Hu_p2c: np.ndarray          # homography of the undistorted landmarks, px -> court
    Hu_c2p: np.ndarray          # ... court -> px
    px_u: np.ndarray            # undistorted landmark px
    err_u: np.ndarray           # undistorted homography residual per landmark (px)
    cam_fit: object             # refine_camera fit report
    pose: dict                  # pose_dict(K, rvec, tvec) + per-point PnP error `err`
    f: float                    # focal length (px)
    cam: "CameraModel"          # the full camera (projection, raw ground points)


def fit_camera(bg: np.ndarray, guides: dict, size) -> CameraFit:
    """Steps 2-5 on the background: guide lines -> landmarks -> raw-px homography (the schema H),
    then the lens (plumb-line), intrinsics and pose, alternated (they are coupled):
    lens(K) -> undistorted landmarks -> net tape -> refine K + pose -> lens(K) ...
    Returns every fitted quantity the outputs report."""
    lm, lines, line_info, samples = detect_landmarks(bg, guides)
    H_p2c, H_c2p, names, px, court, err, err_m = fit_homography(lm, guides)
    rms = float(np.sqrt(np.mean(err ** 2)))

    f0 = focal_from_homography(H_c2p, size)
    K = Kmat(f0, size)
    rvec = tvec = None
    for it in range(LENS_POSE_ROUNDS):
        dist, lens_stats = fit_lens(samples, K)
        lm_u = landmarks_from_lines(lines_undistorted(samples, K, dist), guides)
        Hu_p2c, Hu_c2p, _, px_u, _, err_u, _ = fit_homography(lm_u, guides)
        if rvec is None:
            p = camera_pose(px_u, court, f0, size)
            rvec, tvec = p["rvec"], p["tvec"]
        cam = CameraModel(pose_dict(K, rvec, tvec)["P"], K, dist, size)
        tape_u = undistort_px(detect_net_tape(bg, cam), K, dist)
        K_new, rvec, tvec, cam_fit, _ = refine_camera(px_u, court, tape_u, K, rvec, tvec)
        moved = np.abs(K_new - K).max()
        K = K_new
        if moved < K_CONVERGED_PX:
            break
    # final: lens centre = pinhole principal point, so cv2.projectPoints(X, rvec, tvec, K, dist) is exact
    dist, lens_stats = fit_lens(samples, K)
    lm_u = landmarks_from_lines(lines_undistorted(samples, K, dist), guides)
    Hu_p2c, Hu_c2p, _, px_u, _, err_u, _ = fit_homography(lm_u, guides)
    cam = CameraModel(pose_dict(K, rvec, tvec)["P"], K, dist, size)
    tape_u = undistort_px(detect_net_tape(bg, cam), K, dist)
    K, rvec, tvec, cam_fit, pnp_res = refine_camera(px_u, court, tape_u, K, rvec, tvec, fix_K=True)
    pose = pose_dict(K, rvec, tvec)
    pose["err"] = np.linalg.norm(pnp_res, axis=1)
    f = float(K[0, 0])
    cam = CameraModel(pose["P"], K, dist, size)
    return CameraFit(lm=lm, line_info=line_info, H_p2c=H_p2c, H_c2p=H_c2p, names=names, px=px, court=court,
                     err=err, err_m=err_m, rms=rms, K=K, dist=dist, lens_stats=lens_stats, Hu_p2c=Hu_p2c,
                     Hu_c2p=Hu_c2p, px_u=px_u, err_u=err_u, cam_fit=cam_fit, pose=pose, f=f, cam=cam)


def h_vs_lens(fit: CameraFit, size) -> dict:
    """How far the plain raw-px H is from the lens model over the visible floor."""
    gx, gy = np.meshgrid(np.linspace(-HW, HW, 21), np.linspace(-HL, HL, 41))
    grid = np.c_[gx.ravel(), gy.ravel()]
    a = cv2.perspectiveTransform(grid[None], fit.H_c2p)[0]
    b, valid = fit.cam.raw_ground(grid, return_valid=True)
    vis = valid & (b[:, 0] >= 0) & (b[:, 0] < size[0]) & (b[:, 1] >= 0) & (b[:, 1] < size[1])
    dev = np.linalg.norm(a - b, axis=1)[vis]
    dev_m = np.linalg.norm(cv2.perspectiveTransform(b[vis][None], fit.H_p2c)[0] - grid[vis], axis=1)
    return {"max_px": round(float(dev.max()), 1), "median_px": round(float(np.median(dev)), 2),
            "max_m": round(float(dev_m.max()), 3), "median_m": round(float(np.median(dev_m)), 3),
            "where_max_court": r(grid[vis][int(np.argmax(dev))], 2)}


def make_masks(cam: CameraModel, size, bg: np.ndarray, check_dir: str) -> tuple[dict, dict]:
    """Step 6: court mask geometry and polygons (+ the masks.jpg check image)."""
    mgeo = mask_geometry(cam, size) if cam else {}
    masks = court_masks(cam, size, geo=mgeo) if cam else {}
    if masks:
        mv = bg.copy()
        for key, col in (("volume", (0, 140, 255)), ("floor", (0, 255, 0))):
            layer = mv.copy()
            cv2.fillPoly(layer, [np.round(np.array(masks[key])).astype(np.int32)], col)
            mv = cv2.addWeighted(layer, 0.35, mv, 0.65, 0)
        cv2.imwrite(os.path.join(check_dir, "masks.jpg"), mv)
    return mgeo, masks


def measure_drift(video: str, guides: dict, dur: float, fit: CameraFit, lm_court: dict, masks: dict,
                  check_dir: str) -> list:
    """Step 7: refit the lines on single frames at the guides' check_times (players occlude some
    samples; RANSAC copes) and report how far the landmarks moved. Overlays at the first, middle and
    last check time."""
    check_times = guides.get("check_times", [])
    drift = []
    mid = min(check_times, key=lambda t: abs(t - dur / 2)) if check_times else None
    overlay_times = {check_times[0], mid, check_times[-1]} if check_times else set()
    lm = fit.lm
    for t in check_times:
        img = grab_frame(video, t)
        try:
            lm_t = detect_landmarks(img, guides)[0]
        except RuntimeError as e:
            drift.append({"t": t, "error": str(e)})
            continue
        d = {k: float(np.linalg.norm(lm_t[k] - lm[k])) for k in lm}
        shift = np.mean([lm_t[k] - lm[k] for k in lm], axis=0)
        drift.append({"t": t, "median_px": round(float(np.median(list(d.values()))), 2),
                      "max_px": round(max(d.values()), 2), "mean_shift_px": r(shift, 2)})
        if t in overlay_times:
            ov = draw_overlay(img, fit.H_c2p, fit.cam, lm_t, lm_court, masks,
                              f"t={t}s  red=H(raw px) green=lens+pose  cyan o=refit here")
            cv2.imwrite(os.path.join(check_dir, f"overlay_t{int(t):05d}.jpg"), ov)
    return drift


def not_visible_landmarks(cam: CameraModel, lm_court: dict, size) -> list:
    """Landmarks of the guides (and the court corners) that project outside the frame."""
    out = []
    if cam:
        for k, xy in {**COURT_LANDMARKS, **lm_court}.items():
            uv, ok = cam.raw_ground(np.array([xy], float), return_valid=True)
            if not _inside(uv, ok, size)[0]:
                out.append(k)
    return out


def calibration_doc(fit: CameraFit, size, H_vs_lens: dict, mgeo: dict, masks: dict, drift: list,
                    not_visible: list, gpath: str, n_background: int, video: str) -> dict:
    """The calibration object (docs/SCHEMA.md §3.2) with the extras under `ext`."""
    names, px, court, err, err_m, px_u, err_u = fit.names, fit.px, fit.court, fit.err, fit.err_m, fit.px_u, fit.err_u
    cam, K, dist, pose, f, rms = fit.cam, fit.K, fit.dist, fit.pose, fit.f, fit.rms
    keypoints = [{"name": k, "px": r(px[i], 2), "court": r(court[i], 3),
                  "reproj_error_px": round(float(err[i]), 2),
                  "reproj_error_m": round(float(err_m[i]), 3),
                  "px_undistorted": r(px_u[i], 2),
                  "reproj_error_undistorted_px": round(float(err_u[i]), 2)} for i, k in enumerate(names)]
    max_drift = max([d.get("max_px", 0) for d in drift] or [0])
    conf = 0.9 if rms < 2 and max_drift < 5 else 0.75 if rms < 5 else 0.5
    ext = {
        "method": "semi-automatic: hand-placed line guides refined on a median background "
                  "(profile peaks + RANSAC), landmarks = line intersections, cv2.findHomography LSQ",
        "guides": os.path.relpath(gpath, ROOT),
        "background_frames": n_background,
        "lines": fit.line_info,
        "reprojection_error_px_rms": round(rms, 3),
        "reprojection_error_px_max": round(float(err.max()), 3),
        "court_mask_px": masks.get("floor"),
        "court_mask_note": "court floor + 0.3 m margin (through the lens model), clamped to the frame. "
                           f"The first visible ground row is at about y = {mgeo.get('first_visible_ground_y')} m "
                           "(mask_geometry). Test player foot points.",
        "mask_geometry": mgeo,
        "court_volume_mask_px": masks.get("volume"),
        "court_volume_mask_note": f"convex hull of the floor mask, the side walls up to 2 m (y >= {mgeo.get('wall_y_min')}) and the far "
                                  "back glass up to 3 m. Use for heads / player boxes / low balls. High lobs leave it: "
                                  "use the 3D camera for those.",
        "drift": drift,
        "drift_max_px": round(float(max_drift), 2),
        "not_visible": not_visible,
    }
    if cam:
        ext["lens"] = {
            "model": "OpenCV radial [k1, k2, p1, p2, k3] (p1 = p2 = 0) with the camera K, "
                     "fitted so that every court line is straight (plumb-line)",
            # DEPRECATED duplicates of calibration.distortion / calibration.camera, kept only until
            # pipeline/players.py reads the schema fields through pipeline/model.py. Do not use.
            "K": r(K, 3), "dist": r(dist, 6), "fold_radius_normalised": round(cam.r_fold, 3),
            "H_undistorted_px_to_court": r(fit.Hu_p2c, 10),
            "H_court_to_undistorted_px": r(fit.Hu_c2p, 8),
            "line_straightness": fit.lens_stats,
            "H_raw_vs_lens_model": H_vs_lens,
            "usage": "the lens model is calibration.distortion (schema); use pipeline/model.py court_from_px / "
                     "px_from_court / px_from_court3d. The top-level H (raw px) is within H_raw_vs_lens_model of it "
                     "everywhere visible; the error concentrates at the bottom corners of the frame.",
        }
        ext["camera"] = {
            "model": "pinhole on undistorted px, square pixels, zero skew. f, principal point and pose "
                     "fitted to the 10 ground landmarks plus the net tape top (0.88 m centre, 0.92 m posts), "
                     "alternating with the lens fit",
            "fit": fit.cam_fit,
            "K": r(K, 3), "rvec": r(pose["rvec"].ravel(), 6), "tvec": r(pose["tvec"].ravel(), 4),  # DEPRECATED dup
            "focal_px": round(f, 1),
            "hfov_deg_pinhole": round(float(np.degrees(2 * np.arctan(size[0] / 2 / f))), 1),
            "position_m": r(pose["C"], 3),
            "height_m": round(float(pose["C"][2]), 2),
            "tilt_below_horizontal_deg": round(pose["tilt_deg"], 1),
            "P": r(pose["P"], 6),
            "P_note": "3x4, court metres (x, y, z up) -> UNDISTORTED px: [u v w] = P [x y z 1]. "
                      "For raw video px use pipeline/model.py px_from_court3d (calibration.camera + distortion).",
            "pnp_reprojection_error_px_rms": round(float(np.sqrt(np.mean(pose["err"] ** 2))), 3),
            "pnp_reprojection_error_px": {k: round(float(e), 2) for k, e in zip(names, pose["err"])},
        }
    cal = {
        "image_size": list(size),
        "H_px_to_court": r(fit.H_p2c, 10),
        "H_court_to_px": r(fit.H_c2p, 8),
        "keypoints": keypoints,
        "reprojection_error_px": round(rms, 2),
        "distortion": ({"model": "opencv5", "K": r(K, 3), "dist": r(dist, 6),
                        "fold_radius": round(cam.r_fold, 3),
                        "H_undistorted_px_to_court": r(fit.Hu_p2c, 10),
                        "H_court_to_undistorted_px": r(fit.Hu_c2p, 8)} if cam else None),
        "camera": ({"rvec": r(pose["rvec"].ravel(), 6), "tvec": r(pose["tvec"].ravel(), 4)} if cam else None),
        "source": "cv",
        "confidence": conf,
        "ext": ext,
    }
    ext["provenance"] = {"name": "calibrate", "version": VERSION,
                       "ran_at": dt.datetime.now().isoformat(timespec="seconds"),
                       "video": os.path.relpath(video, ROOT)}
    return cal


def write_outputs(match: str, cal: dict) -> None:
    """data/<m>/calibration.json and its identical copy work/<m>/calibration.json."""
    for out in (os.path.join(ROOT, "data", match, "calibration.json"),
                os.path.join(ROOT, "work", match, "calibration.json")):
        os.makedirs(os.path.dirname(out), exist_ok=True)
        jsonio.write_json(out, cal)
        print("wrote", os.path.relpath(out, ROOT))


def print_report(cal: dict, fit: CameraFit, H_vs_lens: dict, drift: list) -> None:
    err, err_u, ext = fit.err, fit.err_u, cal["ext"]
    print(f"reprojection RMS {fit.rms:.2f} px (max {err.max():.2f}); undistorted RMS "
          f"{np.sqrt(np.mean(err_u ** 2)):.2f}")
    for k in cal["keypoints"]:
        print(f"  {k['name']:22s} px={k['px']}  err={k['reproj_error_px']:.2f}px / {k['reproj_error_m']:.3f}m"
              f"  (undist {k['reproj_error_undistorted_px']:.2f})")
    for k, v in fit.line_info.items():
        print(f"  line {k:15s} {v}  lens: {fit.lens_stats.get(k)}")
    if fit.cam:
        c = ext["camera"]
        print(f"lens dist={ext['lens']['dist']}  H vs lens model: {H_vs_lens}")
        print(f"camera f={c['focal_px']}px pos={c['position_m']} tilt={c['tilt_below_horizontal_deg']}deg "
              f"K={c['K']} fit={c['fit']}")
    print("drift:", json.dumps(drift))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    match_cli.add_match_arg(ap)
    ap.add_argument("--guides", default=None, help="default data/<match>/calibration_guides.json")
    ap.add_argument("--video", default=None, help="default: `video` in the guides file")
    ap.add_argument("--frames", type=int, default=25, help="frames for the median background")
    ap.add_argument("--check-dir", default=os.path.join(ROOT, "work", "calib_check"))
    args = ap.parse_args(argv)
    args.match = match_cli.match_arg(args)

    gpath = args.guides or os.path.join(ROOT, "data", args.match, "calibration_guides.json")
    with open(gpath) as fh:
        guides = json.load(fh)
    video = args.video or os.path.join(ROOT, guides["video"])
    size = tuple(guides["image_size"])
    dur = video_duration(video)
    lm_court = {k: v["court"] for k, v in guides["landmarks"].items()}

    bg, times = median_background(video, dur, args.frames, size)
    os.makedirs(args.check_dir, exist_ok=True)
    cv2.imwrite(os.path.join(args.check_dir, "background_median.jpg"), bg)
    fit = fit_camera(bg, guides, size)
    H_vs_lens = h_vs_lens(fit, size)
    mgeo, masks = make_masks(fit.cam, size, bg, args.check_dir)
    drift = measure_drift(video, guides, dur, fit, lm_court, masks, args.check_dir)
    ov = draw_overlay(bg, fit.H_c2p, fit.cam, fit.lm, lm_court, masks, "median background")
    cv2.imwrite(os.path.join(args.check_dir, "overlay_background.jpg"), ov)
    not_visible = not_visible_landmarks(fit.cam, lm_court, size)
    cal = calibration_doc(fit, size, H_vs_lens, mgeo, masks, drift, not_visible, gpath, len(times), video)
    write_outputs(args.match, cal)
    print_report(cal, fit, H_vs_lens, drift)
    return 0


if __name__ == "__main__":
    sys.exit(main())
