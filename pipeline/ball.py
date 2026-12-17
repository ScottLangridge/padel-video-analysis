#!/usr/bin/env python3
"""Ball tracking (stage `ball`): per-frame candidates -> trusted 3D segments -> flights between
Astra hits, each a piecewise 3D ballistic path (floor bounces, glass/fence/net contacts) fitted to
the 2D candidates through the calibrated camera. Method, output format, accuracy: docs/BALL.md.
The flight model and fitter live in pipeline/ball_flight.py.

  1. Candidates, every source frame (50 fps, full resolution): symmetric 3-frame difference on the
     green channel, blobs on a 4x4 grid, quality prior from peak difference and crowding.
  2. Trusted pieces: 2D tracklets grown and verified as short 3D projectile segments (linear in
     (p0, v0) with linear drag: weighted linear least squares through the camera).
  3. Flights: hits (Astra, refined) split a rally; per flight, model selection over contact
     sequences, then a robust quadratic-drag refinement (ball_flight.refine).
  4. Export: 25 Hz track group, contact events, flights with outcomes, rally quality.

Outputs
  work/<match>/ball/cands/cands_<t0>_<t1>.npz   candidates per rally window (cache)
  work/<match>/ball/rallies/<rally id>.json     rally record (checkpoint)
  work/<match>/ball.json                        padel-ball/2 (fusion input)

Usage
  python pipeline/ball.py track [--rallies r031 ...] [--workers 6]
  python pipeline/ball.py export
  python pipeline/ball.py check --rallies r031 ...
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import model  # noqa: E402  (canonical geometry)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = "4.0"

G = np.array([0.0, 0.0, -9.81])
# quadratic drag constant k = 0.5 * rho * Cd * A / m  (padel ball: 57 g, 6.5 cm, Cd ~ 0.55)
K_DRAG = 0.5 * 1.2 * 0.55 * (np.pi * 0.0325 ** 2) / 0.057      # ~0.019 1/m
HW, HL = 5.0, 10.0
NET_H = 0.92
CAMERA_C = None      # camera centre (court metres), set by Camera(); used by plausible()

P = dict(
    # candidates
    diff_thresh=12,        # green-channel 3-frame difference threshold (0..255)
    grid=4,                # blob grouping cell (px)
    min_px=4, max_px=900,  # blob size (pixels above threshold)
    max_wh=64,             # blob bounding box limit (px)
    sky_z=6.0,             # search region: court volume plus the air above it to this height (m)
    # 2D tracklets
    seed_min_step=1.5, seed_max_step=140.0,   # px / frame
    seed_tol=4.0, seed_tol_rel=0.25,          # constant-velocity residual for a seed triplet
    gate=5.0, gate_rel=0.25,                  # growth gate = gate + gate_rel * speed (px)
    max_gap=3,                                # frames without a detection inside a tracklet
    min_tracklet=5,
    seed_min_q=0.25,                          # seeds only from strong, isolated blobs
    # 3D segments
    fit_tol=3.5, fit_tol_rel=0.08,            # inlier reprojection error (px) (+ rel * speed px/frame)
    seg_gate=6.0, seg_gate_rel=0.3,           # 3D extension gate (px)
    seg_max_miss=5,                           # consecutive missed frames before an extension stops
    seg_min_inliers=7,
    seg_max_rms=2.2,                          # px
    bounds=(HW + 0.5, HL + 0.7, -0.35, 12.0),  # |x|, |y|, z_min, z_max (m) a ball can be at
    max_speed=45.0,                           # m/s
    min_cam_dist=3.0,
    max_in_person=0.5,                        # max fraction of a segment's inliers inside person boxes (and not verified)
    # verifier (ball_verify)
    verif_seed_min=0.2,                       # seeds only from candidates scoring at least this
    verif_any_min=0.03,                       # 3D extension ignores candidates scoring below this
    verif_support=0.25,                       # inliers scoring below this do not support conf
    # events
    bounce_z=0.35, wall_margin=0.45, net_y=0.6,
    hit_reach=1.4, hit_max_z=3.0,
    wall_horizon=0.25,                        # inferred wall contacts: at most this far (s) past the data             # inferred hits: ball within this of a player (m), below this height
)


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

class Camera:
    """Vectorised view of the canonical camera in pipeline/model.py (calibration.camera pose,
    calibration.distortion lens). The lens maths is model.py's (distort_normalised /
    undistort_normalised / rodrigues), so ball.py agrees with every other consumer; this class only
    batches it over numpy arrays and exposes R, t for the linear trajectory fit.

    Fitting works on undistorted *normalised* image coordinates (x_n = X_c / Z_c), where projection
    is a linear constraint on the 3D point."""

    def __init__(self, cal: dict):
        lens, cam = cal["distortion"], cal["camera"]
        self.K = np.array(lens["K"], float)
        self.dist = list(lens["dist"])
        self.fold = lens.get("fold_radius") or model.lens_fold_radius(self.dist)
        self.R = np.array(model.rodrigues(cam["rvec"]), float)
        self.tvec = np.array(cam["tvec"], float)
        self.C = -self.R.T @ self.tvec
        self.f = float(self.K[0, 0])
        self.size = tuple(cal.get("image_size", (1920, 1080)))
        global CAMERA_C
        CAMERA_C = self.C

    def normalise(self, uv) -> np.ndarray:
        """Raw px (N x 2) -> undistorted normalised coordinates."""
        uv = np.asarray(uv, np.float64).reshape(-1, 2)
        xd = (uv[:, 0] - self.K[0, 2]) / self.K[0, 0]
        yd = (uv[:, 1] - self.K[1, 2]) / self.K[1, 1]
        x, y = model.undistort_normalised(xd, yd, self.dist, self.fold)
        return np.c_[x, y]

    def project_norm(self, X) -> np.ndarray:
        Xc = np.asarray(X, float).reshape(-1, 3) @ self.R.T + self.tvec
        return Xc[:, :2] / Xc[:, 2:3]

    def project(self, X) -> np.ndarray:
        """Court metres (N x 3) -> raw px (= model.px_from_court3d, batched)."""
        n = self.project_norm(X)
        x, y = model.distort_normalised(n[:, 0], n[:, 1], self.dist, self.fold)
        return np.c_[x * self.K[0, 0] + self.K[0, 2], y * self.K[1, 1] + self.K[1, 2]]

    def depth(self, X) -> np.ndarray:
        return (np.asarray(X, float).reshape(-1, 3) @ self.R.T + self.tvec)[:, 2]

    def ground(self, uv, z=0.0) -> np.ndarray:
        """Raw px -> court point on the plane at height z (= model.court_from_px_at_height)."""
        n = self.normalise(uv)
        rays = np.c_[n, np.ones(len(n))] @ self.R            # R^T [x, y, 1] per row
        s = (z - self.C[2]) / rays[:, 2]
        return self.C + s[:, None] * rays


def search_region(cal: dict, cam: Camera, sky_z: float) -> np.ndarray:
    """uint8 mask (source px): court volume mask plus the air above the court up to sky_z metres,
    minus the broadcaster logos in the corners."""
    w, h = cam.size
    vol = np.array(cal["ext"]["court_volume_mask_px"], float)
    air = np.array([(sx * (HW + 0.3), y, sky_z) for sx in (-1, 1) for y in np.linspace(-6, HL + 0.3, 9)])
    pts = np.r_[vol, cam.project(air)]
    hull = cv2.convexHull(pts.astype(np.float32))[:, 0]
    m = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m, [np.round(hull).astype(np.int32)], 255)
    # overlays burnt into this video (logos); harmless elsewhere
    m[int(h * 0.86):, : int(w * 0.14)] = 0
    m[int(h * 0.925):, int(w * 0.77):] = 0
    m[: int(h * 0.085), int(w * 0.875):] = 0
    return m


# ---------------------------------------------------------------------------
# 1. Candidates
# ---------------------------------------------------------------------------

CAND_FIELDS = ("frame", "u", "v", "npx", "w", "h", "dmax", "dmean", "rb", "gb", "crowd")
# crowd: moving pixels of OTHER blobs within the same 16 px-grid region (player bodies, racket
# swings, people on the neighbouring courts): an isolated blob is far more likely the ball


def iter_frames(video: str, t0: float, t1: float, threads: int = 2):
    """Decoded BGR frames of [t0, t1) via ffmpeg (accurate seek). Yields (frame_index, image)."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height,r_frame_rate", "-of", "csv=p=0", video],
                           check=True, capture_output=True, text=True).stdout.strip().split(",")
    w, h = int(probe[0]), int(probe[1])
    num, den = probe[2].split("/")
    fps = float(num) / float(den)
    cmd = ["ffmpeg", "-loglevel", "error", "-threads", str(threads), "-ss", f"{t0:.3f}", "-i", video,
           "-t", f"{t1 - t0:.3f}", "-an", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=w * h * 3 * 4)
    f0 = int(round(t0 * fps))
    k = 0
    n = w * h * 3
    try:
        while True:
            raw = proc.stdout.read(n)
            if len(raw) < n:
                break
            yield f0 + k, np.frombuffer(raw, np.uint8).reshape(h, w, 3)
            k += 1
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


def detect_candidates(frames, region: np.ndarray, prm=P, log_every=0) -> np.ndarray:
    """Ball candidates from an iterator of (frame_index, BGR image). Returns float32 (N, 10) with
    columns CAND_FIELDS. `frame` is the index of the middle frame of each triple."""
    S = prm["grid"]
    h, w = region.shape
    coarse = np.zeros((h // S + 1, w // S + 1), np.uint8)
    S2 = 4 * S
    coarse2 = np.zeros((h // S2 + 1, w // S2 + 1), np.uint8)
    buf, out = [], []
    t_start = time.time()
    n = 0
    for fi, img in frames:
        g = cv2.bitwise_and(img[:, :, 1], region)
        buf.append((fi, img, g))
        if len(buf) < 3:
            continue
        if len(buf) > 3:
            buf.pop(0)
        (_, _, ga), (fb_i, fb, gb), (_, _, gc) = buf
        n += 1
        if log_every and n % log_every == 0:
            print(f"  frame {fb_i}: {n / (time.time() - t_start):.1f} fps", file=sys.stderr)
        d = cv2.min(cv2.absdiff(gb, ga), cv2.absdiff(gb, gc))
        _, m = cv2.threshold(d, prm["diff_thresh"], 255, cv2.THRESH_BINARY)
        p = cv2.findNonZero(m)
        if p is None:
            continue
        p = p.reshape(-1, 2)
        xx, yy = p[:, 0], p[:, 1]
        cx, cy = xx // S, yy // S
        coarse[:] = 0
        coarse[cy, cx] = 255
        nl, lab = cv2.connectedComponents(coarse, connectivity=8)
        ll = lab[cy, cx]
        dv = d[yy, xx].astype(np.float64)
        cnt = np.bincount(ll, minlength=nl).astype(np.float64)
        sd = np.bincount(ll, dv, minlength=nl) + 1e-9
        su = np.bincount(ll, dv * xx, minlength=nl) / sd
        sv = np.bincount(ll, dv * yy, minlength=nl) / sd
        umin = np.full(nl, 1e9); umax = np.zeros(nl)
        vmin = np.full(nl, 1e9); vmax = np.zeros(nl)
        mx = np.zeros(nl)
        np.minimum.at(umin, ll, xx); np.maximum.at(umax, ll, xx)
        np.minimum.at(vmin, ll, yy); np.maximum.at(vmax, ll, yy)
        np.maximum.at(mx, ll, dv)
        bw, bh = umax - umin + 1, vmax - vmin + 1
        keep = np.nonzero((cnt >= prm["min_px"]) & (cnt <= prm["max_px"]) &
                          (bw <= prm["max_wh"]) & (bh <= prm["max_wh"]))[0]
        keep = keep[keep > 0]
        if len(keep) == 0:
            continue
        uu, vv = su[keep], sv[keep]
        coarse2[:] = 0
        cx2, cy2 = xx // S2, yy // S2
        coarse2[cy2, cx2] = 255
        nl2, lab2 = cv2.connectedComponents(coarse2, connectivity=8)
        l2 = lab2[cy2, cx2]
        cnt2 = np.bincount(l2, minlength=nl2)
        reg_of = np.zeros(nl, np.int64)
        reg_of[ll] = l2                      # every pixel of a fine blob is in one coarse region
        crowd = np.maximum(cnt2[reg_of[keep]] - cnt[keep], 0)
        col = fb[np.clip(vv.astype(int), 0, h - 1), np.clip(uu.astype(int), 0, w - 1)].astype(np.float64)
        rows = np.c_[np.full(len(keep), fb_i), uu, vv, cnt[keep], bw[keep], bh[keep], mx[keep],
                     sd[keep] / cnt[keep], col[:, 2] - col[:, 0], col[:, 1] - col[:, 0], crowd]
        out.append(rows)
    return np.concatenate(out).astype(np.float32) if out else np.zeros((0, len(CAND_FIELDS)), np.float32)


# ---------------------------------------------------------------------------
# Candidate container
# ---------------------------------------------------------------------------

class Cands:
    """Candidates indexed by frame, with normalised image coordinates precomputed."""

    def __init__(self, arr: np.ndarray, cam: Camera, fps: float):
        order = np.argsort(arr[:, 0], kind="stable")
        self.order = order
        self.a = arr[order].astype(np.float64)
        self.fr = self.a[:, 0].astype(np.int64)
        self.uv = self.a[:, 1:3]
        self.n = cam.normalise(self.uv) if len(self.a) else np.zeros((0, 2))
        self.fps = fps
        self.f0 = int(self.fr.min()) if len(self.fr) else 0
        self.f1 = int(self.fr.max()) + 1 if len(self.fr) else 0
        idx = np.searchsorted(self.fr, np.arange(self.f0, self.f1 + 1))
        self.start = idx
        # quality prior in [0, 1]: strong, compact differences are more ball-like
        dm = self.a[:, 6]
        crowd = self.a[:, 10] if self.a.shape[1] > 10 else np.zeros(len(self.a))
        self.q = np.clip((dm - 15) / 50, 0, 1) / (1 + np.maximum(crowd, 0) / 30)
        self.seedable = self.q >= P["seed_min_q"]
        self.inp = np.zeros(len(self.a), bool)      # inside a (padded) person box
        self.vs = np.full(len(self.a), 0.5)         # verifier score (ball_verify), 0.5 = unknown
        self.static = np.zeros(len(self.a), bool)   # a still blob (mark_static)
        self.has_vs = False

    def set_scores(self, s_raw: np.ndarray | None):
        """Verifier scores in the raw (file) row order. Candidates the verifier rejects do not seed
        tracklets; unscored ones (NaN: window edges) stay neutral."""
        if s_raw is None or len(s_raw) != len(self.a):
            return
        s = np.asarray(s_raw, float)[self.order]
        self.vs = np.where(np.isfinite(s), s, 0.5)
        self.has_vs = True
        self.seedable &= self.vs >= P["verif_seed_min"]

    def mark_static(self, radius=3.0, half_frames=25, min_count=12):
        """Flag static blobs: a candidate with at least min_count others within `radius` px over
        +-half_frames frames (not counting its own +-2 frames). A ball in play does not sit still in
        the image for a second; a ball lying on the floor, a flickering light or a still part of a
        person does, and a path running along the camera ray can 'explain' it as a moving ball.
        Static candidates count as rejected by the verifier (score x 0.2)."""
        if len(self.a) == 0:
            return
        from scipy.spatial import cKDTree
        k = radius / half_frames
        pts = np.c_[self.uv, self.fr * k]
        tree = cKDTree(pts)
        # Chebyshev ball: |du|, |dv| <= radius and |df| <= half_frames
        nb = tree.query_ball_point(pts, r=radius, p=np.inf, return_length=True)
        own = cKDTree(np.c_[self.uv, self.fr * (radius / 2.0)]).query_ball_point(
            np.c_[self.uv, self.fr * (radius / 2.0)], r=radius, p=np.inf, return_length=True)   # +-2 frames
        self.static = nb - own >= min_count
        self.vs = np.where(self.static, self.vs * 0.2, self.vs)
        self.seedable &= ~self.static

    def mark_people(self, boxes: np.ndarray, pad_rel=0.12, pad_px=10, max_dt=0.11):
        """boxes: (M, 5) rows [t, x1, y1, x2, y2] (person detections, any rate). Candidates inside
        the padded box of a person detected within max_dt seconds are flagged: they never seed a
        track, and a segment made mostly of them (a head, a foot, a hand) is rejected."""
        if boxes is None or len(boxes) == 0 or len(self.a) == 0:
            return
        bt = boxes[:, 0]
        order = np.argsort(bt)
        boxes, bt = boxes[order], bt[order]
        w = boxes[:, 3] - boxes[:, 1]
        pad = pad_px + pad_rel * w
        x1, y1 = boxes[:, 1] - pad, boxes[:, 2] - pad
        x2, y2 = boxes[:, 3] + pad, boxes[:, 4] + pad
        for f in np.unique(self.fr):
            ii = np.arange(self.start[f - self.f0], self.start[f - self.f0 + 1])
            tf = f / self.fps
            lo, hi = np.searchsorted(bt, tf - max_dt), np.searchsorted(bt, tf + max_dt)
            if hi <= lo:
                continue
            u, v = self.uv[ii, 0:1], self.uv[ii, 1:2]
            inside = (u >= x1[lo:hi]) & (u <= x2[lo:hi]) & (v >= y1[lo:hi]) & (v <= y2[lo:hi])
            self.inp[ii] = inside.any(axis=1)
        self.seedable &= ~self.inp

    def at(self, f: int) -> np.ndarray:
        """Indices of candidates in frame f."""
        if f < self.f0 or f >= self.f1:
            return np.zeros(0, np.int64)
        return np.arange(self.start[f - self.f0], self.start[f - self.f0 + 1])


# ---------------------------------------------------------------------------
# 2. 2D tracklets
# ---------------------------------------------------------------------------

def _quad_predict(fs, pts, f_next):
    """Extrapolate to frame f_next with the quadratic through three of the points (the newest and
    two older ones spread out for a longer baseline). Lagrange form: no fitting, cheap."""
    n = len(fs)
    if n == 1:
        return pts[-1]
    if n == 2:
        return pts[-1] + (pts[-1] - pts[-2]) * (f_next - fs[-1]) / max(1, fs[-1] - fs[-2])
    k = [n - 1, max(0, n - 1 - 2 * ((n - 1) // 4) - 1) if n >= 5 else n - 2, 0]
    k = sorted(set(k))
    if len(k) < 3:
        k = [0, n - 2, n - 1]
    x = np.asarray(fs, float)[k]
    y = np.asarray(pts, float)[k]
    out = np.zeros(2)
    for i in range(3):
        li = 1.0
        for j in range(3):
            if j != i:
                li *= (f_next - x[j]) / (x[i] - x[j])
        out += li * y[i]
    return out


def build_tracklets(C: Cands, prm=P) -> list:
    """Greedy 2D tracklets: constant-velocity seed triplets grown with a quadratic predictor."""
    used = np.zeros(len(C.a), bool)
    seeds = []
    for f in range(C.f0, C.f1 - 2):
        ia, ib, ic = C.at(f), C.at(f + 1), C.at(f + 2)
        ia, ib, ic = ia[C.seedable[ia]], ib[C.seedable[ib]], ic[C.seedable[ic]]
        if not (len(ia) and len(ib) and len(ic)):
            continue
        A, B, Cc = C.uv[ia], C.uv[ib], C.uv[ic]
        dab = B[None, :, :] - A[:, None, :]                 # (na, nb, 2)
        step = np.linalg.norm(dab, axis=2)
        ok = (step >= prm["seed_min_step"]) & (step <= prm["seed_max_step"])
        if not ok.any():
            continue
        ai, bi = np.nonzero(ok)
        pred = B[bi] + dab[ai, bi]                          # (k, 2)
        err = np.linalg.norm(pred[:, None, :] - Cc[None, :, :], axis=2)   # (k, nc)
        ci = np.argmin(err, axis=1)
        e = err[np.arange(len(ci)), ci]
        tol = prm["seed_tol"] + prm["seed_tol_rel"] * step[ai, bi]
        good = e < tol
        for a_, b_, c_, ee in zip(ai[good], bi[good], ci[good], e[good]):
            qual = C.q[ia[a_]] + C.q[ib[b_]] + C.q[ic[c_]] - 0.1 * ee
            seeds.append((qual, ia[a_], ib[b_], ic[c_]))
    seeds.sort(key=lambda s: -s[0])
    tracklets = []
    for qual, i, j, k in seeds:
        if used[i] or used[j] or used[k]:
            continue
        tr = [i, j, k]
        for direction in (1, -1):
            gap = 0
            while True:
                fs = C.fr[tr[-6:]] if direction == 1 else C.fr[tr[:6]]
                pts = C.uv[tr[-6:]] if direction == 1 else C.uv[tr[:6]]
                f_next = (fs[-1] if direction == 1 else fs[0]) + direction * (gap + 1)
                if f_next < C.f0 or f_next >= C.f1:
                    break
                if direction == 1:
                    pred = _quad_predict(fs, pts, f_next)
                    speed = np.linalg.norm(pts[-1] - pts[-2]) / max(1, fs[-1] - fs[-2])
                else:
                    pred = _quad_predict(fs[::-1], pts[::-1], f_next)
                    speed = np.linalg.norm(pts[1] - pts[0]) / max(1, fs[1] - fs[0])
                cand = C.at(f_next)
                cand = cand[~used[cand]]
                hit = None
                if len(cand):
                    dd = np.linalg.norm(C.uv[cand] - pred, axis=1)
                    j_ = np.argmin(dd)
                    if dd[j_] < prm["gate"] + prm["gate_rel"] * speed * (gap + 1):
                        hit = cand[j_]
                if hit is None:
                    gap += 1
                    if gap > prm["max_gap"]:
                        break
                    continue
                gap = 0
                if direction == 1:
                    tr.append(hit)
                else:
                    tr.insert(0, hit)
        if len(tr) >= prm["min_tracklet"]:
            tr = np.array(tr)
            used[tr] = True
            tracklets.append(tr)
    tracklets.sort(key=lambda t: C.fr[t[0]])
    return tracklets


# ---------------------------------------------------------------------------
# 3. 3D ballistic fitting
# ---------------------------------------------------------------------------

def basis(tau: np.ndarray, c: float):
    """phi, psi for linear drag coefficient c (1/s): X = p0 + v0 phi + g psi."""
    if c < 1e-6:
        return tau, 0.5 * tau ** 2
    e = np.exp(-c * tau)
    phi = (1 - e) / c
    psi = (tau - phi) / c
    return phi, psi


def basis_dot(tau: np.ndarray, c: float):
    """d phi / dt, d psi / dt (velocity basis)."""
    if c < 1e-6:
        return np.ones_like(tau), tau
    e = np.exp(-c * tau)
    return e, (1 - e) / c


@dataclass
class Traj:
    """A ballistic segment: X(t) = p0 + v0 phi(t - tref) + g psi(t - tref), drag coefficient c."""
    tref: float
    p0: np.ndarray
    v0: np.ndarray
    c: float
    t0: float = 0.0
    t1: float = 0.0
    idx: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))   # inlier candidate indices
    rms: float = 0.0

    def pos(self, t) -> np.ndarray:
        tau = np.asarray(t, float) - self.tref
        phi, psi = basis(np.atleast_1d(tau), self.c)
        return self.p0[None] + phi[:, None] * self.v0[None] + psi[:, None] * G[None]

    def vel(self, t) -> np.ndarray:
        tau = np.asarray(t, float) - self.tref
        dphi, dpsi = basis_dot(np.atleast_1d(tau), self.c)
        return dphi[:, None] * self.v0[None] + dpsi[:, None] * G[None]


def fit_traj(cam: Camera, t: np.ndarray, n: np.ndarray, w=None, c=None, tref=None,
             passes=3, prior=None) -> Traj | None:
    """Weighted linear LS fit of a ballistic segment to normalised image points n (N x 2) at
    times t. c=None estimates the drag coefficient from the speed (c = K_DRAG * |v|).
    prior: optional list of (row(6), rhs, weight) extra linear constraints on (p0, v0)."""
    t = np.asarray(t, float)
    if len(t) < 3:
        return None
    tref = float(np.median(t)) if tref is None else tref
    tau = t - tref
    w = np.ones(len(t)) if w is None else np.asarray(w, float)
    R, tv = cam.R, cam.tvec
    cc = 0.0 if c is None else c
    # rows for both image axes, stacked: r . X + const = 0 with X = p0 + phi v0 + psi g
    r = np.concatenate([R[0][None, :] - n[:, 0:1] * R[2][None, :],
                        R[1][None, :] - n[:, 1:2] * R[2][None, :]])          # (2N, 3)
    const = np.concatenate([tv[0] - n[:, 0] * tv[2], tv[1] - n[:, 1] * tv[2]])
    rg = r @ G
    A = np.empty((len(r), 6))
    A[:, :3] = r
    W = np.concatenate([w, w])
    sol = None
    for it in range(passes):
        phi, psi = basis(tau, cc)
        phi2, psi2 = np.concatenate([phi, phi]), np.concatenate([psi, psi])
        A[:, 3:] = phi2[:, None] * r
        b = -(const + psi2 * rg)
        AA, bb, WW = A, b, W
        if prior:
            AA = np.vstack([A] + [p[0][None] for p in prior])
            bb = np.concatenate([b, [p[1] for p in prior]])
            WW = np.concatenate([W, [p[2] for p in prior]])
        sol = _wls(AA, bb, WW)
        p0, v0 = sol[:3], sol[3:]
        X = p0[None] + phi[:, None] * v0[None] + psi[:, None] * G[None]
        depth = np.maximum(X @ R[2] + tv[2], 0.5)
        W = np.concatenate([w / depth, w / depth])       # algebraic -> pixel-like error
        if c is None:
            cc = K_DRAG * float(np.sqrt(v0 @ v0))
    tr = Traj(tref, sol[:3].copy(), sol[3:].copy(), cc, float(t.min()), float(t.max()))
    return tr


def _wls(A, b, W):
    """Weighted least squares via the normal equations (small, well-scaled systems)."""
    Aw = A * W[:, None]
    M = Aw.T @ Aw
    M[np.diag_indices_from(M)] += 1e-9
    try:
        return np.linalg.solve(M, Aw.T @ (b * W))
    except np.linalg.LinAlgError:
        return np.linalg.lstsq(Aw, b * W, rcond=None)[0]


def reproj_err(cam: Camera, tr: Traj, t, n) -> np.ndarray:
    """Reprojection error in (approximately) pixels: normalised error * focal length."""
    X = tr.pos(t)
    return np.linalg.norm(cam.project_norm(X) - n, axis=1) * cam.f


def plausible(tr: Traj, prm=P, t0=None, t1=None) -> bool:
    t0 = tr.t0 if t0 is None else t0
    t1 = tr.t1 if t1 is None else t1
    ts = np.linspace(t0, t1, max(3, int((t1 - t0) * 25) + 1))
    X = tr.pos(ts)
    bx, by, zmin, zmax = prm["bounds"]
    if np.any(np.abs(X[:, 0]) > bx) or np.any(np.abs(X[:, 1]) > by):
        return False
    if np.any(X[:, 2] < zmin) or np.any(X[:, 2] > zmax):
        return False
    if CAMERA_C is not None and np.any(np.linalg.norm(X - CAMERA_C, axis=1) < prm["min_cam_dist"]):
        return False     # degenerate: anything fits a "ball" flying just in front of the lens
    sp = np.linalg.norm(tr.vel(ts), axis=1)
    return bool(np.all(sp < prm["max_speed"]))


def _fit_idx(C: Cands, cam: Camera, idx: np.ndarray, prm=P, tref=None):
    """Fit a segment to candidate indices, trimming outliers. Returns (Traj, kept idx) or None."""
    idx = np.asarray(idx)
    while len(idx) >= 4:
        t = C.fr[idx] / C.fps
        tr = fit_traj(cam, t, C.n[idx], w=0.5 + C.q[idx], tref=tref)
        if tr is None:
            return None
        e = reproj_err(cam, tr, t, C.n[idx])
        speed = _img_speed(cam, tr, t)
        tol = prm["fit_tol"] + prm["fit_tol_rel"] * speed
        bad = e > tol
        if not bad.any():
            tr.idx = idx
            tr.rms = float(np.sqrt(np.mean(e ** 2)))
            tr.t0, tr.t1 = float(t.min()), float(t.max())
            return tr
        # gross outliers go in bulk; otherwise drop the worst only (a wrong fit can make several
        # good points look bad)
        gross = e > 4 * tol
        if gross.any() and (~gross).sum() >= 4 and gross.sum() < 0.5 * len(idx):
            idx = idx[~gross]
        else:
            idx = np.delete(idx, np.argmax(e / tol))
    return None


def _img_speed(cam: Camera, tr: Traj, t: np.ndarray, dt=0.02) -> np.ndarray:
    """Image speed (px per frame) of the trajectory at times t."""
    a = cam.project_norm(tr.pos(t))
    b = cam.project_norm(tr.pos(np.asarray(t) + dt))
    return np.linalg.norm(a - b, axis=1) * cam.f


def _extend(C: Cands, cam: Camera, tr: Traj, used: np.ndarray, prm=P) -> Traj:
    """Grow a segment frame by frame in both directions with its own 3D prediction."""
    bx, by, zmin, zmax = prm["bounds"]
    idx = list(tr.idx)
    for direction in (1, -1):
        f = int(round((tr.t1 if direction == 1 else tr.t0) * C.fps)) + direction
        miss = 0
        while miss <= prm["seg_max_miss"] and C.f0 <= f < C.f1:
            t = f / C.fps
            X = tr.pos(t)[0]
            if abs(X[0]) > bx or abs(X[1]) > by or X[2] < zmin or X[2] > zmax:
                break
            cand = C.at(f)
            cand = cand[~used[cand] & (C.vs[cand] >= prm["verif_any_min"])]
            took = False
            if len(cand):
                pn = cam.project_norm(X[None])[0]
                d = np.linalg.norm(C.n[cand] - pn, axis=1) * cam.f
                j = int(np.argmin(d))
                sp = float(_img_speed(cam, tr, np.array([t]))[0])
                if d[j] < prm["seg_gate"] + prm["seg_gate_rel"] * sp * (1 + miss):
                    trial = np.array(idx + [cand[j]])
                    new = fit_traj(cam, C.fr[trial] / C.fps, C.n[trial], w=0.5 + C.q[trial], tref=tr.tref)
                    if new is not None:
                        tt = C.fr[trial] / C.fps
                        e = reproj_err(cam, new, tt, C.n[trial])
                        tol = prm["fit_tol"] + prm["fit_tol_rel"] * _img_speed(cam, new, tt)
                        if e[-1] < tol[-1] and np.mean(e > tol) < 0.1 and plausible(new, prm, tt.min(), tt.max()):
                            idx.append(int(cand[j]))
                            new.idx = trial
                            new.t0, new.t1 = float(tt.min()), float(tt.max())
                            new.rms = float(np.sqrt(np.mean(e ** 2)))
                            tr = new
                            took = True
            miss = 0 if took else miss + 1
            f += direction
    # final clean fit (re-trim)
    out = _fit_idx(C, cam, np.array(sorted(set(idx), key=lambda i: C.fr[i])), prm, tref=None)
    return out if out is not None else tr


def build_segments(C: Cands, cam: Camera, tracklets: list, prm=P) -> list:
    """3D ballistic segments, greedily from the longest tracklets, grown over all candidates."""
    used = np.zeros(len(C.a), bool)
    segs = []
    for tr_idx in sorted(tracklets, key=len, reverse=True):
        free = tr_idx[~used[tr_idx]]
        if len(free) < max(prm["min_tracklet"], 0.6 * len(tr_idx)):
            continue
        tr = _fit_idx(C, cam, free, prm)
        if tr is None or len(tr.idx) < prm["min_tracklet"] or not plausible(tr, prm):
            continue
        tr = _extend(C, cam, tr, used, prm)
        if (len(tr.idx) < prm["seg_min_inliers"] or tr.rms > prm["seg_max_rms"]
                or not plausible(tr, prm) or (C.inp[tr.idx] & (C.vs[tr.idx] < 0.5)).mean() > prm["max_in_person"]):
            continue
        used[tr.idx] = True
        segs.append(tr)
    segs.sort(key=lambda s: s.t0)
    return segs


def resolve_overlaps(C: Cands, cam: Camera, segs: list, prm=P) -> list:
    """The ball is in one place at a time: when segments overlap in time, the one with more
    inliers wins; the other is dropped (mostly overlapped) or trimmed to its own time."""
    keep = []
    for s in sorted(segs, key=lambda s: -len(s.idx)):
        cur = s
        for k in keep:
            lo, hi = max(cur.t0, k.t0), min(cur.t1, k.t1)
            if hi - lo <= 2.0 / C.fps:
                continue
            if hi - lo > 0.5 * (cur.t1 - cur.t0):
                cur = None
                break
            t = C.fr[cur.idx] / C.fps
            rest = cur.idx[(t < k.t0 - 1.0 / C.fps) | (t > k.t1 + 1.0 / C.fps)]
            cur = _fit_idx(C, cam, rest, prm) if len(rest) >= prm["seg_min_inliers"] else None
            if cur is None or not plausible(cur, prm):
                cur = None
                break
        if cur is not None and len(cur.idx) >= prm["seg_min_inliers"]:
            keep.append(cur)
    keep.sort(key=lambda s: s.t0)
    return keep


# ---------------------------------------------------------------------------
# Segment filter, person boxes, candidate caches
# ---------------------------------------------------------------------------

def _keep_segment(s: Traj, prm=P) -> bool:
    """Drop slow 'floating' segments high in the air: people and racket swings that happen to fit
    a projectile. A real ball is only slow near the top of a lob (short) or rolling/bouncing low."""
    ts = np.linspace(s.t0, s.t1, 9)
    sp = np.linalg.norm(s.vel(ts), axis=1).mean()
    zmin = s.pos(ts)[:, 2].min()
    if sp < prm["min_mean_speed"] and zmin > 1.0:
        return False
    # "high near the camera": a short segment that stays above 2.8 m in the near third projects onto
    # the upper image (fences, far walls, the neighbouring courts). Distant clutter fits it easily (a
    # small, slow image motion looks like a near ball just below the camera); a real ball there is a
    # lob and has a long track.
    X = s.pos(ts)
    if len(s.idx) < prm["near_high_min_n"] and X[:, 2].min() > 2.8 and X[:, 1].max() < -4.5:
        return False
    return True


P["min_mean_speed"] = 4.0        # m/s, for segments that never come below 1 m
P["near_high_min_n"] = 20        # inliers needed for a segment that stays high in the near third


def _r(v, n=3):
    if v is None:
        return None
    a = np.round(np.asarray(v, float), n)
    return a.tolist()


def _nan_list(a, n):
    return [None if not np.isfinite(x) else round(float(x), n) for x in a]


def load_person_boxes(match: str, t0: float, t1: float, paths=None) -> np.ndarray | None:
    """Person boxes [t, x1, y1, x2, y2] (source px) for [t0, t1] from the players stage's raw
    detection cache (work/<match>/players/det/*.npz, 5 Hz, columns t, x1, y1, x2, y2, conf, ...)."""
    import glob
    paths = paths or sorted(glob.glob(os.path.join(ROOT, "work", match, "players", "det", "*.npz")))
    rows = []
    for p in paths:
        try:
            d = np.load(p)["det"]
        except Exception:
            continue
        if len(d):
            d = d[(d[:, 0] >= t0 - 0.5) & (d[:, 0] <= t1 + 0.5)]
            rows.append(d[:, :5])
    rows = [r for r in rows if len(r)]
    return np.concatenate(rows) if rows else None


def window_tag(t0: float, t1: float) -> str:
    return f"{t0:08.2f}_{t1:08.2f}"


def detect_window(video: str, cal: dict, t0: float, t1: float, out_dir: str, threads=1, prm=P) -> str:
    """Candidates of [t0, t1) cached in out_dir/cands_<tag>.npz (skipped when present)."""
    cpath = os.path.join(out_dir, f"cands_{window_tag(t0, t1)}.npz")
    if os.path.exists(cpath):
        return cpath
    cam = Camera(cal)
    region = search_region(cal, cam, prm["sky_z"])
    t = time.time()
    arr = detect_candidates(iter_frames(video, t0, t1, threads=threads), region, prm)
    tmp = cpath + ".tmp.npz"
    np.savez_compressed(tmp, cands=arr, fields=np.array(CAND_FIELDS), detect_s=time.time() - t)
    os.replace(tmp, cpath)          # atomic: an interrupted run leaves no half-written cache
    return cpath


def _detect_job(args):
    video, cal, t0, t1, out_dir = args
    cv2.setNumThreads(1)
    t = time.time()
    p = detect_window(video, cal, t0, t1, out_dir)
    print(f"[ball] candidates {t0:.1f}-{t1:.1f} in {time.time() - t:.0f} s", file=sys.stderr, flush=True)
    return p


def detect_all(video: str, cal: dict, windows: list, out_dir: str, workers=5):
    """Candidates for many windows, in parallel processes (each ffmpeg + numpy on ~1 core).
    Resumable: windows with a cache file are skipped."""
    import multiprocessing as mp
    os.makedirs(out_dir, exist_ok=True)
    todo = [(video, cal, a, b, out_dir) for a, b in windows
            if not os.path.exists(os.path.join(out_dir, f"cands_{window_tag(a, b)}.npz"))]
    print(f"[ball] candidates: {len(todo)} of {len(windows)} windows to do", file=sys.stderr, flush=True)
    with mp.get_context("fork").Pool(workers) as pool:
        for _ in pool.imap_unordered(_detect_job, todo):
            pass


# ---------------------------------------------------------------------------
# v2: rally tracking with hit anchors (flights between hits, pipeline/ball_flight.py)
# ---------------------------------------------------------------------------

import ball_flight as bf  # noqa: E402


class Players:
    """players.json (players stage, 5 Hz): court position and source-px bbox per player, interpolated."""

    def __init__(self, path: str):
        d = json.load(open(path))
        self.rate, self.t0, self.n = d["rate_hz"], d["t0"], d["n"]
        self.p = {}
        for pid, v in d["players"].items():
            self.p[pid] = {k: np.array([np.nan if a is None else a for a in v[k]], float)
                           for k in ("x", "y", "bx", "by", "bw", "bh")}
        self.lineups = d.get("lineups", [])

    def at(self, pid: str, t: float, max_gap=1.0):
        """{x, y, box (x1, y1, x2, y2)} at time t (linear interpolation between valid samples within
        max_gap s), or None."""
        P_ = self.p.get(pid)
        if P_ is None:
            return None
        i = (t - self.t0) * self.rate
        lo, hi = int(np.floor(i - max_gap * self.rate)), int(np.ceil(i + max_gap * self.rate))
        lo, hi = max(lo, 0), min(hi, self.n - 1)
        ks = np.arange(lo, hi + 1)
        ok = np.isfinite(P_["x"][ks])
        if not ok.any():
            return None
        ks = ks[ok]
        out = {k: float(np.interp(i, ks, P_[k][ks])) for k in ("x", "y", "bx", "by", "bw", "bh")}
        out["box"] = (out["bx"], out["by"], out["bx"] + out["bw"], out["by"] + out["bh"])
        return out

    def near_team_players(self, t):
        for L in self.lineups:
            if L["t0"] <= t < L["t1"]:
                return L["teams"][L["near"]]
        return []


# hit height prior by Astra shot type: (mean z, sigma z) in metres
HIT_Z = {"serve": (0.9, 0.35), "smash": (2.4, 0.6), "bandeja": (2.2, 0.6), "lob": (0.9, 0.5),
         "off_the_glass": (1.0, 0.5)}
HIT_Z_DEFAULT = (1.1, 0.55)

P["flight_max_s"] = 3.0          # longest flight considered (a terminal flight stops here)
P["flight_gap_terminal"] = 3.5   # a next hit further away than this is not treated as the same point
P["lam_error"] = 10.0            # cost (in missed frames) of an error outcome when the point went on


def flight_hypotheses(terminal: bool, opp: str) -> list:
    """Contact sequences to try for a flight towards side `opp` ("near"|"far")."""
    B = bf.BACK_FAR if opp == "far" else bf.BACK_NEAR
    F, L, R = bf.FLOOR, bf.LEFT, bf.RIGHT
    hyps = [(), (F,), (F, B), (F, L), (F, R), (F, B, L), (F, B, R), (F, L, B), (F, R, B), (B,), (L,), (R,)]
    if terminal:
        hyps += [(F, F), (F, B, F), (F, L, F), (F, R, F), (B, F), (L, F), (R, F), (bf.NET,), (bf.NET, F),
                 (F, F, F)]
    return hyps


def hit_prior(players: Players, hit: dict, t: float, side_hint: str | None):
    """(mean xyz, sigma xyz, side) for the ball at a racket contact."""
    zm, zs = HIT_Z.get(hit.get("shot_type"), HIT_Z_DEFAULT)
    p = players.at(hit.get("player"), t)
    if p is not None:
        side = bf.side_of(p["y"])
        return np.array([p["x"], p["y"], zm]), [0.9, 0.9, zs], side
    side = side_hint or "near"
    return np.array([0.0, -7.0 if side == "near" else 7.0, zm]), [3.0, 3.0, zs], side


def load_window_cands(match: str, t0: float, t1: float, cam: Camera, fps=50.0):
    """Candidates for [t0, t1): the rally window's cache, or a slice of a covering v1 window cache."""
    import glob
    d = os.path.join(ROOT, "work", match, "ball")
    p = os.path.join(d, "cands", f"cands_{window_tag(t0, t1)}.npz")
    if not os.path.exists(p):
        p = None
        for q in sorted(glob.glob(os.path.join(d, "cands", "cands_*.npz")) + glob.glob(os.path.join(d, "cands_*.npz"))):
            a, b = map(float, os.path.basename(q)[6:-4].split("_"))
            if a <= t0 + 0.05 and b >= t1 - 0.05:
                p = q
                break
    if p is None:
        return None
    arr = np.load(p)["cands"]
    f0, f1 = t0 * fps, t1 * fps
    m = (arr[:, 0] >= f0) & (arr[:, 0] < f1)
    C = Cands(arr[m], cam, fps)
    sp = os.path.join(d, "verif", os.path.basename(p).replace("cands_", "verif_").replace(".npz", ".npy"))
    if os.path.exists(sp):
        C.set_scores(np.load(sp)[m])
    C.mark_static()
    return C


def proposals(C: Cands, cam: Camera, prm=P) -> list:
    """v1 ballistic segments (2D tracklets grown and verified in 3D): trusted pieces of flight
    used to seed the flight fits."""
    trs = build_tracklets(C, prm)
    segs = build_segments(C, cam, trs, prm)
    segs = resolve_overlaps(C, cam, segs, prm)
    return [s for s in segs if _keep_segment(s, prm)]


def contact_candidates(segs: list, t0: float, t1: float) -> dict:
    """{kind: [t]}: where each proposal segment overlapping [t0, t1], rolled forward from its end
    and backward from its start with nominal physics, meets a surface. Initial contact times."""
    out = {}
    for s in segs:
        if s.t1 < t0 or s.t0 > t1:
            continue
        for te, tt in ((s.t1, t1), (s.t0, t0)):
            if (tt - te) * (1 if tt >= te else -1) <= 0:
                continue
            for kind, t in bf.rollout(s.pos(te)[0], s.vel(te)[0], te, tt):
                out.setdefault(kind, []).append(t)
    return out


def seed_points(segs: list, dt=0.1, min_n=20):
    """(t, X): 3D points sampled every dt along the long proposal segments (their own 3D fits;
    short segments have unreliable depth)."""
    ts, Xs = [], []
    for s in segs:
        if len(s.idx) < min_n:
            continue
        t = np.arange(s.t0, s.t1 + 1e-9, dt)
        ts.append(t)
        Xs.append(s.pos(t))
    if not ts:
        return np.zeros(0), np.zeros((0, 3))
    return np.concatenate(ts), np.concatenate(Xs)


def track_rally(rally: dict, cam: Camera, players: Players, match: str, pad=1.0, log=True) -> dict | None:
    """Fit every flight of one Astra rally. Returns the rally record (see docs/BALL.md)."""
    t_start = time.time()
    dtm = bf.P2["hit_dt_max"]
    t0, t1 = round(rally["start_s"] - pad, 2), round(rally["end_s"] + pad, 2)
    C = load_window_cands(match, t0, t1, cam)
    if C is None:
        return None
    C.mark_people(load_person_boxes(match, t0, t1))
    segs = proposals(C, cam)
    if not C.has_vs:
        print(f"[ball] {rally['id']}: no verifier scores (python pipeline/ball_verify.py score)", file=sys.stderr)
    W = bf.WindowCands(C.fr, C.uv, C.n, C.q, C.inp.astype(float), C.fps, C.vs)
    # (Cands is already sorted by frame, stable, so W's indices are C's indices)
    fitter = bf.Fitter(cam, W)
    hits = sorted(rally["hits"], key=lambda h: h["t"])
    # flight specs: anchor start/end times
    specs = []
    for i, h in enumerate(hits):
        nxt = hits[i + 1] if i + 1 < len(hits) else None
        ta = h["t"]
        terminal = (nxt is None or nxt.get("shot_type") == "serve" or nxt["t"] - ta > P["flight_gap_terminal"])
        if terminal:
            lim = (nxt["t"] - 0.4) if nxt is not None else rally["end_s"] + 0.8
            te = min(ta + P["flight_max_s"], lim, t1 - 0.02)
        else:
            te = nxt["t"]
        specs.append(dict(i=i, hit=h, nxt=None if terminal else nxt, ta=ta, te=te, terminal=terminal, segs=[]))
    # each proposal segment belongs to the flight whose anchor span covers most of it; segments that
    # leave the court volume (people and balls of the neighbouring courts) do not seed flights
    for s in segs:
        Xs = s.pos(np.linspace(s.t0, s.t1, 7))
        if np.any(np.abs(Xs[:, 0]) > bf.HW + 0.25) or np.any(np.abs(Xs[:, 1]) > bf.HL + 0.25):
            continue
        ov = [min(s.t1, sp["te"]) - max(s.t0, sp["ta"]) for sp in specs]
        if ov and max(ov) > 0:
            specs[int(np.argmax(ov))]["segs"].append(s)
    for sp in specs:
        idx = [s.idx for s in sp["segs"]]
        sp["seed"] = np.concatenate(idx) if idx else np.zeros(0, np.int64)
        st = W.t[sp["seed"]] if len(sp["seed"]) else np.zeros(0)
        sp["first"] = float(st.min()) if len(st) else np.inf
        sp["last"] = float(st.max()) if len(st) else -np.inf
    for sp in specs:
        fitter.trusted[sp["seed"]] = True
    flights = []
    prev = None                 # previous flight's spec + result, when it ends at this flight's hit
    for k, sp in enumerate(specs):
        h, ta, te, terminal = sp["hit"], sp["ta"], sp["te"], sp["terminal"]
        if te - ta < 0.25:
            prev = None
            continue
        # start hit time: fixed to the previous flight's end hit, else bounded by the seeds
        if prev is not None:
            T0 = float(prev["res"].T[-1])
            b0 = (T0, T0)
        else:
            lo = ta - dtm
            if k > 0:
                lo = max(lo, specs[k - 1]["last"] + 0.02)
            b0 = (lo, min(ta + dtm, sp["first"] - 0.02))
            if b0[0] > b0[1]:
                b0 = (b0[1], b0[1])
            T0 = float(np.clip(ta, *b0))
        if terminal:
            b1 = (te, te)
        else:
            nx = specs[k + 1] if k + 1 < len(specs) else None
            hi = te + dtm
            if nx is not None:
                hi = min(hi, nx["first"] - 0.02)
            b1 = (max(te - dtm, sp["last"] + 0.02), hi)
            if b1[0] > b1[1]:
                b1 = (b1[0], b1[0])
        T1 = float(np.clip(te, *b1))
        if T1 - T0 < 0.25:              # hit times squeezed together by the neighbouring flights
            prev = None
            continue
        sp_mean, sp_sig, side = hit_prior(players, h, ta, None)
        if prev is not None and prev["good_end"]:
            sp_mean, sp_sig = prev["end_pos"], [0.35, 0.35, 0.35]
        end_prior = None
        if not terminal:
            em, es, _ = hit_prior(players, sp["nxt"], sp["nxt"]["t"], None)
            end_prior = (em, es)
        opp = "far" if side == "near" else "near"
        cc = contact_candidates(sp["segs"], T0 - 0.1, T1 + 0.1)
        is_serve = h.get("shot_type") == "serve"
        sx = sp_mean[0] if is_serve else None
        penalty = None
        if not terminal:
            # the point went on: an error outcome (net, out) contradicts the next hit
            def penalty(r, side=side, is_serve=is_serve, sx=sx):
                _, oc, _ = bf.outcome_of(r, side, is_serve, sx)
                return 0.0 if oc in ("in", "volleyed") else P["lam_error"] * fitter.miss_cost()
        best, allr = fitter.fit_flight(T0, T1, terminal, (sp_mean, sp_sig), end_prior,
                                       flight_hypotheses(terminal, opp), sp["seed"], b0, b1,
                                       t_start_anchor=ta, t_end_anchor=None if terminal else te,
                                       contact_cands=cc, penalty_fn=penalty, seed_xyz=seed_points(sp["segs"]))
        if prev is not None and (best is None or best.n_inl < max(5, 0.15 * best.n_frames)):
            # the start shared with the previous flight's end (hit time, maybe position) led nowhere:
            # that end was wrong. Start again from the hitter, with the hit time free
            print(f"[ball] {rally['id']} flight {sp['i']}: {0 if best is None else best.n_inl} inliers from the "
                  f"previous end; refit from the hitter", file=sys.stderr)
            sp_mean, sp_sig, side = hit_prior(players, h, ta, None)
            lo = max(ta - dtm, specs[k - 1]["last"] + 0.02) if k > 0 else ta - dtm
            b0 = (min(lo, T0), max(T0, min(ta + dtm, sp["first"] - 0.02)))
            T0 = float(np.clip(T0, *b0))
            alt, allr2 = fitter.fit_flight(T0, T1, terminal, (sp_mean, sp_sig), end_prior,
                                           flight_hypotheses(terminal, opp), sp["seed"], b0, b1,
                                           t_start_anchor=ta, t_end_anchor=None if terminal else te,
                                           contact_cands=cc, penalty_fn=penalty, seed_xyz=seed_points(sp["segs"]))
            if alt is not None and (best is None or alt.n_inl > best.n_inl):
                best, allr = alt, allr2
        if best is None:
            prev = None
            continue
        # final fit in true reprojection error (quadratic drag, robust loss), re-associated once
        ep = end_prior
        chain, _ = bf.refine(cam, W, best, (sp_mean, sp_sig), ep)
        inl, _, _, _ = fitter.associate_fn(chain.pos, T0, best.T[-1], strict=True)
        chain, _ = bf.refine(cam, W, best, (sp_mean, sp_sig), ep, idx=inl, init=chain)
        # how much each contact is needed by the data (walls are often inferred, not seen)
        evidence = bf.contact_evidence(cam, W, chain, inl, (sp_mean, sp_sig), ep)
        flights.append(_flight_record(fitter, best, allr, chain, h, side, terminal, players, sp["i"], evidence))
        if terminal:
            prev = None
        else:
            Te = float(chain.T[-1])
            fl = flights[-1]
            inl_t = np.array(fl["inliers"], float) / W.fps
            good = int(np.sum((inl_t > Te - 0.3) & (inl_t <= Te + 1e-6))) >= 5 and (fl["rms_px"] or 9) < 3.0
            prev = {"res": best, "end_pos": chain.P[-1], "good_end": good}
    hs = hit_support({"flights": flights}, fitter, W)
    for f, x in zip(flights, hs):
        f["hit_support"] = x
    rec = {"id": rally["id"], "t0": t0, "t1": t1, "end_s": rally["end_s"], "fps": C.fps, "n_cands": int(len(C.a)),
           "verifier": bool(C.has_vs),
           "n_segments": len(segs), "n_fits": fitter.n_fits, "flights": flights,
           "timing_s": round(time.time() - t_start, 1)}
    rec["quality"] = rally_quality(rec)
    if log:
        print(f"[ball] {rally['id']} {t0:.1f}-{t1:.1f}: {len(flights)} flights, quality {rec['quality']:.2f}, "
              f"{fitter.n_fits} fits, {rec['timing_s']} s", file=sys.stderr, flush=True)
    return rec


def _flight_record(fitter, best, allr, chain, hit, side, terminal, players, i, evidence=None) -> dict:
    is_serve = hit.get("shot_type") == "serve"
    sx = None
    if is_serve:
        p = players.at(hit.get("player"), hit["t"])
        sx = p["x"] if p else float(chain.p0[0])
    contacts, outcome, first_in = flight_outcome(chain, side, is_serve, sx, terminal)
    inl, res, _, nfr = fitter.associate_fn(chain.pos, chain.T[0], chain.T[-1], strict=True)
    W = fitter.C
    n_in = len(inl)
    second = allr[1].cost - best.cost if len(allr) > 1 else 99.0
    return {
        "index": i, "hitter": hit.get("player"), "shot_type": hit.get("shot_type"), "side": side,
        "t_anchor": hit["t"], "t0": float(chain.T[0]), "t1": float(chain.T[-1]), "terminal": bool(terminal),
        "kinds": list(chain.kinds), "chain": chain.to_dict(),
        "n_inliers": int(n_in), "n_frames": int(nfr),
        "rms_px": None if not n_in else round(float(np.sqrt(np.mean(res ** 2))), 2),
        "cost": round(best.cost, 1), "margin": round(float(second), 1), "n_inliers_linear": int(best.n_inl),
        "contacts": [{"type": c["type"], "kind": c["kind"], "t": round(c["t"], 3),
                      "pos": [round(float(v), 3) for v in c["pos"]],
                      "v_in": [round(float(v), 2) for v in c["v_in"]], "v_out": [round(float(v), 2) for v in c["v_out"]],
                      **{k: c[k] for k in ("wall", "in", "before_hit") if k in c}}
                     for c in contacts],
        "outcome": outcome, "first_bounce_in": first_in, "obs_share": round(n_in / max(1, nfr), 3),
        "inliers": [int(W.fr[j]) for j in inl],
        "inlier_vs": [round(float(W.vs[j]), 2) for j in inl],
        "ray_s": round(bf.ray_aligned_s(fitter.cam, chain), 2),
        "energy_gain": round(bf.energy_gain(chain), 2),
        "evidence": None if evidence is None else [None if not np.isfinite(e) else round(e, 1) for e in evidence],
    }


def flight_outcome(chain, side, is_serve, server_x, terminal):
    """(contacts, outcome, first_in) of a fitted flight (ball_flight.outcome_of + terminal rule)."""
    contacts, outcome, first_in = bf.outcome_of(chain, side, is_serve, server_x)
    if outcome == "volleyed" and terminal:
        outcome = "unknown"
    return contacts, outcome, first_in


def rally_quality(rec: dict) -> float:
    """0..1: mean over flights of min(1, observed share / 0.4) x fit factor (rms)."""
    if not rec["flights"]:
        return 0.0
    qs = []
    for f in rec["flights"]:
        rms = f["rms_px"] if f["rms_px"] is not None else 9.0
        qs.append(min(1.0, f["obs_share"] / 0.4) * float(np.clip(1.5 - rms / 4.0, 0, 1)))
    return round(float(np.mean(qs)), 3)


def flight_chain(f: dict) -> "bf.Chain":
    """The fitted trajectory of a flight record."""
    return bf.Chain.from_dict(f["chain"])


def flight_quality(f: dict) -> float:
    """0..1 trust in a flight's fitted path: residual and amount of supporting detections."""
    if not f["n_inliers"]:
        return 0.0
    q = float(np.clip(1.5 - f["rms_px"] / 4.0, 0, 1) * min(1.0, f["n_inliers"] / 12.0))
    if f.get("ray_s", 0.0) > P["ray_max_s"]:
        q *= 0.3            # degenerate: long motion along the camera ray (bf.ray_aligned_s)
    if f.get("energy_gain", 0.0) > P["max_energy_gain"]:
        q *= 0.3            # unphysical: a bounce or rebound that speeds the ball up
    return q


def supported_inliers(frames, win=3, need=3) -> np.ndarray:
    """Inlier frames that have at least `need` inliers (themselves included) within +-win frames:
    isolated single matches are often clutter that the path happens to pass."""
    fr = np.sort(np.asarray(frames, float))
    if not len(fr):
        return fr
    lo = np.searchsorted(fr, fr - win, side="left")
    hi = np.searchsorted(fr, fr + win, side="right")
    return fr[(hi - lo) >= need]


def support_frames(f: dict) -> np.ndarray:
    """Supported inlier frames of a flight, without the inliers the verifier rejects (v3 records)."""
    fr = np.asarray(f["inliers"], float)
    vs = f.get("inlier_vs")
    if vs is not None and len(vs) == len(fr):
        fr = fr[np.asarray(vs, float) >= P["verif_support"]]
    return supported_inliers(fr)


P["max_energy_gain"] = 1.5  # m/s a contact may add before the flight is flagged unphysical
P["ray_max_s"] = 0.3       # s of motion along the camera ray tolerated in a flight
P["dead_pad"] = 0.3        # s: contacts later than Astra's rally end + this are dead-ball
P["dead_tail"] = 0.1       # s: the track of a terminal flight stops this long after the deciding contact
P["wall_ev0"] = 8.0        # contact evidence (refine cost units) at which a wall/net keeps its full conf


def rally_end(rec: dict) -> float:
    return rec.get("end_s", rec["t1"] - 1.0)


def live_contacts(contacts: list, terminal: bool, t_end: float | None):
    """The contacts of a flight that belong to the point, and the time the ball goes dead (None for
    a flight that ends at the next hit). After the last hit the point is decided by the first
    contact past the net: an out bounce, a glass/fence contact or the net ends it at once; after a
    bounce in, the ball stays alive (back/side glass rebounds) until the next floor bounce. Later
    contacts (the ball bouncing around after the point, being caught) and anything after Astra's
    rally end are dropped."""
    if not terminal:
        return contacts, None
    keep, bounced_in = [], False
    lim = None if t_end is None else t_end + P["dead_pad"]
    for c in contacts:
        if lim is not None and c["t"] > lim:
            return keep, lim
        keep.append(c)
        if c.get("before_hit"):
            continue
        if c["type"] == "net":
            return keep, c["t"]
        if c["type"] == "bounce":
            if bounced_in or ("in" in c and not c["in"]):
                return keep, c["t"]
            if c.get("in"):
                bounced_in = True
        elif c["type"] == "wall" and c.get("after_net") and not bounced_in:
            return keep, c["t"]
    return keep, lim


def flight_events(f: dict, rec: dict) -> tuple:
    """(contacts, t_dead) of a flight record: the path's contacts (bf.outcome_of) that belong to
    the point (live_contacts), each with `conf` and `evidence`; plus the outcome and first-bounce
    flag. t_dead: end of the live ball for a terminal flight, else None."""
    ch = flight_chain(f)
    is_serve = f["shot_type"] == "serve"
    cs, outcome, first_in = flight_outcome(ch, f["side"], is_serve, float(ch.p0[0]) if is_serve else None,
                                           f["terminal"])
    ev = f.get("evidence")
    for c in cs:
        c["evidence"] = ev[c["k"] - 1] if ev is not None and c["k"] - 1 < len(ev) else None
        c["conf"] = _event_conf(f, c["t"], rec["fps"])
        if c["type"] in ("wall", "net") and ev is not None:
            # an unseen rebound inferred from a change of direction: trust it only as far as the
            # data needs it
            e = c["evidence"] if c["evidence"] is not None else 0.0
            c["conf"] = round(c["conf"] * float(np.clip(e / P["wall_ev0"], 0.25, 1.0)), 3)
    cs, t_dead = live_contacts(cs, f["terminal"], rally_end(rec) if f["terminal"] else None)
    return cs, t_dead, outcome, first_in


P["hs_win"] = 0.8          # s each side of a claimed hit used by the hit-support test
P["hs_min_obs"] = 3        # verified detections needed on each side for the test to speak


def hit_support(rec: dict, fitter, W) -> list:
    """Per flight of a rally record: does the ball data need a racket contact at the flight's
    start (the claimed hit)? Tests ONE continuous flight against the two fitted flights across
    the hit, on the detections within hs_win of it:
      with:   the two flights joined, velocity free to jump at the hit (refined);
      without: the best of three no-hit paths (the incoming piece running on, the outgoing piece
              run backwards, or a floor bounce in place of the hit), refined on the same detections.
    evidence = cost(without) - cost(with) (refine cost units, ~ (px / sigma)^2 / 2 per detection).
    A real hit changes direction: evidence is large. A phantom (no contact; the ball flies on) or a
    claimed hit with no ball around scores low or has too few detections (`n_before` / `n_after`:
    verified detections on each side). Returns one dict per flight, or None (the rally's first
    hit, a hit after a terminal flight, or a flight without a fitted path)."""
    cam = fitter.cam
    fl = rec["flights"]
    out = [None] * len(fl)
    for j in range(1, len(fl)):
        fa, fb = fl[j - 1], fl[j]
        if fa["terminal"] or not fa.get("chain") or not fb.get("chain") or abs(fa["t1"] - fb["t0"]) > 1e-3:
            continue
        A, B = flight_chain(fa), flight_chain(fb)
        h = float(fb["t0"])
        ta = max(float(A.T[0]) + 0.02, h - P["hs_win"])
        tb = min(float(B.T[-1]) - 0.02, h + P["hs_win"])
        if tb - h < 0.06 or h - ta < 0.06:
            continue
        sa, sb = bf.sub_chain(A, ta, h), bf.sub_chain(B, h, tb)
        idx = set()
        for c, (u0, u1) in ((sa, (ta, h)), (sb, (h, tb))):     # each flight's own detections
            inl, _, _, _ = fitter.associate_fn(c.pos, u0, u1, strict=True)
            idx.update(int(i) for i in inl if W.vs[i] >= P["verif_support"])
        # the two fitted flights need not meet exactly at the hit (separate fits): the joined
        # chain starts from A's end and is refitted to both sides' detections before comparing
        ch = bf.join_at_hit(sa, sb)
        kh = len(sa.T) - 1
        variants = bf.no_hit_variants(ch, kh)
        # ... and the detections a continuous flight would pass through (one side's flight run on
        # across the hit): a phantom next to a lost flight is still testable
        for c in variants[:2]:
            inl, _, _, _ = fitter.associate_fn(c.pos, ta, tb, strict=True)
            idx.update(int(i) for i in inl if W.vs[i] >= P["verif_support"])
        idx = np.array(sorted(idx), np.int64)
        tt = W.t[idx] if len(idx) else np.zeros(0)
        nb, na = int(np.sum(tt < h - 0.02)), int(np.sum(tt > h + 0.02))
        r = {"n_before": nb, "n_after": na, "evidence": None}
        if nb >= P["hs_min_obs"] and na >= P["hs_min_obs"]:
            sp = (ch.p0, (2.0, 2.0, 2.0))
            try:
                ch, c_with = bf.refine(cam, W, None, sp, None, idx=idx, init=ch, max_nfev=80)
                variants = bf.no_hit_variants(ch, kh)
                c_wo = np.inf
                for v in variants:
                    v2, c = bf.refine(cam, W, None, sp, None, idx=idx, init=v, max_nfev=80)
                    # the bounce-instead-of-hit variant counts only if the bounce is physical
                    if all(bf.passive_contact_ok(v2, k) for k in range(1, len(v2.T) - 1)
                           if abs(v2.T[k] - h) < 0.2):
                        c_wo = min(c_wo, c)
                if np.isfinite(c_with):      # no physical no-hit path at all: capped
                    r["evidence"] = round(float(min(c_wo, c_with + 5000.0) - c_with), 1)
            except Exception:
                pass
        out[j] = r
    return out


def no_contact_score(hs: dict | None) -> float | None:
    """0..1: how strongly the ball data says there was NO racket contact at a claimed hit (from
    hit_support). None when the test does not apply (first hit, after a terminal flight). Few
    detections on either side give a neutral-to-high score; a direction change the data needs
    gives ~0. Calibrated on data/<m>/labels/hits_audit.json (see docs/BALL.md)."""
    if hs is None:
        return None
    if hs["evidence"] is None:
        return HS_MODEL["few_obs"]
    e = max(0.0, hs["evidence"])
    return round(float(HS_MODEL["top"] / (1.0 + np.exp((np.log1p(e) - np.log1p(HS_MODEL["e50"])) / HS_MODEL["s"]))), 3)


# no_contact_score calibration (hits_audit.json, 103 decided labels; docs/BALL.md "Hit support"):
# tested hits with evidence < 10 were 3 phantoms / 1 real, 10..100: 0 / 3; few detections on a
# side: 19 / 35 phantoms (the overall rate is 32 / 103)
HS_MODEL = {"e50": 10.0, "s": 0.4, "top": 0.8, "few_obs": 0.5}


def rally_samples(rec: dict, cam: Camera, rate=25.0) -> dict:
    """Per-sample track of a rally on the t = k / rate grid: u, v (source px), x, y, z (court m),
    conf, observed (a detection within one source frame), flight index. NaN / -1 where no flight."""
    k0, k1 = int(np.ceil(rec["t0"] * rate)), int(np.floor(rec["t1"] * rate))
    t = np.arange(k0, k1) / rate
    out = {c: np.full(len(t), np.nan) for c in ("u", "v", "x", "y", "z", "conf")}
    out["observed"] = np.zeros(len(t), bool)
    out["flight"] = np.full(len(t), -1)
    fps = rec["fps"]
    for j, f in enumerate(rec["flights"]):
        t1 = f["t1"]
        if f["terminal"] and "inlier_vs" in f:          # v3: no track of the dead ball
            _, t_dead, _, _ = flight_events(f, rec)
            if t_dead is not None:
                t1 = min(t1, t_dead + P["dead_tail"])
        m = (t >= f["t0"]) & (t < t1)
        if not m.any():
            continue
        X = flight_chain(f).pos(t[m])
        uv = cam.project(X)
        fr = support_frames(f)
        dfr = (np.min(np.abs(t[m][:, None] * fps - fr[None]), axis=1) if len(fr) else np.full(m.sum(), 99.0))
        out["x"][m], out["y"][m], out["z"][m] = X[:, 0], X[:, 1], X[:, 2]
        out["u"][m], out["v"][m] = uv[:, 0], uv[:, 1]
        out["conf"][m] = flight_quality(f) * 0.85 ** np.maximum(dfr - 1, 0)
        out["observed"][m] = dfr <= 1.01
        out["flight"][m] = j
    out["t"] = t
    return out


def window_frames(video: str, t0: float, t1: float, labels) -> dict:
    """Frames of the window [t0, t1) decoded exactly as the candidate detector decoded them, so a
    frame label (round(t0 * fps) + k, see iter_frames) shows the same image the candidates came
    from. Returns {label: BGR image} for the requested labels."""
    want = set(int(x) for x in labels)
    out = {}
    for fi, img in iter_frames(video, t0, t1):
        if fi in want:
            out[fi] = img.copy()
        if len(out) == len(want):
            break
    return out


def crop_sheet(video: str, items: list, out_path: str, half=90, zoom=2, cols=6, fps=50.0):
    """Contact sheet of crops. items: dicts with t, win (t0, t1) of the candidate window the time
    belongs to, c (centre px), marks [(u, v, bgr)], label."""
    tiles = []
    frames = {}
    for w in sorted(set(it["win"] for it in items)):
        labs = [int(round(it["t"] * fps)) for it in items if it["win"] == w]
        frames[w] = window_frames(video, w[0], w[1], labs)
    for it in items:
        img = frames[it["win"]][int(round(it["t"] * fps))]
        cu = int(np.clip(round(it["c"][0]), 0, img.shape[1] - 1))
        cv_ = int(np.clip(round(it["c"][1]), 0, img.shape[0] - 1))
        pad = cv2.copyMakeBorder(img, half, half, half, half, cv2.BORDER_CONSTANT, value=(40, 40, 40))
        crop = pad[cv_: cv_ + 2 * half, cu: cu + 2 * half].copy()
        crop = cv2.resize(crop, (2 * half * zoom, 2 * half * zoom), interpolation=cv2.INTER_NEAREST)
        for (u, v, col) in it.get("marks", []):
            p = (int((u - cu + half) * zoom), int((v - cv_ + half) * zoom))
            cv2.circle(crop, p, 9 * zoom, col, 1)
        cv2.putText(crop, it["label"], (4, 14), 0, 0.45, (255, 255, 255), 2)
        cv2.putText(crop, it["label"], (4, 14), 0, 0.45, (0, 0, 0), 1)
        tiles.append(crop)
    if not tiles:
        return None
    th, tw = tiles[0].shape[:2]
    rows = (len(tiles) + cols - 1) // cols
    sheet = np.full((rows * th, cols * tw, 3), 255, np.uint8)
    for i, tl in enumerate(tiles):
        r, c = divmod(i, cols)
        sheet[r * th:(r + 1) * th, c * tw:(c + 1) * tw] = tl
    cv2.imwrite(out_path, sheet)
    return out_path


# ---------------------------------------------------------------------------
# Full match: track every rally (parallel, resumable), export, spot checks
# ---------------------------------------------------------------------------

def _paths(match: str) -> dict:
    return {"video": None, "cal": os.path.join(ROOT, "data", match, "calibration.json"),
            "ann": os.path.join(ROOT, "data", match, "astra", "annotations.json"),
            "players": os.path.join(ROOT, "work", match, "players.json"),
            "ball": os.path.join(ROOT, "work", match, "ball"),
            "rallies": os.path.join(ROOT, "work", match, "ball", "rallies"),
            "out": os.path.join(ROOT, "work", match, "ball.json")}


def find_video(match: str) -> str:
    """The match video: `video.source.path` of data/<match>/match_config.json (pipeline/config.py).
    Fails when it is not configured or missing: guessing between several videos is not safe."""
    import config
    p = config.video(match)
    if p is None:
        raise SystemExit(f"[ball] {config.config_path(match)}: no video.source.path (python pipeline/run.py new --video ...)")
    if not p.exists():
        raise SystemExit(f"[ball] video of {match} not found: {p}")
    return str(p)


def load_rallies(match: str, ids=None) -> list:
    rs = json.load(open(_paths(match)["ann"]))["rallies"]
    return [r for r in rs if r.get("hits") and (not ids or r["id"] in ids)]


_W = {}          # per worker process: camera, players


def _track_job(args):
    match, rally = args
    cv2.setNumThreads(1)
    if "cam" not in _W:
        pth = _paths(match)
        _W["cam"] = Camera(json.load(open(pth["cal"])))
        _W["players"] = Players(pth["players"])
    out = os.path.join(_paths(match)["rallies"], f"{rally['id']}.json")
    try:
        rec = track_rally(rally, _W["cam"], _W["players"], match)
    except Exception as e:          # one bad rally must not stop the run
        rec = {"id": rally["id"], "error": f"{type(e).__name__}: {e}"}
        print(f"[ball] {rally['id']} FAILED: {rec['error']}", file=sys.stderr, flush=True)
    if rec is None:
        rec = {"id": rally["id"], "error": "no candidates"}
    tmp = out + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(rec, fh)
    os.replace(tmp, out)            # atomic checkpoint
    return rally["id"], rec.get("timing_s")


def track_all(match: str, workers=6, ids=None, pad=1.0, verify=True) -> None:
    """Detect (if needed) and track every Astra rally; one checkpoint file per rally in
    work/<match>/ball/rallies/<id>.json. Resumable: rallies with a checkpoint are skipped."""
    import multiprocessing as mp
    pth = _paths(match)
    os.makedirs(pth["rallies"], exist_ok=True)
    rallies = load_rallies(match, ids)
    cal = json.load(open(pth["cal"]))
    wins = [(round(r["start_s"] - pad, 2), round(r["end_s"] + pad, 2)) for r in rallies]
    detect_all(find_video(match), cal, wins, os.path.join(pth["ball"], "cands"), workers=workers)
    if verify and wins:
        # The image path needs verifier scores even for existing 3D checkpoints.
        # Only score requested windows. Leave previously fitted flights untouched.
        import ball_verify
        ball_verify.score_all(match, workers=min(workers, 4),
                              only=[window_tag(a, b) for a, b in wins])
    todo = [(match, r) for r in rallies if not os.path.exists(os.path.join(pth["rallies"], f"{r['id']}.json"))]
    # longest first: better load balance
    todo.sort(key=lambda a: -(a[1]["end_s"] - a[1]["start_s"]) * max(1, len(a[1]["hits"])))
    print(f"[ball] tracking: {len(todo)} of {len(rallies)} rallies to do", file=sys.stderr, flush=True)
    t = time.time()
    with mp.get_context("fork").Pool(workers) as pool:
        for k, (rid, ts) in enumerate(pool.imap_unordered(_track_job, todo), 1):
            print(f"[ball] done {k}/{len(todo)} {rid} ({ts} s), elapsed {time.time() - t:.0f} s",
                  file=sys.stderr, flush=True)


def _hits_job(args):
    """hit_support for an existing rally record (adds `hit_support` to its flights, in place)."""
    match, rid = args
    cv2.setNumThreads(1)
    pth = _paths(match)
    if "cam" not in _W:
        _W["cam"] = Camera(json.load(open(pth["cal"])))
    p = os.path.join(pth["rallies"], f"{rid}.json")
    rec = json.load(open(p))
    if "error" in rec:
        return rid, 0
    C = load_window_cands(match, rec["t0"], rec["t1"], _W["cam"])
    C.mark_people(load_person_boxes(match, rec["t0"], rec["t1"]))
    W = bf.WindowCands(C.fr, C.uv, C.n, C.q, C.inp.astype(float), C.fps, C.vs)
    fitter = bf.Fitter(_W["cam"], W)
    hs = hit_support(rec, fitter, W)
    for f, x in zip(rec["flights"], hs):
        f["hit_support"] = x
    with open(p + ".tmp", "w") as fh:
        json.dump(rec, fh)
    os.replace(p + ".tmp", p)
    return rid, sum(x is not None for x in hs)


def hits_all(match: str, workers=6, ids=None) -> None:
    """Add the hit-support test (hit_support) to existing rally records (track runs it itself)."""
    import multiprocessing as mp
    pth = _paths(match)
    rids = sorted(os.path.basename(p)[:-5] for p in glob.glob(os.path.join(pth["rallies"], "*.json")))
    if ids:
        rids = [r for r in rids if r in ids]
    t = time.time()
    with mp.get_context("fork").Pool(workers) as pool:
        for k, (rid, n) in enumerate(pool.imap_unordered(_hits_job, [(match, r) for r in rids]), 1):
            print(f"[ball] hits {k}/{len(rids)} {rid}: {n} tested, elapsed {time.time() - t:.0f} s",
                  file=sys.stderr, flush=True)


def _event_conf(f: dict, t: float, fps: float) -> float:
    """Trust in a contact of flight f at time t: the flight's quality, lowered when no supported
    detection lies within 0.1 s on each side (the contact is then an extrapolation)."""
    fr = support_frames(f) / fps
    q = flight_quality(f)
    before = np.any((fr >= t - 0.1) & (fr < t))
    after = np.any((fr > t) & (fr <= t + 0.1))
    return round(q * (1.0 if before and after else 0.75 if before or after else 0.4), 3)


SIDE_X = 20.0     # m: floor projections this far out are neighbouring courts (ball_image.SIDE_RUN)


def overlay_samples(match: str, rec: dict, cam: Camera, sm: dict):
    """Update only image-space columns, leaving 3D estimates and events untouched."""
    import ball_image
    import ball_sync

    # Legacy checkpoints may lack the candidate and verifier caches. In that case
    # preserve the old projection and confidence, with one run per physics flight.
    sm["image_conf"] = sm["conf"]
    sm["image_run"] = np.where(sm["flight"] < 0, np.nan, sm["flight"])
    d = _paths(match)["ball"]
    tag = window_tag(rec["t0"], rec["t1"])
    cp = os.path.join(d, "cands", f"cands_{tag}.npz")
    vp = os.path.join(d, "verif", f"verif_{tag}.npy")
    if not os.path.exists(cp) or not os.path.exists(vp):
        return
    with np.load(cp) as cache:
        candidates = cache["cands"]
    scores = np.load(vp)
    if len(candidates) != len(scores):
        raise ValueError(f"{rec['id']}: verifier cache and candidate count differ")
    rows = np.column_stack((candidates[:, :3], scores))
    fps = rec["fps"]
    frames = np.arange(round(rec["t0"] * fps), round(rec["t1"] * fps))
    if not len(frames):
        return
    def side(uv):
        # Floor point beyond SIDE_X of the centre line, in front of the camera.
        X = cam.ground(uv)
        return (np.abs(X[:, 0]) > SIDE_X) & (cam.depth(X) > 0)

    image = ball_image.image_samples(rows, frames, cam.size[1]/1080., fps, size=cam.size, side=side)
    image["t"] = frames / fps
    ball_sync.align(match, image, rec)
    idx = np.clip(np.rint(sm["t"] * fps).astype(int) - frames[0], 0, len(frames)-1)
    for k in ("u", "v", "image_conf", "image_run"):
        sm[k] = image[k][idx]


def export(match: str, rate_hz: float = 25.0) -> str:
    """Merge the rally checkpoints into work/<match>/ball.json (padel-ball/2, docs/BALL.md)."""
    import glob
    pth = _paths(match)
    cam = Camera(json.load(open(pth["cal"])))
    recs = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(pth["rallies"], "*.json")))]
    good = sorted((r for r in recs if "error" not in r), key=lambda r: r["t0"])
    cols = {"u": ("px", 1), "v": ("px", 1), "x": ("m", 0.01), "y": ("m", 0.01), "z": ("m", 0.01),
            "conf": ("", 0.01), "flight": ("", 1), "image_conf": ("", 0.01), "image_run": ("", 1)}
    group = {"rate_hz": rate_hz, "columns": {k: {"unit": u, "scale": sc} for k, (u, sc) in cols.items()},
             "spans": [], "source": "cv"}
    events, flights, rallies = [], [], []
    last_t1 = -1e9

    def q(a, sc):
        return [None if not np.isfinite(v) else int(round(v / sc)) for v in a]

    for r in good:
        sm = rally_samples(r, cam, rate_hz)
        overlay_samples(match, r, cam, sm)
        keep = sm["t"] >= last_t1 - 1e-9            # padded windows of close rallies may overlap
        if keep.any():
            i0 = int(np.argmax(keep))
            n = len(sm["t"]) - i0
            data = {k: q(sm[k][i0:], sc) for k, (_, sc) in cols.items() if k != "flight"}
            fl = sm["flight"][i0:]
            data["flight"] = [None if j < 0 else int(j) for j in fl]
            for k in ("x", "y", "z", "conf"):
                data[k] = [None if fl[i] < 0 else v for i, v in enumerate(data[k])]
            group["spans"].append({"t0": round(float(sm["t"][i0]), 3), "n": int(n), "rally_id": r["id"],
                                   "data": {"ball": data}})
            last_t1 = float(sm["t"][-1]) + 1.0 / rate_hz
        fps = r["fps"]
        for j, f in enumerate(r["flights"]):
            ch = flight_chain(f)
            fid = f"{r['id']}.{j}"
            v3 = "inlier_vs" in f
            if v3:
                cs, t_dead, f["outcome"], f["first_bounce_in"] = flight_events(f, r)
            else:
                is_serve = f["shot_type"] == "serve"
                cs, f["outcome"], f["first_bounce_in"] = flight_outcome(ch, f["side"], is_serve,
                                                                       float(ch.p0[0]) if is_serve else None, f["terminal"])
                t_dead = None
                for c in cs:
                    c["conf"], c["evidence"] = _event_conf(f, c["t"], fps), None
            f["contacts"] = [{"type": c["type"], "kind": c["kind"], "t": round(c["t"], 3),
                              "pos": [round(float(v), 3) for v in c["pos"]],
                              "v_in": [round(float(v), 2) for v in c["v_in"]],
                              "v_out": [round(float(v), 2) for v in c["v_out"]],
                              "conf": c["conf"], "evidence": c["evidence"],
                              **{k: c[k] for k in ("wall", "in", "before_hit") if k in c}} for c in cs]
            p0 = ch.p0
            events.append({"type": "hit", "t": round(f["t0"], 3), "court": [round(float(p0[0]), 2), round(float(p0[1]), 2)],
                           "z": round(float(p0[2]), 2), "px": [round(float(v), 1) for v in cam.project(p0[None])[0]],
                           "player": f["hitter"], "shot_type": f["shot_type"],
                           "conf": _event_conf(f, f["t0"], fps), "rms_px": f["rms_px"],
                           "ext": {"rally_id": r["id"], "flight": fid, "t_astra": f["t_anchor"]}})
            hs = f.get("hit_support")
            if "hit_support" in f:
                events[-1]["ext"]["no_contact_score"] = no_contact_score(hs)
                events[-1]["ext"]["hit_support"] = hs
            for c in f["contacts"]:
                X = np.array(c["pos"])
                e = {"type": c["type"], "t": c["t"], "court": [round(float(X[0]), 2), round(float(X[1]), 2)],
                     "z": round(float(X[2]), 2), "px": [round(float(v), 1) for v in cam.project(X[None])[0]],
                     "conf": c["conf"], "v_in": c["v_in"], "v_out": c["v_out"],
                     "rms_px": f["rms_px"], "ext": {"rally_id": r["id"], "flight": fid, "kind": c["kind"]}}
                if c["evidence"] is not None:
                    e["ext"]["evidence"] = c["evidence"]
                if c["type"] == "wall":
                    e["wall"] = c["wall"]
                if "in" in c:
                    e["in"] = c["in"]
                if c.get("before_hit"):
                    e["ext"]["before_hit"] = True     # own-side bounce of the incoming ball
                events.append(e)
            flights.append({"id": fid, "rally_id": r["id"], "index": f["index"], "hitter": f["hitter"],
                            "shot_type": f["shot_type"], "side": f["side"], "t0": round(f["t0"], 3),
                            "t1": round(f["t1"], 3), "t_astra": f["t_anchor"], "terminal": f["terminal"],
                            "contacts": [c["kind"] for c in f["contacts"]], "outcome": f["outcome"],
                            "t_dead": None if t_dead is None else round(float(t_dead), 3),
                            "ray_s": f.get("ray_s"), "energy_gain": f.get("energy_gain"),
                            **({"hit_support": f["hit_support"], "no_contact_score": no_contact_score(f["hit_support"])}
                               if "hit_support" in f else {}),
                            "first_bounce_in": f["first_bounce_in"], "quality": round(flight_quality(f), 3),
                            "n_inliers": f["n_inliers"], "n_frames": f["n_frames"], "rms_px": f["rms_px"],
                            "margin": f["margin"], "chain": f["chain"]})
        rallies.append({"id": r["id"], "t0": r["t0"], "t1": r["t1"], "quality": r["quality"],
                        "flights": len(r["flights"]), "timing_s": r.get("timing_s")})
    for r in recs:
        if "error" in r:
            rallies.append({"id": r["id"], "error": r["error"], "quality": 0.0})
    events.sort(key=lambda e: e["t"])
    doc = {"schema": "padel-ball/2", "match_id": match, "version": VERSION, "group": group, "events": events,
           "flights": flights, "rallies": sorted(rallies, key=lambda r: r.get("t0", 0)),
           "windows": [{"t0": r["t0"], "t1": r["t1"]} for r in good]}
    with open(pth["out"], "w") as fh:
        json.dump(doc, fh, separators=(",", ":"))
    return pth["out"]


def rally_contacts(rec: dict, cam: Camera) -> list:
    """Every reported contact of a rally record (v3: live contacts with conf/evidence; v2: all)."""
    out = []
    for j, f in enumerate(rec["flights"]):
        if "inlier_vs" in f:
            cs = flight_events(f, rec)[0]
        else:
            cs = [dict(c, conf=_event_conf(f, c["t"], rec["fps"]), evidence=None) for c in f["contacts"]]
        for c in cs:
            out.append(dict(c, flight=j))
    return out


def check_rally(match: str, rid: str, out_dir: str, n=12, seed=0, rec_dir=None) -> list:
    """Eye check of one tracked rally (docs/BALL.md, Accuracy): check_<rid>_s.jpg, crops at n random
    25 Hz samples with conf >= 0.5 (red ring: the track); check_<rid>_e.jpg, a 3-frame strip
    (t - 0.06, t, t + 0.06 s) at every reported contact, labelled kind, conf and evidence. A JSON
    key lists the items in order."""
    pth = _paths(match)
    cam = Camera(json.load(open(pth["cal"])))
    rec = json.load(open(os.path.join(rec_dir or pth["rallies"], f"{rid}.json")))
    sm = rally_samples(rec, cam)
    ok = np.nonzero((sm["conf"] >= 0.5) & (sm["u"] > 0) & (sm["u"] < 1920) & (sm["v"] > 0) & (sm["v"] < 1080))[0]
    rng = np.random.default_rng(seed)
    pick = sorted(rng.choice(ok, min(n, len(ok)), replace=False)) if len(ok) else []
    win = (rec["t0"], rec["t1"])
    items = [dict(t=float(sm["t"][i]), win=win, c=(sm["u"][i], sm["v"][i]), marks=[(sm["u"][i], sm["v"][i], (0, 0, 255))],
                  label=f"S{k} {sm['t'][i]:.2f} c{sm['conf'][i]:.2f}") for k, i in enumerate(pick)]
    ev = []
    for k, c in enumerate(rally_contacts(rec, cam)):
        t = round(c["t"] * 50) / 50
        uv = cam.project(np.array(c["pos"])[None])[0]
        if not (win[0] + 0.1 <= t < win[1] - 0.1):
            continue
        lab = f"E{k} {c['t']:.2f} {c['kind']}{' in' if c.get('in') else ''} c{c['conf']:.2f}"
        if c.get("evidence") is not None:
            lab += f" e{c['evidence']:.0f}"
        for d in (-0.06, 0.0, 0.06):
            ev.append(dict(t=t + d, win=win, c=uv, marks=[(uv[0], uv[1], (0, 255, 255))],
                           label=lab if d == 0 else f"{d:+.2f}"))
    os.makedirs(out_dir, exist_ok=True)
    video = find_video(match)
    outs = [crop_sheet(video, items, os.path.join(out_dir, f"check_{rid}_s.jpg"), half=60, zoom=2, cols=6),
            crop_sheet(video, ev, os.path.join(out_dir, f"check_{rid}_e.jpg"), half=50, zoom=2, cols=6)]
    return [o for o in outs if o]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["track", "hits", "export", "check"])
    ap.add_argument("--match", default="court7_2026-12-16")
    ap.add_argument("--rallies", nargs="*", help="Astra rally ids (default: all)")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--skip-verifier", action="store_true",
                    help="track without computing missing CNN scores (faster, physics-only fallback)")
    ap.add_argument("--out", default=os.path.join(ROOT, "work", "ball_check", "v3"))
    ap.add_argument("--rec-dir", help="rally records to check (default work/<match>/ball/rallies)")
    a = ap.parse_args(argv)
    if a.cmd == "track":
        track_all(a.match, a.workers, a.rallies, verify=not a.skip_verifier)
    elif a.cmd == "hits":
        hits_all(a.match, a.workers, a.rallies)
    elif a.cmd == "export":
        print(export(a.match))
    else:
        for rid in a.rallies or []:
            print(*check_rally(a.match, rid, a.out, rec_dir=a.rec_dir), sep="\n")


if __name__ == "__main__":
    main()
