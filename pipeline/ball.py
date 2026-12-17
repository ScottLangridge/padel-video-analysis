#!/usr/bin/env python3
"""Ball tracking (stage `ball`): candidates -> 2D tracklets -> 3D ballistic segments -> events.

Method (details, parameters and measured accuracy: docs/BALL.md)

  1. Candidates, every source frame (50 fps, full resolution). The ball is the only small object
     that moves fast: a symmetric 3-frame difference on the green channel,
     d_t = min(|g_t - g_{t-1}|, |g_t - g_{t+1}|), keeps what is in frame t but neither in t-1
     nor in t+1 (no ghosts). Pixels above a threshold are grouped on a 4x4 grid into blobs
     (much faster than connected components on the full frame). A blob is kept when its size
     is ball-like; its centre is the difference-weighted centroid. Search region: the court
     volume plus the air above it to 6 m, from the calibration.
  2. 2D tracklets: seeds are three candidates in consecutive frames with near-constant
     velocity; each seed grows frame by frame with a local quadratic predictor and a gate that
     scales with speed, allowing short gaps. This links the obvious pieces of flight.
  3. 3D ballistic segments: between two contacts the ball is a projectile with gravity and air
     drag. With linear drag (a = g - c v) the position is LINEAR in the six unknowns (p0, v0):
         X(t) = p0 + v0 phi(t) + g psi(t),   phi = (1 - e^(-c t)) / c,   psi = (t - phi) / c
     and the camera constraint (x_n * R3 - R1) . X + (x_n t3 - t1) = 0 is linear in X, so a
     segment is fitted by weighted linear least squares on undistorted, normalised image points
     (c = k * speed, k = 0.5 rho Cd A / m, refined in two passes; depth-weighted so the error is
     in pixels). Gravity fixes the metric scale: one camera is enough to recover 3D. Segments
     are grown from tracklets in 3D (prediction gate on ALL candidates, outliers trimmed), so
     false positives that do not fall under gravity inside the court are rejected.
  4. Events at the junctions of consecutive segments (the 3D point where the incoming and
     outgoing curves meet): bounce (z ~ 0, vz flips up), wall (x = +-5 or y = +-10 with the
     normal velocity flipping), net (y ~ 0, low), hit (anything else: a direction change in the
     air, usually near a player). Bounce junctions are refitted jointly with the contact on the
     floor (z = 0), which pins the bounce position and both segments' depth.
  5. Audio (optional): sharp onsets in the 16 kHz track; the audio/video offset is estimated by
     cross-correlating onset times with event times, then event times snap to the nearest onset.

Outputs (work/<match>/ball/)
  cands_<t0>_<t1>.npz      raw candidates of a window (cache)
  track_<t0>_<t1>.json     segments (3D params), per-frame track, events
The fusion stage turns these into tracks.json group `ball` and match events.

Usage
  python pipeline/ball.py --t0 1251 --t1 1281            # one window
  python pipeline/ball.py --rallies work/rallies_candidates.csv   # all rally windows
"""

from __future__ import annotations

import argparse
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
VERSION = "0.1"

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
    max_in_person=0.5,                        # max fraction of a segment's inliers inside person boxes                         # m: no play within this distance of the camera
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
    nn = np.concatenate([n[:, 0], n[:, 1]])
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
            cand = cand[~used[cand]]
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
                or not plausible(tr, prm) or C.inp[tr.idx].mean() > prm["max_in_person"]):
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
# 4. Junctions, joint refit, events
# ---------------------------------------------------------------------------

def _rows(cam: Camera, n: np.ndarray, w: np.ndarray):
    """Per-observation linear rows: r . X = rhs0 for both image axes. Returns (r (2N,3), rhs0 (2N,), w (2N,))."""
    R, tv = cam.R, cam.tvec
    rs, cs = [], []
    for k in (0, 1):
        rs.append(R[k][None, :] - n[:, k:k + 1] * R[2][None, :])
        cs.append(-(tv[k] - n[:, k] * tv[2]))
    return np.vstack(rs), np.concatenate(cs), np.concatenate([w, w])


def joint_fit(cam: Camera, tA, nA, tB, nB, tb: float, cA: float, cB: float, plane=None, wA=None, wB=None):
    """Two segments meeting at a contact point Pb at time tb (shared position, velocities free).
    plane: None (contact in the air: a hit), or (axis, value) to pin one coordinate of Pb
    (('z', 0) floor bounce, ('x', +-5) side wall, ('y', +-10) back wall). Linear in the unknowns.
    Returns (Pb, vA_at_tb, vB_at_tb, rms_px)."""
    wA = np.ones(len(tA)) if wA is None else wA
    wB = np.ones(len(tB)) if wB is None else wB
    ax = {"x": 0, "y": 1, "z": 2}[plane[0]] if plane else None
    free = [i for i in range(3) if i != ax]
    blocks, rhs, ws = [], [], []
    for seg, (t, n, w, c) in enumerate(((tA, nA, wA, cA), (tB, nB, wB, cB))):
        if len(t) == 0:
            continue
        phi, psi = basis(np.asarray(t) - tb, c)
        r, r0, ww = _rows(cam, n, w)
        phi2, psi2 = np.r_[phi, phi], np.r_[psi, psi]
        row = np.zeros((len(r), len(free) + 6))
        row[:, :len(free)] = r[:, free]
        row[:, len(free) + 3 * seg: len(free) + 3 * seg + 3] = phi2[:, None] * r
        b = r0 - psi2 * (r @ G)
        if ax is not None:
            b = b - r[:, ax] * plane[1]
        blocks.append(row); rhs.append(b); ws.append(ww)
    A = np.vstack(blocks); b = np.concatenate(rhs); W = np.concatenate(ws)
    sol = None
    for _ in range(2):                              # depth reweighting -> pixel error
        sol = _wls(A, b, W)
        Pb = np.zeros(3)
        Pb[free] = sol[:len(free)]
        if ax is not None:
            Pb[ax] = plane[1]
        vA, vB = sol[len(free):len(free) + 3], sol[len(free) + 3:]
        trA, trB = Traj(tb, Pb, vA, cA), Traj(tb, Pb, vB, cB)
        dA = cam.depth(trA.pos(tA)) if len(tA) else np.zeros(0)
        dB = cam.depth(trB.pos(tB)) if len(tB) else np.zeros(0)
        W = np.concatenate([np.r_[wA, wA] / np.maximum(np.r_[dA, dA], 0.5) if len(tA) else np.zeros(0),
                            np.r_[wB, wB] / np.maximum(np.r_[dB, dB], 0.5) if len(tB) else np.zeros(0)])
    e = np.r_[reproj_err(cam, trA, tA, nA) if len(tA) else np.zeros(0),
              reproj_err(cam, trB, tB, nB) if len(tB) else np.zeros(0)]
    return Pb, vA, vB, float(np.sqrt(np.mean(e ** 2))), trA, trB


@dataclass
class Event:
    type: str            # hit | bounce | wall | net | unknown
    t: float
    pos: np.ndarray      # court metres
    px: np.ndarray       # source px
    conf: float
    wall: str | None = None
    v_in: np.ndarray | None = None
    v_out: np.ndarray | None = None
    rms: float = 0.0
    ext: dict = field(default_factory=dict)


def classify_contact(P_: np.ndarray, vin: np.ndarray, vout: np.ndarray, prm=P):
    """Physical type of a contact from its position and the velocity change."""
    x, y, z = P_
    if z < prm["bounce_z"] and vin[2] < 0.5 and vout[2] > 0.3:
        return "bounce", None
    if abs(y) < prm["net_y"] and z < NET_H + 0.15 and np.sign(vout[1]) != np.sign(vin[1]) and abs(vout[1]) < 4:
        return "net", None
    if abs(x) > HW - prm["wall_margin"] and np.sign(vin[0]) == np.sign(x) and np.sign(vout[0]) != np.sign(x):
        return "wall", ("side_glass" if abs(y) > 6 else "side_mesh")
    if abs(y) > HL - prm["wall_margin"] and np.sign(vin[1]) == np.sign(y) and np.sign(vout[1]) != np.sign(y):
        return "wall", "back_glass"
    return "hit", None


def link_segments(C: Cands, cam: Camera, segs: list, prm=P, max_gap=0.5):
    """Find contacts between consecutive segments, refit each pair jointly with the contact
    constrained to the right surface, and return (segments, events)."""
    events = []
    for i in range(len(segs) - 1):
        A, B = segs[i], segs[i + 1]
        if B.t0 - A.t1 > max_gap:
            continue
        ts = np.arange(A.t1 - 0.1, B.t0 + 0.1, 0.002)
        ts = ts[(ts >= A.t0) & (ts <= B.t1)] if len(ts) else ts
        if len(ts) == 0:
            continue
        dist = np.linalg.norm(A.pos(ts) - B.pos(ts), axis=1)
        k = int(np.argmin(dist))
        tj = float(ts[k])
        Pj = 0.5 * (A.pos(tj)[0] + B.pos(tj)[0])
        pxd = np.linalg.norm(cam.project(A.pos(tj)) - cam.project(B.pos(tj)))
        if dist[k] > 1.2 and pxd > 30:
            continue
        typ, wall = classify_contact(Pj, A.vel(tj)[0], B.vel(tj)[0], prm)
        plane = {"bounce": ("z", 0.0), "net": None, "hit": None}.get(typ)
        if typ == "wall":
            plane = ("x", np.sign(Pj[0]) * HW) if wall != "back_glass" else ("y", np.sign(Pj[1]) * HL)
        # joint refit: scan the contact time around tj, keep the best
        tA, tB = C.fr[A.idx] / C.fps, C.fr[B.idx] / C.fps
        best = None
        lo = max(tA.max() - 0.04, tj - 0.06) if typ != "hit" else tj - 0.04
        hi = min(tB.min() + 0.04, tj + 0.06) if typ != "hit" else tj + 0.04
        for tb in np.arange(min(lo, hi), max(lo, hi) + 1e-9, 0.002):
            mA, mB = tA <= tb + 1e-9, tB >= tb - 1e-9
            if mA.sum() < 4 or mB.sum() < 4:
                continue
            r = joint_fit(cam, tA[mA], C.n[A.idx[mA]], tB[mB], C.n[B.idx[mB]], tb, A.c, B.c, plane)
            if best is None or r[3] < best[1][3]:
                best = (tb, r)
        if best is None:
            continue
        tb, (Pb, vA, vB, rms, trA, trB) = best
        # accept the constrained fit only if it explains the data about as well as the free fits
        if rms > max(A.rms, B.rms) * 1.6 + 0.8:
            typ2 = typ
            plane = None
            if typ in ("bounce", "wall"):
                typ2 = "unknown"
            r = joint_fit(cam, tA[tA <= tj], C.n[A.idx[tA <= tj]], tB[tB >= tj], C.n[B.idx[tB >= tj]], tj, A.c, B.c, None) \
                if (tA <= tj).sum() >= 4 and (tB >= tj).sum() >= 4 else None
            if r is None:
                continue
            Pb, vA, vB, rms, trA, trB = r
            tb = tj
            typ = typ2
        # adopt the jointly fitted segments (keep their time span and inliers)
        for old, new in ((A, trA), (B, trB)):
            old.tref, old.p0, old.v0 = new.tref, new.p0.copy(), new.v0.copy()
        conf = float(np.clip(1.0 - rms / 4.0, 0.1, 1.0))
        events.append(Event(typ, float(tb), Pb.copy(), cam.project(Pb[None])[0], conf,
                            wall=None if typ != "wall" else (wall or "unknown"),
                            v_in=vA.copy(), v_out=vB.copy(), rms=rms))
    return segs, events


def infer_open_ends(C: Cands, cam: Camera, segs: list, events: list, boxes, prm=P, horizon=0.5):
    """Events at segment ends that no junction explains. The trajectory is extrapolated (at most
    `horizon` s, or until the neighbouring segment starts): falling to the floor -> bounce; coming
    within reach of a player (court distance from the feet of a person box) at a hittable height ->
    hit (the ball usually disappears into the player around a hit). Reaching a wall ends the search
    without an event. Low confidence (`ext.inferred`)."""
    linked = set()
    for e in events:
        for k, sg in enumerate(segs):
            if abs(e.t - sg.t1) < 0.2 and e.t >= sg.t1 - 0.06:
                linked.add((k, 1))
            if abs(e.t - sg.t0) < 0.2 and e.t <= sg.t0 + 0.06:
                linked.add((k, 0))
    out = []
    bt = boxes[:, 0] if boxes is not None and len(boxes) else None
    if bt is not None:      # players' court positions: box bottom centre on the ground
        feet = cam.ground(np.c_[(boxes[:, 1] + boxes[:, 3]) / 2, boxes[:, 4]])[:, :2]
    for k, sg in enumerate(segs):
        for end in (1, 0):
            if (k, end) in linked:
                continue
            direction = 1 if end else -1
            t_edge = sg.t1 if end else sg.t0
            nb = segs[k + 1].t0 if end and k + 1 < len(segs) else (segs[k - 1].t1 if not end and k > 0 else None)
            lim = horizon if nb is None else min(horizon, abs(nb - t_edge))
            ts = t_edge + direction * np.arange(0.0, lim + 1e-9, 0.01)
            X = sg.pos(ts)
            found = None
            for i in range(1, len(ts)):
                x, y, z = X[i]
                if z <= 0.0 and end:        # only falling into the floor going forward in time
                    found = ("bounce", ts[i], np.array([x, y, 0.0]), None)
                    break
                if z <= 0.0:
                    break
                if z > 4.0 and (abs(x) >= HW or abs(y) >= HL):
                    break                   # over the enclosure: out of play, not a wall
                if abs(x) >= HW or abs(y) >= HL:
                    # an extrapolated wall contact was wrong in most checks (short segments at the
                    # side walls, people behind the glass): stop without an event
                    break
                if bt is not None and 0.2 < z < prm["hit_max_z"]:
                    lo, hi = np.searchsorted(bt, ts[i] - 0.11), np.searchsorted(bt, ts[i] + 0.11)
                    if hi > lo and np.min(np.hypot(feet[lo:hi, 0] - x, feet[lo:hi, 1] - y)) < prm["hit_reach"]:
                        found = ("hit", ts[i], X[i].copy(), None)
                        break
            if found is None:
                continue
            typ, t, P_, wall = found
            if not (C.f0 / C.fps <= t <= (C.f1 - 1) / C.fps):
                continue                    # outside the window: the next window will see it
            v = sg.vel(t)[0]
            e = Event(typ, float(t), P_, cam.project(P_[None])[0], 0.35, wall=wall,
                      v_in=v if end else None, v_out=None if end else v, rms=sg.rms,
                      ext={"inferred": True, "extrapolated_s": round(abs(t - t_edge), 3)})
            out.append(e)
    allev = sorted(events + out, key=lambda e: e.t)
    return allev


def per_frame(C: Cands, cam: Camera, segs: list, events: list, f0: int, f1: int, prm=P):
    """Dense per-frame track [f0, f1): u, v, x, y, z, conf (NaN where unknown)."""
    nF = f1 - f0
    out = np.full((nF, 6), np.nan)
    obs = np.zeros(nF, bool)
    owner = np.full(nF, -1)
    for si, s in enumerate(segs):
        fa = int(np.ceil(s.t0 * C.fps)); fb = int(np.floor(s.t1 * C.fps))
        # extend to the contact time of a linked junction
        for e in events:
            lim = 0.55 if e.ext.get("inferred") else 0.15
            if abs(e.t - s.t1) < lim and e.t > s.t1:
                fb = int(np.floor(e.t * C.fps))
            if abs(e.t - s.t0) < lim and e.t < s.t0:
                fa = int(np.ceil(e.t * C.fps))
        fr = np.arange(max(fa, f0), min(fb, f1 - 1) + 1)
        if len(fr) == 0:
            continue
        X = s.pos(fr / C.fps)
        uv = cam.project(X)
        inl = np.zeros(len(fr), bool)
        fi = C.fr[s.idx]
        inl[np.isin(fr, fi)] = True
        # distance (frames) to the nearest inlier -> confidence
        dist = np.min(np.abs(fr[:, None] - fi[None, :]), axis=1)
        conf = np.clip(1.0 - s.rms / 5.0, 0.3, 1.0) * 0.85 ** dist
        k = fr - f0
        better = (owner[k] < 0) | (conf > out[k, 5])
        out[k[better]] = np.c_[uv, X, conf][better]
        owner[k[better]] = si
        obs[k[better]] = inl[better]
    return out, obs


# ---------------------------------------------------------------------------
# 5. Audio: onsets, audio/video offset, event time snapping
# ---------------------------------------------------------------------------

SPEED_OF_SOUND = 343.0


def audio_onsets(wav: str, t0: float, t1: float, hop_s=0.002, k=6.0):
    """Sharp high-frequency onsets (ball/racket/floor/glass impacts) in [t0, t1).
    Returns (times (s), strengths (normalised))."""
    import soundfile as sf
    from scipy import signal
    sr = sf.info(wav).samplerate
    a, b = max(0, int((t0 - 0.5) * sr)), int((t1 + 0.5) * sr)
    y, sr = sf.read(wav, start=a, stop=b, dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    sos = signal.butter(4, 1500, "highpass", fs=sr, output="sos")
    yh = signal.sosfilt(sos, y)
    hop = max(1, int(hop_s * sr))
    nfft = 256
    _, tt, Z = signal.stft(yh, fs=sr, nperseg=nfft, noverlap=nfft - hop, boundary=None, padded=False)
    mag = np.log1p(100 * np.abs(Z))
    flux = np.maximum(mag[:, 1:] - mag[:, :-1], 0).sum(axis=0)
    tt = tt[1:] + a / sr
    win = int(1.5 / hop_s) | 1
    from scipy.ndimage import median_filter
    med = median_filter(flux, win, mode="nearest")
    mad = median_filter(np.abs(flux - med), win, mode="nearest")
    peaks, _ = signal.find_peaks(flux, height=med + k * (mad + 1e-6), distance=int(0.06 / hop_s))
    keep = (tt[peaks] >= t0) & (tt[peaks] < t1)
    peaks = peaks[keep]
    # the STFT frame time is the window centre; the onset is the start of the energy rise
    times = tt[peaks] - 0.5 * nfft / sr + hop / sr
    s = flux[peaks] / (np.percentile(flux, 99.5) + 1e-9)
    return times, s


def sound_delay(cam_C: np.ndarray, pos: np.ndarray) -> float:
    """Propagation delay from an event at court position pos to the camera microphone."""
    return float(np.linalg.norm(np.asarray(pos) - cam_C) / SPEED_OF_SOUND)


def estimate_av_offset(events: list, onset_t: np.ndarray, cam_C, search=0.3, sigma=0.012):
    """Audio/video offset delta (s) with t_audio = t_video + delta + distance / c, from the event
    times seen in video against the onsets heard. Returns (delta, score, n_matched)."""
    if len(events) < 3 or len(onset_t) < 3:
        return 0.0, 0.0, 0
    tv = np.array([e.t + sound_delay(cam_C, e.pos) for e in events])
    best = (0.0, -1.0, 0)
    for d in np.arange(-search, search + 1e-9, 0.001):
        diff = onset_t[None, :] - (tv[:, None] + d)
        m = np.min(np.abs(diff), axis=1)
        score = float(np.sum(np.exp(-0.5 * (m / sigma) ** 2)))
        if score > best[1]:
            best = (float(d), score, int(np.sum(m < 2.5 * sigma)))
    return best


def snap_events(events: list, onset_t: np.ndarray, onset_s: np.ndarray, delta: float, cam_C, tol=0.03):
    """Move each event's time to its audio onset (minus offset and propagation) when one is within
    tol; record the shift. Returns the number snapped."""
    n = 0
    for e in events:
        if len(onset_t) == 0:
            break
        ta = e.t + delta + sound_delay(cam_C, e.pos)
        j = int(np.argmin(np.abs(onset_t - ta)))
        if abs(onset_t[j] - ta) < tol:
            shift = float(onset_t[j] - ta)
            e.ext["t_video"] = round(e.t, 4)
            e.ext["audio_shift"] = round(shift, 4)
            e.ext["onset_strength"] = round(float(onset_s[j]), 3)
            e.t = e.t + shift
            e.conf = min(1.0, e.conf + 0.15)
            n += 1
    return n


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

def track(C: Cands, cam: Camera, prm=P, boxes=None):
    """Candidates -> (segments, events)."""
    trs = build_tracklets(C, prm)
    segs = build_segments(C, cam, trs, prm)
    segs = resolve_overlaps(C, cam, segs, prm)
    segs = [s for s in segs if _keep_segment(s, prm)]
    segs, events = link_segments(C, cam, segs, prm)
    events = infer_open_ends(C, cam, segs, events, boxes, prm)
    return segs, events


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


def process_window(video: str, cal: dict, t0: float, t1: float, out_dir: str, wav: str | None,
                   prm=P, fps=50.0, force_detect=False, log=True, person_paths=None) -> dict:
    cam = Camera(cal)
    os.makedirs(out_dir, exist_ok=True)
    tag = f"{t0:08.2f}_{t1:08.2f}"
    cpath = os.path.join(out_dir, f"cands_{tag}.npz")
    timing = {}
    if os.path.exists(cpath) and not force_detect:
        arr = np.load(cpath)["cands"]
    else:
        region = search_region(cal, cam, prm["sky_z"])
        t = time.time()
        arr = detect_candidates(iter_frames(video, t0, t1), region, prm, log_every=500 if log else 0)
        timing["detect_s"] = round(time.time() - t, 1)
        np.savez_compressed(cpath, cands=arr, fields=np.array(CAND_FIELDS))
    t = time.time()
    C = Cands(arr, cam, fps)
    boxes = load_person_boxes(os.path.basename(os.path.dirname(out_dir.rstrip("/"))), t0, t1, person_paths)
    C.mark_people(boxes)
    if boxes is not None:
        boxes = boxes[np.argsort(boxes[:, 0])]
    segs, events = track(C, cam, prm, boxes)
    timing["track_s"] = round(time.time() - t, 1)
    # audio
    av = None
    if wav and os.path.exists(wav):
        ot, os_ = audio_onsets(wav, t0, t1)
        d, score, nm = estimate_av_offset(events, ot, cam.C)
        av = {"offset_s": round(d, 4), "score": round(score, 2), "matched": nm, "events": len(events),
              "onsets": len(ot)}
        if prm.get("av_offset") is not None:
            d = prm["av_offset"]
            av["offset_used_s"] = d
        av["snapped"] = snap_events(events, ot, os_, d, cam.C)
    f0, f1 = int(round(t0 * fps)), int(round(t1 * fps))
    trk, obs = per_frame(C, cam, segs, events, f0, f1, prm)
    res = {
        "version": VERSION, "t0": t0, "t1": t1, "fps": fps, "timing": timing, "audio": av,
        "person_boxes": 0 if boxes is None else int(len(boxes)),
        "segments": [{"t0": round(s.t0, 3), "t1": round(s.t1, 3), "tref": round(s.tref, 4),
                      "p0": _r(s.p0, 4), "v0": _r(s.v0, 4), "c": round(s.c, 4),
                      "n": int(len(s.idx)), "rms_px": round(s.rms, 2)} for s in segs],
        "events": [{"type": e.type, "t": round(e.t, 3), "court": _r(e.pos[:2], 3), "z": round(float(e.pos[2]), 3),
                    "px": _r(e.px, 1), "conf": round(e.conf, 2), "wall": e.wall,
                    "v_in": _r(e.v_in, 2), "v_out": _r(e.v_out, 2), "rms_px": round(e.rms, 2),
                    "ext": e.ext} for e in events],
        "track": {"t0": f0 / fps, "rate_hz": fps, "n": f1 - f0,
                  "u": _nan_list(trk[:, 0], 1), "v": _nan_list(trk[:, 1], 1),
                  "x": _nan_list(trk[:, 2], 3), "y": _nan_list(trk[:, 3], 3), "z": _nan_list(trk[:, 4], 3),
                  "conf": _nan_list(trk[:, 5], 2), "observed": [int(b) for b in obs]},
    }
    with open(os.path.join(out_dir, f"track_{tag}.json"), "w") as fh:
        json.dump(res, fh)
    if log:
        ne = {k: sum(1 for e in events if e.type == k) for k in ("hit", "bounce", "wall", "net", "unknown")}
        cov = float(np.isfinite(trk[:, 0]).mean())
        print(f"[ball] {t0:.1f}-{t1:.1f}: {len(arr)} cands, {len(segs)} segments, coverage {cov:.0%}, "
              f"events {ne}, audio {av}, timing {timing}", file=sys.stderr)
    return res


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


def rally_windows(csv_path: str, pad=2.0, min_dur=4.0):
    import csv
    out = []
    with open(csv_path) as fh:
        for row in csv.DictReader(fh):
            a, b = float(row["start"]) - pad, float(row["end"]) + pad
            if b - a >= min_dur:
                out.append((max(0.0, a), b))
    return out


def export(match: str, rate_hz: float = 25.0) -> str:
    """Merge every work/<match>/ball/track_*.json into work/<match>/ball.json:
    `group` is a docs/SCHEMA.md §10 track group (`ball`, columns u, v, x, y, z, conf, quantised,
    one span per window, sampled at rate_hz) and `events` the detected contacts (cv source)."""
    import glob
    d = os.path.join(ROOT, "work", match, "ball")
    files = sorted(glob.glob(os.path.join(d, "track_*.json")))
    wins = [json.load(open(f)) for f in files]
    wins.sort(key=lambda r: r["t0"])
    cols = {"u": ("px", 1), "v": ("px", 1), "x": ("m", 0.01), "y": ("m", 0.01), "z": ("m", 0.01),
            "conf": ("", 0.01)}
    group = {"rate_hz": rate_hz, "columns": {k: {"unit": u, "scale": sc} for k, (u, sc) in cols.items()},
             "spans": [], "source": "cv"}
    events = []
    last_t1 = -1e9
    for r in wins:
        T = r["track"]
        step = max(1, int(round(T["rate_hz"] / rate_hz)))
        t0 = T["t0"]
        if t0 < last_t1:                      # overlapping windows: skip the overlap
            skip = int(np.ceil((last_t1 - t0) * T["rate_hz"] / step)) * step
        else:
            skip = 0
        idx = list(range(skip, T["n"], step))
        if not idx:
            continue
        data = {}
        for k, (_, sc) in cols.items():
            data[k] = [None if T[k][i] is None else int(round(T[k][i] / sc)) for i in idx]
        group["spans"].append({"t0": round(t0 + skip / T["rate_hz"], 3), "n": len(idx), "data": {"ball": data}})
        last_t1 = t0 + T["n"] / T["rate_hz"]
        for e in r["events"]:
            if not any(abs(e["t"] - o["t"]) < 0.02 and e["type"] == o["type"] for o in events):
                events.append(e)
    events.sort(key=lambda e: e["t"])
    out = os.path.join(ROOT, "work", match, "ball.json")
    with open(out, "w") as fh:
        json.dump({"schema": "padel-ball/1", "match_id": match, "version": VERSION, "group": group,
                   "events": events, "windows": [{"t0": r["t0"], "t1": r["t1"], "audio": r.get("audio"),
                                                   "segments": len(r["segments"])} for r in wins]}, fh)
    return out


def render(video: str, track_json: str, out_mp4: str, scale=0.5, fps_out=25, trail=12):
    """Annotated check video of one window: ball (red = observed, yellow = interpolated), a short
    trail, height label, and event markers (B bounce, H hit, W wall, N net; hollow = inferred)."""
    r = json.load(open(track_json))
    T = r["track"]
    rate = T["rate_hz"]
    step = max(1, int(round(rate / fps_out)))
    w, h = int(1920 * scale), int(1080 * scale)
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
           "-r", str(fps_out), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
           "-pix_fmt", "yuv420p", out_mp4]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    col = {"bounce": (0, 200, 0), "hit": (255, 80, 0), "wall": (200, 0, 200), "net": (0, 0, 0), "unknown": (0, 200, 200)}
    f0 = int(round(T["t0"] * rate))
    for fi, img in iter_frames(video, r["t0"], r["t1"]):
        k = fi - f0
        if k % step or k >= T["n"]:
            continue
        im = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
        pts = [(T["u"][j], T["v"][j]) for j in range(max(0, k - trail * step), k + 1, step) if T["u"][j] is not None]
        for a_, b_ in zip(pts[:-1], pts[1:]):
            cv2.line(im, (int(a_[0] * scale), int(a_[1] * scale)), (int(b_[0] * scale), int(b_[1] * scale)), (0, 160, 255), 1)
        if T["u"][k] is not None:
            c = (0, 0, 255) if T["observed"][k] else (0, 255, 255)
            p_ = (int(T["u"][k] * scale), int(T["v"][k] * scale))
            cv2.circle(im, p_, 7, c, 2)
            cv2.putText(im, f"z={T['z'][k]:.1f}", (p_[0] + 9, p_[1] - 6), 0, 0.4, c, 1)
        t = fi / rate
        for e in r["events"]:
            if 0 <= t - e["t"] < 0.6:
                q = (int(e["px"][0] * scale), int(e["px"][1] * scale))
                cv2.circle(im, q, 12, col.get(e["type"], (255, 255, 255)), 1 if e["ext"].get("inferred") else 3)
                cv2.putText(im, e["type"][0].upper(), (q[0] - 4, q[1] - 14), 0, 0.5, col.get(e["type"], (255, 255, 255)), 2)
        cv2.putText(im, f"t={t:.2f}", (8, 18), 0, 0.5, (255, 255, 255), 1)
        enc.stdin.write(im.tobytes())
    enc.stdin.close()
    enc.wait()
    return out_mp4


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--match", default="court7_2026-12-16")
    ap.add_argument("--video", default=None)
    ap.add_argument("--wav", default=os.path.join(ROOT, "work/proxy/audio_16k.wav"))
    ap.add_argument("--t0", type=float)
    ap.add_argument("--t1", type=float)
    ap.add_argument("--rallies", default=None, help="CSV with start,end columns (seconds)")
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--export", action="store_true", help="only merge existing windows into work/<match>/ball.json")
    ap.add_argument("--render", metavar="MP4", help="with --t0/--t1: write an annotated check video of that window")
    ap.add_argument("--force-detect", action="store_true")
    ap.add_argument("--av-offset", type=float, default=None,
                    help="fixed audio/video offset (s); default: estimated per window (see docs/BALL.md)")
    ap.add_argument("--person-boxes", nargs="*", default=None,
                    help="person detection .npz files (default: work/<match>/players/det/*.npz)")
    a = ap.parse_args(argv)
    cv2.setNumThreads(a.threads)
    cal = json.load(open(os.path.join(ROOT, "data", a.match, "calibration.json")))
    video = a.video
    if video is None:
        import glob
        video = sorted(glob.glob(os.path.join(ROOT, "assets", "*.mp4")))[0]
    out_dir = os.path.join(ROOT, "work", a.match, "ball")
    if a.av_offset is not None:
        P["av_offset"] = a.av_offset
    if a.export:
        print(export(a.match), file=sys.stderr)
        return
    if a.render:
        tj = os.path.join(out_dir, f"track_{a.t0:08.2f}_{a.t1:08.2f}.json")
        print(render(video, tj, a.render), file=sys.stderr)
        return
    if a.rallies:
        wins = rally_windows(a.rallies)
    else:
        wins = [(a.t0, a.t1)]
    t = time.time()
    for w0, w1 in wins:
        process_window(video, cal, w0, w1, out_dir, a.wav, force_detect=a.force_detect,
                       person_paths=a.person_boxes)
    print(f"[ball] {len(wins)} windows in {time.time() - t:.0f} s", file=sys.stderr)
    print(export(a.match), file=sys.stderr)


if __name__ == "__main__":
    main()
