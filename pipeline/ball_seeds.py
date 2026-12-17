"""Seed segments: 2D tracklets of candidates, grown and verified as short 3D projectile pieces
(docs/BALL.md, Method §2). They are the trusted pieces of flight every flight fit starts from.

A segment is linear in (p0, v0) with linear drag, so each fit is a weighted linear least-squares
solve through the camera (fit_traj). The flight fitter (ball_flight) uses quadratic drag instead.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ball_camera import Camera
from ball_detect import Cands
from ball_flight import rollout
from ball_params import P
from court import G, K_DRAG

# ---------------------------------------------------------------------------
# 2D tracklets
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
# 3D ballistic segments
# ---------------------------------------------------------------------------

def linear_drag_basis(tau: np.ndarray, c: float):
    """phi, psi for linear drag coefficient c (1/s): X = p0 + v0 phi + g psi. Below c = 1e-6 the
    no-drag limit is used (ball_flight.basis clamps c instead: the two differ in the last bits, and
    the seeds were tuned with this one)."""
    if c < 1e-6:
        return tau, 0.5 * tau ** 2
    e = np.exp(-c * tau)
    phi = (1 - e) / c
    psi = (tau - phi) / c
    return phi, psi


def linear_drag_basis_dot(tau: np.ndarray, c: float):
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
        phi, psi = linear_drag_basis(np.atleast_1d(tau), self.c)
        return self.p0[None] + phi[:, None] * self.v0[None] + psi[:, None] * G[None]

    def vel(self, t) -> np.ndarray:
        tau = np.asarray(t, float) - self.tref
        dphi, dpsi = linear_drag_basis_dot(np.atleast_1d(tau), self.c)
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
        phi, psi = linear_drag_basis(tau, cc)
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


def plausible(tr: Traj, prm=P, t0=None, t1=None, cam_c=None) -> bool:
    """Inside the bounds, slower than max_speed and (with the camera centre cam_c) not just in
    front of the lens, over [t0, t1] (default: the segment's own span)."""
    t0 = tr.t0 if t0 is None else t0
    t1 = tr.t1 if t1 is None else t1
    ts = np.linspace(t0, t1, max(3, int((t1 - t0) * 25) + 1))
    X = tr.pos(ts)
    bx, by, zmin, zmax = prm["bounds"]
    if np.any(np.abs(X[:, 0]) > bx) or np.any(np.abs(X[:, 1]) > by):
        return False
    if np.any(X[:, 2] < zmin) or np.any(X[:, 2] > zmax):
        return False
    if cam_c is not None and np.any(np.linalg.norm(X - cam_c, axis=1) < prm["min_cam_dist"]):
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
                        if e[-1] < tol[-1] and np.mean(e > tol) < 0.1 and plausible(new, prm, tt.min(), tt.max(), cam.C):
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
        if tr is None or len(tr.idx) < prm["min_tracklet"] or not plausible(tr, prm, cam_c=cam.C):
            continue
        tr = _extend(C, cam, tr, used, prm)
        if (len(tr.idx) < prm["seg_min_inliers"] or tr.rms > prm["seg_max_rms"]
                or not plausible(tr, prm, cam_c=cam.C) or (C.inp[tr.idx] & (C.vs[tr.idx] < 0.5)).mean() > prm["max_in_person"]):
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
            if cur is None or not plausible(cur, prm, cam_c=cam.C):
                cur = None
                break
        if cur is not None and len(cur.idx) >= prm["seg_min_inliers"]:
            keep.append(cur)
    keep.sort(key=lambda s: s.t0)
    return keep


# ---------------------------------------------------------------------------
# Segment filter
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


# ---------------------------------------------------------------------------
# Seeds for the flight fits
# ---------------------------------------------------------------------------

def seed_segments(C: Cands, cam: Camera, prm=P) -> list:
    """Seed segments (2D tracklets grown and verified in 3D): trusted pieces of flight used to seed
    the flight fits."""
    trs = build_tracklets(C, prm)
    segs = build_segments(C, cam, trs, prm)
    segs = resolve_overlaps(C, cam, segs, prm)
    return [s for s in segs if _keep_segment(s, prm)]


def contact_candidates(segs: list, t0: float, t1: float) -> dict:
    """{kind: [t]}: where each seed segment overlapping [t0, t1], rolled forward from its end
    and backward from its start with nominal physics, meets a surface. Initial contact times."""
    out = {}
    for s in segs:
        if s.t1 < t0 or s.t0 > t1:
            continue
        for te, tt in ((s.t1, t1), (s.t0, t0)):
            if (tt - te) * (1 if tt >= te else -1) <= 0:
                continue
            for kind, t in rollout(s.pos(te)[0], s.vel(te)[0], te, tt):
                out.setdefault(kind, []).append(t)
    return out


def seed_points(segs: list, dt=0.1, min_n=20):
    """(t, X): 3D points sampled every dt along the long seed segments (their own 3D fits;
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
