#!/usr/bin/env python3
"""Ball flights between hits: a piecewise 3D ballistic path fitted to the 2D candidates (docs/BALL.md).

A *flight* is the ball's path from one racket contact (hit) to the next hit, or to the end of the
rally. In between, the ball is a projectile (gravity + air drag) that changes velocity only at
*contacts*: floor bounces (z = 0), rebounds on the back glass (y = +-10) or the side walls
(x = +-5), and the net (y = 0). The path is continuous: each piece starts where the previous one
ended.

The linear trick (as for the seed segments, ball_seeds.py): with linear drag a = g - c v, a piece that
starts at P_k at time T_k with velocity v_k is X(t) = P_k + v_k phi(t - T_k) + g psi(t - T_k). The
start of the next piece is P_{k+1} = X(T_{k+1}), affine in (P_k, v_k). So for fixed contact times
and kinds, every position on the whole flight is AFFINE in theta = (P_0, v_0, v_1, ..., v_K), and so
is every constraint we want:
  * a camera observation (x_n R_3 - R_1) . X + (x_n t_3 - t_1) = 0 (two rows per detection);
  * a contact on a plane (z = 0 at a bounce, x = +-5 / y = +-10 at a wall);
  * restitution at a contact: v_out_n = -e v_in_n, v_out_t = a v_in_t (soft, wide);
  * the hitter: X(T_hit) near the player's racket (soft);
  * physical bounds (above the floor, inside the walls, over the net) as soft penalty rows added
    where a solution violates them.
Each (kinds, times) hypothesis is one small weighted least-squares solve (well under a ms). The
nonlinear parts, contact times and data association, are searched around it: a grid / coordinate
descent on the times, nearest-candidate association with a truncated quadratic cost (robust to
clutter), and model selection over a short list of contact sequences.

Public API: Path, Fitter (fit_flight), refine, Chain, outcome_of. Driver: pipeline/ball_rally.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from court import G, HL, HW, K_DRAG, SERVICE_LINE as SERVICE, net_tape_height

# contact kinds
HIT, END, FLOOR, BACK_NEAR, BACK_FAR, LEFT, RIGHT, NET = "hit", "end", "F", "BN", "BF", "L", "R", "N"
PLANE = {FLOOR: (2, 0.0), BACK_NEAR: (1, -HL), BACK_FAR: (1, HL), LEFT: (0, -HW), RIGHT: (0, HW),
         NET: (1, 0.0)}
# restitution: (normal e, sigma_rel, tangential a, sigma_rel)
REST = {FLOOR: (0.72, 0.2, 0.72, 0.3), BACK_NEAR: (0.75, 0.25, 0.8, 0.3), BACK_FAR: (0.75, 0.25, 0.8, 0.3),
        LEFT: (0.7, 0.3, 0.8, 0.3), RIGHT: (0.7, 0.3, 0.8, 0.3), NET: (0.1, 0.5, 0.3, 0.5)}


def enclosure_h(y):
    """Height (m) of the enclosure at the side walls for court |y|: glass + mesh to 4 m at the ends,
    side mesh 3 m in the middle part (|y| < 6)."""
    return np.where(np.abs(y) >= 6.0, 4.0, 3.0)


def wall_name(kind: str, X) -> str:
    if kind in (BACK_NEAR, BACK_FAR):
        return "back_glass"
    return "side_glass" if abs(X[1]) >= 6.0 else "side_mesh"


def basis(tau, c):
    """phi, psi, dphi, dpsi for linear drag coefficient c (arrays broadcast)."""
    tau = np.asarray(tau, float)
    c = np.maximum(np.asarray(c, float), 1e-6)
    e = np.exp(-c * tau)
    phi = (1 - e) / c
    psi = (tau - phi) / c
    return phi, psi, e, phi


# ---------------------------------------------------------------------------
# Path: affine parameterisation of a piecewise ballistic path
# ---------------------------------------------------------------------------

class Path:
    """Boundaries T[0] < T[1] < ... < T[K+1]; kinds[0] is the start (HIT), kinds[1..K] the contacts
    (FLOOR, walls, NET, or HIT for a multi-flight path), kinds[K+1] the end (HIT or END).
    Piece k covers [T[k], T[k+1]]. theta = (P_0, v_0, ..., v_K)."""

    def __init__(self, T, kinds, c=None):
        self.T = np.asarray(T, float)
        self.kinds = list(kinds)
        self.np_ = len(self.T) - 1
        self.n = 3 + 3 * self.np_
        self.c = np.full(self.np_, 0.4) if c is None else np.asarray(c, float)
        self._build()

    def _build(self):
        npc, n = self.np_, self.n
        M = np.zeros((npc + 1, 3, n))
        m = np.zeros((npc + 1, 3))
        M[0, :, :3] = np.eye(3)
        for k in range(npc):
            phi, psi, _, _ = basis(self.T[k + 1] - self.T[k], self.c[k])
            M[k + 1] = M[k]
            M[k + 1][:, 3 + 3 * k: 6 + 3 * k] += phi * np.eye(3)
            m[k + 1] = m[k] + psi * G
        self.M, self.m = M, m

    def piece(self, t):
        return np.clip(np.searchsorted(self.T, t, side="right") - 1, 0, self.np_ - 1)

    def affine(self, t):
        """X(t) = A @ theta + b for an array of times: A (N, 3, n), b (N, 3)."""
        t = np.atleast_1d(np.asarray(t, float))
        k = self.piece(t)
        phi, psi, _, _ = basis(t - self.T[k], self.c[k])
        A = self.M[k].copy()
        ii = np.arange(len(t))
        for d in range(3):
            A[ii, d, 3 + 3 * k + d] += phi
        b = self.m[k] + psi[:, None] * G[None]
        return A, b

    def vel_affine(self, t, k=None):
        """V(t) = A @ theta + b on piece k (default: the piece containing t)."""
        t = float(t)
        k = int(self.piece(t)) if k is None else k
        _, _, dphi, dpsi = basis(t - self.T[k], self.c[k])
        A = np.zeros((3, self.n))
        A[:, 3 + 3 * k: 6 + 3 * k] = dphi * np.eye(3)
        return A, dpsi * G

    def pos(self, theta, t):
        A, b = self.affine(t)
        return A @ theta + b

    def vel(self, theta, t, k=None):
        A, b = self.vel_affine(t, k)
        return A @ theta + b

    def contact_pos(self, theta, k):
        return self.M[k] @ theta + self.m[k]

    def with_drag(self, theta):
        """Same path with drag coefficients from the current speeds (c = K_DRAG |v_k|)."""
        c = np.array([K_DRAG * np.linalg.norm(theta[3 + 3 * k: 6 + 3 * k]) for k in range(self.np_)])
        return Path(self.T, self.kinds, np.clip(c, 0.05, 1.2))


# ---------------------------------------------------------------------------
# Observations, priors, solve
# ---------------------------------------------------------------------------

@dataclass
class Prior:
    row: np.ndarray       # (n,)
    rhs: float
    sigma: float


def boundary_priors(path: Path, k: int, mean, sigma) -> list:
    """Position prior at boundary k (0 = start, -1 = end): X(T_k) = M_k theta + m_k."""
    k = k % (path.np_ + 1)
    return [Prior(path.M[k][a], mean[a] - path.m[k][a], sigma[a]) for a in range(3)]


def contact_priors(path: Path, theta_prev=None) -> list:
    """Plane + restitution rows for each interior contact (not HIT)."""
    out = []
    for k in range(1, path.np_):
        kind = path.kinds[k]
        if kind == HIT or kind not in PLANE:
            continue
        ax, val = PLANE[kind]
        out.append(Prior(path.M[k][ax], val - path.m[k][ax], 0.003))
        e, se, a_t, sa = REST[kind]
        Ain, bin_ = path.vel_affine(path.T[k], k - 1)          # incoming velocity at the contact
        Aout = np.zeros((3, path.n))
        Aout[:, 3 + 3 * k: 6 + 3 * k] = np.eye(3)
        vin = (Ain @ theta_prev + bin_) if theta_prev is not None else np.array([5.0, 10.0, 8.0])
        for d in range(3):
            if d == ax:
                s = se * abs(vin[d]) + 0.8
                out.append(Prior(Aout[d] + e * Ain[d], -e * bin_[d], s))
            else:
                s = sa * abs(vin[d]) + 1.5
                out.append(Prior(Aout[d] - a_t * Ain[d], a_t * bin_[d], s))
    return out


def reg_priors(path: Path, sigma_v=40.0) -> list:
    out = []
    for k in range(path.np_):
        for d in range(3):
            r = np.zeros(path.n)
            r[3 + 3 * k + d] = 1.0
            out.append(Prior(r, 0.0, sigma_v))
    return out


class Obs:
    """Detections assigned to the path: times t (N), normalised image points n (N, 2), weights w."""

    def __init__(self, t, n, w=None):
        self.t = np.asarray(t, float)
        self.n = np.asarray(n, float).reshape(-1, 2)
        self.w = np.ones(len(self.t)) if w is None else np.asarray(w, float)


def solve(cam, path: Path, obs: Obs, priors: list, sigma_px=2.0, theta0=None):
    """Weighted LS for theta. Observation rows are scaled to pixels / sigma_px (depth from theta0, or
    a 12 m guess); prior rows to residual / sigma. Returns theta."""
    rows, rhs, ws = [], [], []
    R, tv, f = cam.R, cam.tvec, cam.f
    if len(obs.t):
        A, b = path.affine(obs.t)                                  # (N,3,n), (N,3)
        if theta0 is not None:
            X = A @ theta0 + b
            depth = np.maximum(X @ R[2] + tv[2], 2.5)      # nothing in play is nearer the lens
        else:
            depth = np.full(len(obs.t), 12.0)
        for ax in (0, 1):
            r = R[ax][None, :] - obs.n[:, ax:ax + 1] * R[2][None, :]          # (N,3)
            const = tv[ax] - obs.n[:, ax] * tv[2]
            rows.append(np.einsum("nd,ndk->nk", r, A))
            rhs.append(-(const + np.einsum("nd,nd->n", r, b)))
            ws.append(obs.w * f / (depth * sigma_px))
    if priors:
        rows.append(np.array([p.row for p in priors]))
        rhs.append(np.array([p.rhs for p in priors]))
        ws.append(np.array([1.0 / p.sigma for p in priors]))
    Aall = np.vstack(rows)
    ball = np.concatenate(rhs)
    W = np.concatenate(ws)
    Aw = Aall * W[:, None]
    Mtx = Aw.T @ Aw
    Mtx[np.diag_indices_from(Mtx)] += 1e-9
    try:
        return np.linalg.solve(Mtx, Aw.T @ (ball * W))
    except np.linalg.LinAlgError:
        return np.linalg.lstsq(Aw, ball * W, rcond=None)[0]


def prior_chi2(priors, theta):
    if not priors:
        return 0.0
    r = np.array([(p.row @ theta - p.rhs) / p.sigma for p in priors])
    return float(r @ r)


# ---------------------------------------------------------------------------
# Physical validity (penalty rows)
# ---------------------------------------------------------------------------

MIN_CAM_DIST = 3.0     # m: no ball in play is nearer the lens (and the linear fit degenerates there)


def violations(path: Path, theta, net_ok=False, dt=0.02, cam_c=None):
    """Penalty priors for the worst violation per piece: below the floor, through a wall below the
    enclosure height, through the net below the tape, and (with the camera centre cam_c) nearer the
    lens than MIN_CAM_DIST. Returns (priors, total violation in m)."""
    ts, pk = [], []
    for k in range(path.np_):
        a, b = path.T[k], path.T[k + 1]
        t = np.linspace(a, b, max(3, int((b - a) / dt) + 1))[1:-1]
        ts.append(t)
        pk.append(np.full(len(t), k))
    ts, pk = np.concatenate(ts), np.concatenate(pk)
    out, tot = [], 0.0
    if not len(ts):
        return out, tot
    A, bb = path.affine(ts)
    X = A @ theta + bb
    hgt_side = enclosure_h(X[:, 1])
    # per-sample violation amounts: floor, side walls, back walls
    v_floor = -X[:, 2]
    v_side = (np.abs(X[:, 0]) - HW) * (X[:, 2] < hgt_side)
    v_back = (np.abs(X[:, 1]) - HL) * (X[:, 2] < 4.0)
    # a ball in play never goes far past the enclosure, even above it
    v_side = np.maximum(v_side, np.abs(X[:, 0]) - (HW + 1.0))
    v_back = np.maximum(v_back, np.abs(X[:, 1]) - (HL + 0.8))
    for vv, ax, target in ((v_floor, 2, None), (v_side, 0, HW), (v_back, 1, HL)):
        bad = vv > 0.03
        if not bad.any():
            continue
        for k in np.unique(pk[bad]):
            m = np.nonzero(bad & (pk == k))[0]
            i = m[np.argmax(vv[m])]
            tot += vv[i]
            val = 0.0 if target is None else np.sign(X[i, ax]) * target
            out.append(Prior(A[i, ax], val - bb[i, ax], 0.03))
    if cam_c is not None:
        d = X - cam_c
        dist = np.linalg.norm(d, axis=1)
        for k in np.unique(pk[dist < MIN_CAM_DIST]):
            m = np.nonzero((dist < MIN_CAM_DIST) & (pk == k))[0]
            i = m[np.argmin(dist[m])]
            u = d[i] / max(dist[i], 1e-6)
            tot += MIN_CAM_DIST - dist[i]
            out.append(Prior(u @ A[i], u @ cam_c + MIN_CAM_DIST - u @ bb[i], 0.05))
    if not net_ok:
        y = X[:, 1]
        cross = np.nonzero((np.sign(y[:-1]) * np.sign(y[1:]) < 0) & (pk[:-1] == pk[1:]))[0]
        for j in cross:
            jj = j if abs(y[j]) < abs(y[j + 1]) else j + 1
            tape = net_tape_height(X[jj, 0])
            if X[jj, 2] < tape + 0.05 and abs(X[jj, 0]) < HW:
                tot += tape + 0.05 - X[jj, 2]
                out.append(Prior(A[jj, 2], tape + 0.15 - bb[jj, 2], 0.05))
    else:
        # a net contact is below the tape
        for k in range(1, path.np_):
            if path.kinds[k] == NET:
                z = float(path.M[k][2] @ theta + path.m[k][2])
                tape = net_tape_height(float(path.M[k][0] @ theta + path.m[k][0]))
                if z > tape:
                    tot += z - tape
                    out.append(Prior(path.M[k][2], tape - 0.1 - path.m[k][2], 0.05))
    return out, tot


def contact_sign_violation(path: Path, theta) -> float:
    """Sum of wrong-direction normal speeds at contacts (m/s): the ball must arrive moving into the
    surface and leave moving away from it."""
    bad = 0.0
    for k in range(1, path.np_):
        kind = path.kinds[k]
        if kind not in PLANE or kind == NET:
            continue
        ax, val = PLANE[kind]
        into = 1.0 if (kind == FLOOR) else 1.0
        sgn = -1.0 if kind == FLOOR else np.sign(val)            # direction pointing into the surface
        vin = path.vel(theta, path.T[k], k - 1)[ax] * sgn
        vout = path.vel(theta, path.T[k], k)[ax] * sgn
        bad += max(0.0, -vin + 0.5) * into + max(0.0, vout + 0.3)
    return bad


# ---------------------------------------------------------------------------
# Candidates of a window and association
# ---------------------------------------------------------------------------

class WindowCands:
    """Candidates of one rally window: frame index, time, raw px, normalised coords, quality,
    inside-person flag, verifier score (0..1, ball_verify; 0.5 when unknown). Sorted by frame."""

    def __init__(self, fr, uv, n, q, inp, fps, vs=None):
        o = np.argsort(fr, kind="stable")
        self.fr, self.uv, self.n, self.q, self.inp = fr[o], uv[o], n[o], q[o], inp[o]
        self.vs = np.full(len(fr), 0.5) if vs is None else np.asarray(vs, float)[o]
        self.t = self.fr / fps
        self.fps = fps

    def frames_in(self, t0, t1):
        a, b = np.searchsorted(self.t, [t0 - 1e-6, t1 + 1e-6])
        return slice(a, b)


@dataclass
class FitResult:
    path: Path
    theta: np.ndarray
    cost: float
    obs_cost: float
    prior_cost: float
    viol: float
    n_inl: int
    n_frames: int
    rms_px: float
    inl_idx: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))   # global cand indices
    kinds: tuple = ()                 # contact sequence without virtual splits
    T: np.ndarray = None              # boundary times of `kinds`
    stage1_cost: float = float("nan")


# ---------------------------------------------------------------------------
# Fitter
# ---------------------------------------------------------------------------

P2 = dict(
    sigma_px=2.0,          # detection noise
    gate_px=6.0, gate_rel=0.15,   # truncation threshold (px) + share of the image speed (px/frame)
    inp_pen=16.0,          # extra (px/sigma)^2 cost of a candidate inside a person box (x (1 - verifier))
    q_pen=3.0,             # extra (px/sigma)^2 cost of a weak candidate (x (1 - quality prior))
    v_pen=10.0,            # extra (px/sigma)^2 cost of a candidate the verifier rejects (x (1 - verifier))
    lam_contact=6.0,       # model-selection cost per contact (in units of a missed frame)
    viol_w=400.0,          # cost per metre of remaining physical violation
    sign_w=10.0,           # cost per m/s of wrong-direction contact speed
    hit_dt_sigma=0.2,      # s, prior on the hit time around the anchor
    hit_dt_max=0.5,        # s, search range of a hit time around its anchor
    max_piece=0.3,         # s, longer pieces are split (velocity-continuous) so drag stays accurate
    refine_top=6,          # hypotheses refined in stage 1
    top=3,                 # hypotheses refined with free association (stage 2)
)

VIRTUAL = "V"     # a split inside a piece: position and velocity continuous (drag re-estimated)


def expand(kinds, T, max_piece):
    """Insert virtual splits so that no piece is longer than max_piece seconds."""
    ko, To = [kinds[0]], [T[0]]
    for k in range(1, len(T)):
        n = int(np.ceil((T[k] - T[k - 1]) / max_piece - 1e-9))
        for j in range(1, n):
            ko.append(VIRTUAL)
            To.append(T[k - 1] + (T[k] - T[k - 1]) * j / n)
        ko.append(kinds[k])
        To.append(T[k])
    return ko, To


def virtual_priors(path: Path) -> list:
    """Velocity continuity across virtual splits (hard)."""
    out = []
    for k in range(1, path.np_):
        if path.kinds[k] != VIRTUAL:
            continue
        Ain, bin_ = path.vel_affine(path.T[k], k - 1)
        for d in range(3):
            r = -Ain[d].copy()
            r[3 + 3 * k + d] += 1.0
            out.append(Prior(r, bin_[d], 0.01))
    return out


def gaps_ok(kinds, T, min_gap=0.04, hit_gap=0.08, floor_after_hit=0.2) -> bool:
    """Boundaries increasing, at least min_gap apart (hit_gap next to a racket contact, and
    floor_after_hit between a hit and a following floor bounce: a ball bouncing right after the
    racket is the server's own pre-serve bounce or a mis-timed anchor, not this flight's bounce)."""
    d = np.diff(T)
    if np.any(d < min_gap):
        return False
    for i in range(len(d)):
        if (kinds[i] == HIT or kinds[i + 1] == HIT) and d[i] < hit_gap:
            return False
        if kinds[i] == HIT and kinds[i + 1] == FLOOR and d[i] < floor_after_hit:
            return False
    return True


class Fitter:
    """Fits flights to a window's candidates."""

    def __init__(self, cam, C: WindowCands, prm=P2):
        self.cam, self.C, self.prm = cam, C, prm
        self.f = cam.f
        self.n_fits = 0
        self.trusted = np.zeros(len(C.t), bool)     # candidates of verified pieces (no penalties)
        self.cam_c = np.asarray(cam.C, float)     # camera centre: no ball path passes this near the lens

    # -- association ------------------------------------------------------
    def associate(self, path, theta, t0, t1, gate_scale=1.0):
        """Nearest candidate per frame within [t0, t1]. Returns (idx of chosen cands, residual px,
        per-frame truncated cost sum, number of frames)."""
        return self.associate_fn(lambda t: path.pos(theta, t), t0, t1, gate_scale)

    def associate_fn(self, posfn, t0, t1, gate_scale=1.0, strict=False):
        """associate() for any trajectory function posfn(times) -> (N, 3)."""
        C, prm = self.C, self.prm
        fa, fb = int(np.ceil(t0 * C.fps - 1e-6)), int(np.floor(t1 * C.fps + 1e-6))
        nfr = max(0, fb - fa + 1)
        if nfr == 0:
            return np.zeros(0, np.int64), np.zeros(0), 0.0, 0
        tf = np.arange(fa, fb + 1) / C.fps
        Xf = posfn(tf)
        Xc = Xf @ self.cam.R.T + self.cam.tvec
        ok = Xc[:, 2] > 0.5
        pn = Xc[:, :2] / np.maximum(Xc[:, 2:3], 0.5)
        # image speed (px / frame) for the gate
        sp = np.r_[np.linalg.norm(np.diff(pn, axis=0), axis=1) * self.f, 0.0]
        if nfr > 1:
            sp[-1] = sp[-2]
        gate = (prm["gate_px"] + prm["gate_rel"] * sp) * gate_scale
        T2 = (gate / prm["sigma_px"]) ** 2
        sl = C.frames_in(tf[0], tf[-1])
        idx = np.arange(sl.start, sl.stop)
        cost_f = T2.copy()
        best = np.full(nfr, -1)
        bestr = np.full(nfr, np.inf)
        if len(idx):
            k = C.fr[idx] - fa
            d = np.linalg.norm(C.n[idx] - pn[k], axis=1) * self.f
            vs = C.vs[idx]
            pen = (prm["inp_pen"] * C.inp[idx] * (1.0 - vs) + prm["q_pen"] * (1.0 - C.q[idx])
                   + prm["v_pen"] * (1.0 - vs))
            c = (d / prm["sigma_px"]) ** 2 + np.where(self.trusted[idx], 0.0, pen)
            # strict: a candidate costing more than a miss is not taken (a head or a racket the
            # verifier rejects needs the path to pass very close). The hypothesis search keeps them
            # (they cost no more than a miss, and they give the early rounds a foothold); the final
            # refit and the reported inliers are strict.
            c = np.where(ok[k] & (d < gate[k]) & ((c < T2[k]) | (not strict)), c, np.inf)
            o = np.lexsort((c, k))
            k_s, c_s = k[o], c[o]
            first = np.r_[True, k_s[1:] != k_s[:-1]]
            kk, cc, ii = k_s[first], c_s[first], idx[o][first]
            fin = np.isfinite(cc)
            best[kk[fin]] = ii[fin]
            bestr[kk[fin]] = d[o][first][fin]
            cost_f[kk[fin]] = np.minimum(cc[fin], T2[kk[fin]])
        sel = best >= 0
        return best[sel], bestr[sel], float(cost_f.sum()), nfr

    def miss_cost(self):
        return (self.prm["gate_px"] / self.prm["sigma_px"]) ** 2

    # -- one hypothesis with fixed times ---------------------------------
    def fit_fixed(self, kinds, T, priors_fn, fixed_obs=None, rounds=3, theta0=None, window=None,
                  gates=None, init=None, init_xyz=None):
        """Fit theta for fixed kinds/times.
        fixed_obs: candidate indices used as the observations (stage 1: a truncated cost over them
        only). None: associate freely to all candidates in `window` (default [T0, T_end]).
        priors_fn(path) -> list of Prior (hit priors). init: a FitResult whose path predicts the
        ball for the first association (free mode). init_xyz: (t, X) 3D points (e.g. from the
        proposal segments) used as soft position observations in the first round only, so that the
        first linear solve starts from a sane depth. Returns FitResult (path has virtual splits)."""
        C, prm = self.C, self.prm
        self.n_fits += 1
        kv, Tv = expand(kinds, T, prm["max_piece"])
        path = Path(Tv, kv)
        if theta0 is not None and len(theta0) != path.n:
            theta0 = None
        if theta0 is not None:
            path = path.with_drag(theta0)      # the drag that theta0 was fitted with
        net_ok = NET in kinds
        theta = theta0
        extra = []
        lo, hi = window or (T[0], T[-1])
        idx = np.asarray(fixed_obs if fixed_obs is not None else [], np.int64)
        w = None
        hp_scale = None          # robust (Huber-like) scaling of the hit priors: they are hints
        if theta is None:
            # physics + hit priors alone give a sane path: depth weights for the first data round
            pri = priors_fn(path) + contact_priors(path, None) + virtual_priors(path) + reg_priors(path)
            theta = solve(self.cam, path, Obs([], np.zeros((0, 2))), pri, prm["sigma_px"], None)
            path = path.with_drag(theta)
            theta_is_prior = True
        else:
            theta_is_prior = False
        for it in range(rounds):
            if fixed_obs is None and (not theta_is_prior or init is not None):
                g = gates[min(it, len(gates) - 1)] if gates else 1.0
                pp, tt = (init.path, init.theta) if (theta_is_prior and init is not None) else (path, theta)
                idx, _, _, _ = self.associate(pp, tt, lo, hi, gate_scale=g)
            if fixed_obs is not None and len(idx):
                # robust (Cauchy) weights: observations the current fit cannot explain fade out; the
                # scale follows the median residual so a poor first round does not reject everything
                r = self._resid(path, theta, idx)
                c = max(2 * prm["gate_px"], 1.5 * float(np.median(r)))
                w = 1.0 / (1.0 + (r / c) ** 2)
            obs = Obs(C.t[idx], C.n[idx], w)
            hp = priors_fn(path)
            if hp_scale is not None:
                hp = [Prior(p.row, p.rhs, p.sigma * sc) for p, sc in zip(hp, hp_scale)]
            pri = hp + contact_priors(path, theta) + virtual_priors(path) + reg_priors(path) + extra
            if it == 0 and init_xyz is not None and len(init_xyz[0]):
                ti, Xi = init_xyz
                m = (ti >= T[0]) & (ti <= T[-1])
                if m.any():
                    Ai, bi = path.affine(ti[m])
                    for j in range(len(Ai)):
                        pri += [Prior(Ai[j, a], Xi[m][j, a] - bi[j, a], 0.7) for a in range(3)]
            theta = solve(self.cam, path, obs, pri, prm["sigma_px"], theta)
            theta_is_prior = False
            path = path.with_drag(theta)
            hp_scale = [min(3.0, max(1.0, abs(p.row @ theta - p.rhs) / p.sigma / 2.0)) for p in priors_fn(path)]
            if it < rounds - 1:
                # penalty rows for what the latest solution violates (replaced each round: they act
                # as equalities, so stale ones would pin the path to a bound it has left)
                extra, _ = violations(path, theta, net_ok, dt=0.04, cam_c=self.cam_c)
        rh = np.array([abs(p.row @ theta - p.rhs) / p.sigma for p in priors_fn(path)])
        pc = float(np.sum(np.where(rh <= 2, rh ** 2, 4 * rh - 4)))
        pc += prior_chi2(contact_priors(path, theta) + virtual_priors(path) + reg_priors(path), theta)
        _, viol = violations(path, theta, net_ok, dt=0.04, cam_c=self.cam_c)
        sv = contact_sign_violation(path, theta)
        if fixed_obs is None:
            inl, res, oc, nfr = self.associate(path, theta, lo, hi)
        else:
            res = self._resid(path, theta, idx)
            gate = prm["gate_px"] * 1.5
            oc = float(np.sum(np.minimum(res, gate) ** 2) / prm["sigma_px"] ** 2)
            inl, nfr = idx[res < gate], len(idx)
            res = res[res < gate]
        K = sum(1 for k in kinds[1:-1] if k != HIT)
        cost = oc + pc + prm["viol_w"] * viol + prm["sign_w"] * sv + prm["lam_contact"] * K * self.miss_cost()
        rms = float(np.sqrt(np.mean(res ** 2))) if len(res) else float("nan")
        return FitResult(path, theta, float(cost), oc, pc, viol, int(len(inl)), nfr, rms, np.asarray(inl),
                         tuple(kinds), np.array(T, float))

    def _resid(self, path, theta, idx):
        if len(idx) == 0:
            return np.zeros(0)
        X = path.pos(theta, self.C.t[idx])
        return np.linalg.norm(self.cam.project_norm(X) - self.C.n[idx], axis=1) * self.f

    # -- search over times ------------------------------------------------
    def optimise_times(self, kinds, T, priors_fn, free, bounds, fixed_obs=None, steps=(0.08, 0.04, 0.02),
                       time_cost=None, window=None, start=None, max_sweeps=2, init_xyz=None):
        """Coordinate descent on the boundary times listed in `free` (indices into T) within bounds
        {i: (lo, hi)}, keeping T increasing. time_cost(T) adds a prior on the times."""
        T = np.array(T, float)
        tc = (lambda T_: 0.0) if time_cost is None else time_cost
        best = start or self.fit_fixed(kinds, T, priors_fn, fixed_obs, window=window)
        bcost = best.cost + tc(T)
        for st in steps:
            for _ in range(max_sweeps):
                improved = False
                for i in free:
                    for d in (-st, st):
                        T2 = T.copy()
                        T2[i] += d
                        lo, hi = bounds[i]
                        if not (lo <= T2[i] <= hi) or not gaps_ok(kinds, T2):
                            continue
                        r = self.fit_fixed(kinds, T2, priors_fn, fixed_obs, rounds=3, theta0=None,
                                           window=window, init=best, gates=(1.5, 1.0), init_xyz=init_xyz)
                        c = r.cost + tc(T2)
                        if c < bcost - 1e-6:
                            best, bcost, T = r, c, T2
                            improved = True
                            break
                if not improved:
                    break
        return best, T, bcost

    # -- a whole flight ----------------------------------------------------
    def fit_flight(self, t_start, t_end, terminal, start_prior, end_prior, hyps, seed_idx,
                   t0_bounds, t1_bounds, t_start_anchor=None, t_end_anchor=None, contact_cands=None,
                   penalty_fn=None, seed_xyz=None, seed=0):
        """Model selection over contact sequences `hyps` for one flight.
        start_prior/end_prior: (mean xyz, sigma xyz) of the ball at the start/end hit (end_prior None
        for a terminal flight). seed_idx: candidate indices of the trusted pieces (v1 segments)
        assigned to this flight. t0_bounds/t1_bounds: allowed range of the start/end hit time.
        Stage 1 scores hypotheses on the seeds (a fixed set: comparable), refining all times; stage 2
        re-associates every candidate around the best few and refines the contact times.
        penalty_fn(FitResult) -> extra cost (rally-level knowledge, e.g. the point went on).
        seed: seeds this call's own random generator (the contact-time sub-sample of contact_grid),
        so the result does not depend on which flights were fitted before (track_rally passes one
        per rally and flight).
        Returns (best FitResult, stage-2 results sorted by cost)."""
        prm = self.prm
        rng = np.random.default_rng(seed)
        penalty = penalty_fn or (lambda r: 0.0)
        ts_a = t_start if t_start_anchor is None else t_start_anchor
        te_a = t_end if t_end_anchor is None else t_end_anchor

        def priors_fn(path):
            out = boundary_priors(path, 0, *start_prior)
            if end_prior is not None:
                out += boundary_priors(path, -1, *end_prior)
            return out

        def time_cost(T):
            c = ((T[0] - ts_a) / prm["hit_dt_sigma"]) ** 2
            if not terminal:
                c += ((T[-1] - te_a) / prm["hit_dt_sigma"]) ** 2
            return c

        cands = contact_cands or {}
        init = []
        for kinds in hyps:
            full = (HIT,) + tuple(kinds) + ((END,) if terminal else (HIT,))
            best = None
            for ct in contact_grid(kinds, t_start, t_end, cands, rng):
                T = [t_start] + list(ct) + [t_end]
                if not gaps_ok(full, T):
                    continue
                r = self.fit_fixed(full, T, priors_fn, fixed_obs=seed_idx, rounds=2, init_xyz=seed_xyz)
                c = r.cost + time_cost(np.array(T)) + penalty(r)
                if best is None or c < best[0]:
                    best = (c, full, T, r)
            if best is not None:
                init.append(best)
        init.sort(key=lambda s: s[0])
        stage1 = []
        for c0, full, T, r0 in init[:prm["refine_top"]]:
            n = len(T)
            bounds = {0: t0_bounds, n - 1: t1_bounds}
            for i in range(1, n - 1):
                bounds[i] = (t0_bounds[0], t1_bounds[1])
            free = list(range(n - 1)) if terminal else list(range(n))
            r, T2, c = self.optimise_times(full, T, priors_fn, free, bounds, seed_idx, time_cost=time_cost,
                                           start=r0, init_xyz=seed_xyz)
            stage1.append((c + penalty(r), full, T2, r))
        stage1.sort(key=lambda s: s[0])
        self.last_init, self.last_stage1 = init, stage1          # for debugging
        # stage 2: free association over a common frame window
        top = stage1[:prm["top"]]
        if not top:                     # no hypothesis fits the time span (degenerate hit times)
            return None, []
        w_lo = min(s[2][0] for s in top)
        w_hi = max(s[2][-1] for s in top)
        results = []
        for c1, full, T, r1 in top:
            n = len(T)
            bounds = {i: (T[0] + 0.02, T[-1] - 0.02) for i in range(1, n - 1)}
            free = list(range(1, n - 1))
            # init: when theta0 does not fit the expanded path (piece count changed with the times),
            # the first association still follows the stage-1 path, not the priors alone
            r = self.fit_fixed(full, T, priors_fn, None, rounds=4, theta0=r1.theta, gates=(3.0, 2.0, 1.4, 1.0),
                               init=r1)
            if free:
                r, T, _ = self.optimise_times(full, T, priors_fn, free, bounds, None, steps=(0.04, 0.02),
                                              start=r, max_sweeps=1)
            # frames of the common window outside this flight's span count as misses
            uncovered = max(0, int(round((T[0] - w_lo) * self.C.fps))) + max(0, int(round((w_hi - T[-1]) * self.C.fps)))
            r.cost = r.cost + time_cost(np.array(T)) + uncovered * self.miss_cost() + penalty(r)
            r.stage1_cost = c1
            results.append(r)
        results.sort(key=lambda r: r.cost)
        return results[0], results


def contact_grid(kinds, t_start, t_end, cands, rng: np.random.Generator, max_combos=30):
    """Initial contact times for a contact sequence: per contact, the times where a trusted piece
    of flight extrapolates into that contact's surface (`cands[kind]`), plus a coarse even grid;
    all increasing combinations (sub-sampled to max_combos with `rng`, which the caller owns: no
    shared generator, so a flight's sub-sample never depends on the flights fitted before it)."""
    K = len(kinds)
    if K == 0:
        return [[]]
    n_even = {1: 9, 2: 6, 3: 4}.get(K, 4)
    even = list(np.linspace(t_start + 0.06, t_end - 0.06, n_even))
    per = []
    for k in kinds:
        ts = [t for t in cands.get(k, []) if t_start + 0.03 < t < t_end - 0.03]
        per.append(sorted(set(np.round(ts, 3).tolist() + even)))
    combos = [[]]
    for opts in per:
        combos = [c + [t] for c in combos for t in opts if not c or t - c[-1] >= 0.06]
        if len(combos) > 4 * max_combos:
            combos = [combos[i] for i in rng.choice(len(combos), 4 * max_combos, replace=False)]
    if len(combos) > max_combos:
        # keep every combination that uses an extrapolated time, sample the rest
        ext = [c for c in combos if any(t not in even for t in c)]
        rest = [c for c in combos if all(t in even for t in c)]
        if len(ext) > max_combos:
            ext = [ext[i] for i in rng.choice(len(ext), max_combos, replace=False)]
        k = max(0, max_combos - len(ext))
        rest = [rest[i] for i in rng.choice(len(rest), min(k, len(rest)), replace=False)] if rest else []
        combos = ext + rest
    return combos


def rollout(p, v, t, t_to, max_contacts=3, dt=0.005):
    """Simulate the ball from position p, velocity v at time t towards t_to (forward or backward in
    time) with drag and nominal restitution. Returns the contacts [(kind, t)] met on the way."""
    p, v = np.array(p, float), np.array(v, float)
    sgn = 1.0 if t_to >= t else -1.0
    h = sgn * dt
    out = []
    n = int(abs(t_to - t) / dt)
    for _ in range(n):
        a = G - K_DRAG * np.linalg.norm(v) * v
        v = v + a * h
        p = p + v * h
        t += h
        hit = None
        if p[2] <= 0.0 and v[2] * sgn < 0:
            hit = FLOOR
        elif abs(p[0]) >= HW and p[2] < float(enclosure_h(p[1])) and v[0] * sgn * np.sign(p[0]) > 0:
            hit = RIGHT if p[0] > 0 else LEFT
        elif abs(p[1]) >= HL and p[2] < 4.0 and v[1] * sgn * np.sign(p[1]) > 0:
            hit = BACK_FAR if p[1] > 0 else BACK_NEAR
        elif p[2] > 4.0 and (abs(p[0]) >= HW or abs(p[1]) >= HL):
            break
        if hit is None:
            continue
        out.append((hit, float(t)))
        if len(out) >= max_contacts:
            break
        ax = PLANE[hit][0]
        e, _, a_t, _ = REST[hit]
        # forward: v_out = -e v_in (normal); backward: undo it (v_in = -v_out / e)
        fn, ft = (e, a_t) if sgn > 0 else (1.0 / e, 1.0 / a_t)
        for d in range(3):
            v[d] = -fn * v[d] if d == ax else ft * v[d]
        p[ax] = PLANE[hit][1]
    return out


# ---------------------------------------------------------------------------
# Trajectories: the linear-model path and the refined quadratic-drag chain
# ---------------------------------------------------------------------------

class PathTraj:
    """Trajectory view of a FitResult (linear model, virtual splits hidden)."""

    def __init__(self, res: FitResult):
        self.path, self.theta = res.path, res.theta
        self.T, self.kinds = np.asarray(res.T, float), list(res.kinds)
        self._k = [int(np.argmin(np.abs(self.path.T - t))) for t in self.T]

    def pos(self, t):
        return self.path.pos(self.theta, t)

    def contact(self, k):
        i = self._k[k]
        t = float(self.path.T[i])
        return (self.path.contact_pos(self.theta, i), self.path.vel(self.theta, t, i - 1),
                self.path.vel(self.theta, t, i))

    def start_vels(self):
        return np.array([self.theta[3 + 3 * i: 6 + 3 * i] for i in self._k[:-1]])


class Chain:
    """Piecewise ballistic path with quadratic drag (a = g - K|v|v): each piece starts at the end of
    the previous one with its own velocity, and is integrated in short linear-drag steps (closed
    form, drag coefficient re-estimated from the speed at each step). T: boundaries, kinds,
    p0: start position, v: (K+1, 3) velocity at the start of each piece."""

    STEP = 0.1

    def __init__(self, T, kinds, p0, v):
        self.T, self.kinds = np.asarray(T, float), list(kinds)
        self.p0, self.v = np.asarray(p0, float), np.asarray(v, float).reshape(-1, 3)
        ts, ps, vs, cs = [], [], [], []
        self.P, self.vin = [self.p0], [None]
        p = self.p0
        for k in range(len(self.T) - 1):
            a, b = self.T[k], self.T[k + 1]
            n = max(1, int(np.ceil((b - a) / self.STEP - 1e-9)))
            vk = self.v[k]
            for j in range(n):
                t_s = a + (b - a) * j / n
                c = K_DRAG * float(np.sqrt(vk @ vk))
                ts.append(t_s); ps.append(p); vs.append(vk); cs.append(c)
                tau = (b - a) / n
                phi, psi, dphi, dpsi = basis(tau, c)
                p = p + vk * phi + G * psi
                vk = vk * dphi + G * dpsi
            self.P.append(p)
            self.vin.append(vk)
        self.ts, self.ps, self.vs, self.cs = np.array(ts), np.array(ps), np.array(vs), np.array(cs)

    def _sub(self, t):
        return np.clip(np.searchsorted(self.ts, t, side="right") - 1, 0, len(self.ts) - 1)

    def pos(self, t):
        t = np.atleast_1d(np.asarray(t, float))
        j = self._sub(t)
        phi, psi, _, _ = basis(t - self.ts[j], self.cs[j])
        return self.ps[j] + self.vs[j] * phi[:, None] + G[None] * psi[:, None]

    def vel(self, t):
        t = np.atleast_1d(np.asarray(t, float))
        j = self._sub(t)
        _, _, dphi, dpsi = basis(t - self.ts[j], self.cs[j])
        return self.vs[j] * dphi[:, None] + G[None] * dpsi[:, None]

    def contact(self, k):
        return self.P[k], self.vin[k], self.v[k]

    def to_dict(self):
        return {"T": [round(float(x), 4) for x in self.T], "kinds": self.kinds,
                "p0": [round(float(x), 4) for x in self.p0], "v": np.round(self.v, 4).tolist()}

    @staticmethod
    def from_dict(d):
        return Chain(d["T"], d["kinds"], d["p0"], d["v"])


def refine(cam, C: WindowCands, res: FitResult, start_prior, end_prior, sigma_px=2.0, f_scale=1.5,
           max_nfev=80, idx=None, init: "Chain | None" = None):
    """Final fit of a selected flight in true reprojection error with a robust (soft-L1) loss:
    parameters are the start position, the velocity of each piece and the contact times; the
    model is the quadratic-drag Chain. Observations: candidate indices `idx` (default: the
    flight's associated detections). init: start from this Chain instead of the linear fit.
    Returns (Chain, cost). max_nfev=0: no optimisation, the cost of the start point."""
    from scipy.optimize import least_squares
    tr = init if init is not None else PathTraj(res)
    T, kinds = np.asarray(tr.T, float).copy(), list(tr.kinds)
    K = len(T) - 2
    idx = res.inl_idx if idx is None else idx
    to, no = C.t[idx], C.n[idx]
    f = cam.f
    cam_c = np.asarray(cam.C, float)
    net_ok = NET in kinds
    if init is not None:
        x0 = np.r_[init.p0, init.v.ravel(), T[1:-1]]
    else:
        x0 = np.r_[tr.theta[:3], tr.start_vels().ravel(), T[1:-1]]
    nv = 3 * (K + 1)
    lo = np.full(len(x0), -np.inf)
    hi = np.full(len(x0), np.inf)
    for i in range(K):
        gap = min(T[i + 1] - T[i], T[i + 2] - T[i + 1])
        d = max(0.005, min(0.06, 0.45 * gap))
        lo[3 + nv + i], hi[3 + nv + i] = T[i + 1] - d, T[i + 1] + d
    x0 = np.clip(x0, lo + 1e-9, hi - 1e-9)
    ts_v = np.linspace(T[0], T[-1], max(4, int((T[-1] - T[0]) / 0.04)))[1:-1]

    def unpack(x):
        TT = T.copy()
        TT[1:-1] = x[3 + nv:]
        return Chain(TT, kinds, x[:3], x[3:3 + nv])

    def fun(x):
        ch = unpack(x)
        out = []
        if len(to):
            X = ch.pos(to)
            out.append(((cam.project_norm(X) - no) * f / sigma_px).ravel())
        m, sg = start_prior
        out.append((ch.p0 - m) / np.asarray(sg))
        if end_prior is not None:
            m, sg = end_prior
            out.append((ch.P[-1] - m) / np.asarray(sg))
        for k in range(1, K + 1):
            kind = kinds[k]
            if kind not in PLANE:
                continue
            ax, val = PLANE[kind]
            Pk, vin, vout = ch.contact(k)
            e, se, a_t, sa = REST[kind]
            r = [(Pk[ax] - val) / 0.003]
            if kind == NET:         # the net is a wall below the tape only
                r.append(max(0.0, float(Pk[2]) - net_tape_height(float(Pk[0]))) / 0.02)
                r.append(max(0.0, abs(float(Pk[0])) - HW) / 0.02)
            for d in range(3):
                if d == ax:
                    r.append((vout[d] + e * vin[d]) / (se * abs(vin[d]) + 0.8))
                else:
                    r.append((vout[d] - a_t * vin[d]) / (sa * abs(vin[d]) + 1.5))
            out.append(np.array(r))
        # physical bounds as one-sided penalties
        X = ch.pos(ts_v)
        pen = [np.maximum(0, -X[:, 2]),
               np.maximum(0, (np.abs(X[:, 0]) - HW) * (X[:, 2] < enclosure_h(X[:, 1]))),
               np.maximum(0, (np.abs(X[:, 1]) - HL) * (X[:, 2] < 4.0)),
               np.maximum(0, MIN_CAM_DIST - np.linalg.norm(X - cam_c, axis=1))]
        if end_prior is not None:
            # the point went on (a next hit): the ball stayed inside the court volume at any height
            pen += [np.maximum(0, np.abs(X[:, 0]) - (HW + 0.3)), np.maximum(0, np.abs(X[:, 1]) - (HL + 0.3))]
        if not net_ok:
            cross = np.sign(X[:-1, 1]) * np.sign(X[1:, 1]) < 0
            pen.append(np.maximum(0, net_tape_height(X[:-1, 0]) - X[:-1, 2]) * cross * (np.abs(X[:-1, 0]) < HW))
        out.append(np.concatenate(pen) / 0.03)
        return np.concatenate(out)

    if max_nfev == 0:            # evaluate the cost of the start point only
        r = fun(x0)
        return unpack(x0), float(0.5 * f_scale ** 2 * np.sum(2.0 * (np.sqrt(1.0 + (r / f_scale) ** 2) - 1.0)))
    try:
        sol = least_squares(fun, x0, bounds=(lo, hi), loss="soft_l1", f_scale=f_scale, max_nfev=max_nfev,
                            x_scale="jac")
        x = sol.x
        cost = float(sol.cost)
    except Exception:
        x, cost = x0, float("nan")
    return unpack(x), cost


def drop_contact(chain: "Chain", k: int) -> "Chain":
    """The chain without boundary k (the piece before it runs on to the next boundary)."""
    T = np.delete(np.asarray(chain.T, float), k)
    kinds = [x for i, x in enumerate(chain.kinds) if i != k]
    return Chain(T, kinds, chain.p0, np.delete(chain.v, k, axis=0))


def contact_evidence(cam, C: WindowCands, chain: "Chain", idx, start_prior, end_prior, max_nfev=60) -> list:
    """Per interior contact of `chain` (one value per boundary 1..K, in order): how much worse the
    best path without that contact explains the same detections and hit priors (cost units of
    refine, ~ (px / sigma)^2 / 2 per point). A contact the data needs scores high; a contact the
    path could do without (an unseen rebound guessed from a change of direction) scores near 0."""
    _, c_with = refine(cam, C, None, start_prior, end_prior, idx=idx, init=chain, max_nfev=0)
    out = []
    for k in range(1, len(chain.T) - 1):
        try:
            _, c_wo = refine(cam, C, None, start_prior, end_prior, idx=idx, init=drop_contact(chain, k),
                             max_nfev=max_nfev)
        except Exception:
            c_wo = float("nan")
        out.append(float(c_wo - c_with) if np.isfinite(c_wo) else float("nan"))
    return out


def sub_chain(chain: "Chain", ta: float, tb: float) -> "Chain":
    """The part of `chain` over [ta, tb] (contacts inside kept), as a Chain of its own."""
    T = np.asarray(chain.T, float)
    ks = [k for k in range(1, len(T) - 1) if ta < T[k] < tb]
    v0 = chain.vel(ta)[0]
    return Chain([ta] + [T[k] for k in ks] + [tb], [HIT] + [chain.kinds[k] for k in ks] + [END],
                 chain.pos(ta)[0], np.vstack([v0] + [chain.v[k] for k in ks]))


def join_at_hit(a: "Chain", b: "Chain") -> "Chain":
    """One chain made of `a` then `b` (b starts where a ends), with a HIT boundary between them:
    the velocity may jump there. (b's own start position is replaced by a's end.)"""
    return Chain(list(a.T) + list(b.T[1:]), list(a.kinds[:-1]) + [HIT] + list(b.kinds[1:]),
                 a.p0, np.vstack([a.v, b.v]))


def no_hit_variants(ch: "Chain", k: int) -> list:
    """Chains without the hit at boundary k, as starting points for the 'no racket contact'
    fit: the piece before k running on (a's velocity); the piece after k run backwards to the
    start (b's velocity); and a floor bounce in place of the hit (the ball bounced past the
    player)."""
    out = [drop_contact(ch, k)]
    dt = ch.T[k] - ch.T[0]
    vb = ch.v[k]
    p0 = ch.P[k] - vb * dt + 0.5 * G * dt ** 2
    v = np.delete(ch.v, k, axis=0)
    v[k - 1] = vb - G * dt
    if k - 1 == 0:
        out.append(Chain(np.delete(ch.T, k), [x for i, x in enumerate(ch.kinds) if i != k], p0, v))
    kinds = list(ch.kinds)
    kinds[k] = FLOOR
    out.append(Chain(ch.T, kinds, ch.p0, ch.v))
    return out


def passive_contact_ok(chain: "Chain", k: int, n_sigma=2.5) -> bool:
    """Whether contact k of a fitted chain is physically a passive bounce/rebound: the normal
    velocity reverses with a restitution within n_sigma of REST, and the tangential velocity keeps
    its direction and roughly its size. refine's robust loss lets a racket contact pass as a
    'bounce' at a modest cost; this is the hard check."""
    kind = chain.kinds[k]
    if kind not in PLANE:
        return False
    ax, _ = PLANE[kind]
    _, vin, vout = chain.contact(k)
    e, se, a_t, sa = REST[kind]
    if vin[ax] * vout[ax] >= 0:
        return False
    if abs(abs(vout[ax]) / max(1e-6, abs(vin[ax])) - e) > n_sigma * se + 0.8 / max(1.0, abs(vin[ax])):
        return False
    ti, to = np.delete(vin, ax), np.delete(vout, ax)
    ni, no = float(np.linalg.norm(ti)), float(np.linalg.norm(to))
    if ni < 1.0 and no < 1.5:
        return True
    if ni * no > 0 and float(ti @ to) / (ni * no) < np.cos(np.radians(25)):
        return False
    return abs(no / max(1e-6, ni) - a_t) <= n_sigma * sa + 1.5 / max(1.0, ni)


def energy_gain(chain: "Chain") -> float:
    """Largest speed gain (m/s) at a passive contact (0 when none gains). Contacts on the hitter's
    own side within 0.6 s of the hit are left out: there a 'bounce' that speeds the ball up is
    usually the incoming ball's bounce followed by the hit (an early Astra hit time, `before_hit`)."""
    g = 0.0
    own = np.sign(chain.p0[1])
    for k in range(1, len(chain.T) - 1):
        if chain.kinds[k] in PLANE:
            P_, vin, vout = chain.contact(k)
            if np.sign(P_[1]) == own and chain.T[k] - chain.T[0] < 0.6:
                continue
            g = max(g, float(np.linalg.norm(vout) - np.linalg.norm(vin)))
    return g


def ray_aligned_s(cam, chain: "Chain", *, fps: float, min_speed=4.0, max_img_px=1.0) -> float:
    """Seconds of the path that move fast in 3D (> min_speed m/s) but barely in the image
    (< max_img_px px per frame): motion along the camera ray. A real ball does that only for an
    instant; a long stretch is a degenerate fit that explains a still blob (or nothing) by a ball
    flying towards or away from the lens."""
    t = np.arange(chain.T[0], chain.T[-1], 1.0 / fps)
    if len(t) < 3:
        return 0.0
    X = chain.pos(t)
    img = np.linalg.norm(np.diff(cam.project_norm(X), axis=0), axis=1) * cam.f
    sp = np.linalg.norm(np.diff(X, axis=0), axis=1) * fps
    return float(np.sum((img < max_img_px) & (sp > min_speed)) / fps)


# ---------------------------------------------------------------------------
# Outcome of a flight
# ---------------------------------------------------------------------------

def side_of(y):
    return "near" if y < 0 else "far"


def outcome_of(tr, hitter_side: str, is_serve: bool, server_x: float | None = None):
    """Events and an outcome guess for a flight trajectory `tr` (Chain or PathTraj; SCHEMA §2.1).
    Returns (contacts list of dicts, outcome, first-bounce-in flag)."""
    if isinstance(tr, FitResult):
        tr = PathTraj(tr)
    contacts = []
    crossed_t = None
    # time the ball crosses the net plane towards the opponent
    ts = np.linspace(tr.T[0], tr.T[-1], max(3, int((tr.T[-1] - tr.T[0]) * 100)))
    Y = tr.pos(ts)[:, 1]
    opp = 1.0 if hitter_side == "near" else -1.0
    over = np.nonzero(Y * opp > 0)[0]
    if len(over):
        crossed_t = float(ts[over[0]])
    outcome, first_in = None, None
    for k in range(1, len(tr.T) - 1):
        kind = tr.kinds[k]
        if kind == HIT:
            continue
        X, vin, vout = tr.contact(k)
        t = float(tr.T[k])
        after_net = crossed_t is not None and t >= crossed_t - 1e-6
        c = {"kind": kind, "t": t, "pos": X, "v_in": vin, "v_out": vout, "k": k, "after_net": after_net}
        if kind == FLOOR:
            c["type"] = "bounce"
            if outcome is None:
                if after_net and X[1] * opp > 0:
                    inside = abs(X[0]) <= HW and abs(X[1]) <= HL
                    if is_serve:
                        box = abs(X[1]) <= SERVICE and (server_x is None or np.sign(X[0]) != np.sign(server_x)
                                                        or abs(X[0]) < 0.05)
                        inside = inside and box
                    c["in"] = bool(inside)
                    first_in = bool(inside)
                    if inside:
                        outcome = "in"
                    elif is_serve:
                        outcome = "fault_long" if abs(X[1]) > SERVICE else "fault_box"
                    else:
                        outcome = "out_back"
                elif crossed_t is not None and X[1] * opp <= 0:
                    # a bounce on the hitter's own side and only then over the net: physically this is
                    # the incoming ball bouncing before the hit (the hit time is anchored too early)
                    c["before_hit"] = True
                else:
                    c["in"] = False          # bounced on the hitter's own side (net or a miss)
                    first_in = False
                    outcome = "net"
        elif kind == NET:
            c["type"] = "net"
            if outcome is None:
                outcome = "net"
        else:
            c["type"] = "wall"
            c["wall"] = wall_name(kind, X)
            if outcome is None and after_net:
                if kind in (BACK_NEAR, BACK_FAR):
                    outcome = "out_back"
                else:
                    left = (X[0] < 0) == (hitter_side == "near")
                    outcome = "out_left" if left else "out_right"
        contacts.append(c)
    if outcome is None:
        if crossed_t is None:
            outcome = "net"
        else:
            outcome = "volleyed"         # played before any contact (fine unless it was going out)
    return contacts, outcome, first_in
