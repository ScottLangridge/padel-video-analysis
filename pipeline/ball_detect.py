"""Ball candidates: per-frame moving blobs of the source video, their cache, and the container the
tracker reads them through (docs/BALL.md, Method §1).

Every source frame (50 fps, full resolution): symmetric 3-frame difference on the green channel,
blobs on a 4x4 grid, quality prior from peak difference and crowding.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

import cv2
import numpy as np

from ball_cache import BallCache
from ball_camera import Camera, search_region
from ball_params import P

CAND_FIELDS = ("frame", "u", "v", "npx", "w", "h", "dmax", "dmean", "rb", "gb", "crowd")
# crowd: moving pixels of OTHER blobs within the same 16 px-grid region (player bodies, racket
# swings, people on the neighbouring courts): an isolated blob is far more likely the ball
SOURCE_FPS_DEFAULT = 50.0   # fps the candidate frames are counted in when a caller gives none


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
    """Ball candidates from an iterator of (frame_index, BGR image). Returns float32 (N, 11) with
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
        self.q = quality_prior(self.a)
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


def quality_prior(a: np.ndarray) -> np.ndarray:
    """Quality prior in [0, 1] of candidate rows (CAND_FIELDS): strong, compact, isolated
    differences are more ball-like."""
    return np.clip((a[:, 6] - 15) / 50, 0, 1) / (1 + np.maximum(a[:, 10], 0) / 30)


# ---------------------------------------------------------------------------
# Window caches
# ---------------------------------------------------------------------------

def detect_window(video: str, cal: dict, t0: float, t1: float, cpath: str, threads=1, prm=P, masks=()) -> str:
    """Candidates of [t0, t1) cached in cpath (skipped when present). masks: burned-in overlays
    (config.burned_in_masks)."""
    if os.path.exists(cpath):
        return cpath
    cam = Camera(cal)
    region = search_region(cal, cam, prm["sky_z"], masks)
    t = time.time()
    arr = detect_candidates(iter_frames(video, t0, t1, threads=threads), region, prm)
    tmp = cpath + ".tmp.npz"
    np.savez_compressed(tmp, cands=arr, fields=np.array(CAND_FIELDS), detect_s=time.time() - t)
    os.replace(tmp, cpath)          # atomic: an interrupted run leaves no half-written cache
    return cpath


def _detect_job(args):
    video, cal, t0, t1, cpath, masks = args
    cv2.setNumThreads(1)
    t = time.time()
    p = detect_window(video, cal, t0, t1, cpath, masks=masks)
    print(f"[ball] candidates {t0:.1f}-{t1:.1f} in {time.time() - t:.0f} s", file=sys.stderr, flush=True)
    return p


def detect_all(video: str, cal: dict, windows: list, cache: BallCache, workers=5, masks=()):
    """Candidates for many windows, in parallel processes (each ffmpeg + numpy on ~1 core).
    Resumable: windows with a cache file are skipped."""
    import multiprocessing as mp
    os.makedirs(cache.cands_dir, exist_ok=True)
    todo = [(video, cal, a, b, cache.cands(a, b), masks) for a, b in windows
            if not os.path.exists(cache.cands(a, b))]
    print(f"[ball] candidates: {len(todo)} of {len(windows)} windows to do", file=sys.stderr, flush=True)
    with mp.get_context("fork").Pool(workers) as pool:
        for _ in pool.imap_unordered(_detect_job, todo):
            pass


def load_window_cands(cache: BallCache, t0: float, t1: float, cam: Camera, fps=SOURCE_FPS_DEFAULT):
    """Candidates of the rally window [t0, t1) from its cache (None when there is none), with the
    verifier scores when they exist, static blobs marked."""
    p = cache.cands(t0, t1)
    if not os.path.exists(p):
        return None
    arr = np.load(p)["cands"]
    f0, f1 = t0 * fps, t1 * fps
    m = (arr[:, 0] >= f0) & (arr[:, 0] < f1)
    C = Cands(arr[m], cam, fps)
    sp = cache.verif_for(p)
    if os.path.exists(sp):
        C.set_scores(np.load(sp)[m])
    C.mark_static()
    return C
