#!/usr/bin/env python3
"""Ball candidate verifier: a tiny CNN that scores "is this candidate the ball".

Input per candidate (docs/BALL.md, "Candidate verifier"):
  - a 32x32 crop around the candidate from its frame at full resolution: B, G, R and the absolute
    green differences to the previous and the next frame (5 channels);
  - the same 5 channels over a 64x64 context, averaged down to 32x32 (who is around it: a head on a
    body, a racket in a hand, an empty floor);
  - the candidate's blob features (size, box, peak/mean difference, crowd, image position).

Training (weak labels, dataset, train) and the hand-check sheet: tools/ball/verifier_train.py.

  python pipeline/ball_verify.py score [--workers 4]       # scores of every cached candidate -> work/<m>/ball/verif/
"""

from __future__ import annotations

import argparse
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import match_cli  # noqa: E402
from ball_cache import BallCache, find_video, window_of  # noqa: E402
from ball_detect import iter_frames  # noqa: E402

# str and abspath on purpose (not artefacts.ROOT, a resolved Path): MODEL_PATH is an os.path string
# built from the unresolved location, as before the tidy-up.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_PATH = os.path.join(ROOT, "pipeline", "models", "ball_verifier.pt")
HALF, CTX = 16, 32           # crop half sizes (px): 32x32 centre, 64x64 context
NCH = 10
NFEAT = 8
# candidates with a peak difference below MIN_DMAX are not scored (22 % of all, 0.1 % of the ball
# positives): they get the score WEAK
MIN_DMAX = 18
WEAK = 0.15
# feature normalisation: part of the trained network's input contract, not the video size
FEATURE_NORM_W, FEATURE_NORM_H = 1920, 1080


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

def frame_crops(prev: np.ndarray, cur: np.ndarray, nxt: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """(N, 10, 32, 32) uint8 crops for candidates at uv (N x 2 px) of frame `cur` (BGR): B, G, R,
    |G - G_prev|, |G - G_next| over the 32x32 centre, then the same over the 64x64 context averaged
    2x2 (cv2 INTER_AREA, rounded)."""
    import cv2
    n = len(uv)
    out = np.zeros((n, NCH, 2 * HALF, 2 * HALF), np.uint8)
    if n == 0:
        return out
    P_ = CTX
    h, w = cur.shape[:2]
    ui = np.clip(np.round(uv[:, 0]).astype(int), 0, w - 1) + P_
    vi = np.clip(np.round(uv[:, 1]).astype(int), 0, h - 1) + P_
    g = np.ascontiguousarray(cur[:, :, 1])
    border = dict(borderType=cv2.BORDER_CONSTANT, value=0)
    pc = cv2.copyMakeBorder(cur, P_, P_, P_, P_, **border)
    pp = cv2.copyMakeBorder(cv2.absdiff(g, np.ascontiguousarray(prev[:, :, 1])), P_, P_, P_, P_, **border)
    pn = cv2.copyMakeBorder(cv2.absdiff(g, np.ascontiguousarray(nxt[:, :, 1])), P_, P_, P_, P_, **border)
    a, b = CTX - HALF, CTX + HALF
    for i in range(n):
        ys, xs = slice(vi[i] - CTX, vi[i] + CTX), slice(ui[i] - CTX, ui[i] + CTX)
        c, d1, d2 = pc[ys, xs], pp[ys, xs], pn[ys, xs]
        out[i, :3] = c[a:b, a:b].transpose(2, 0, 1)
        out[i, 3] = d1[a:b, a:b]
        out[i, 4] = d2[a:b, a:b]
        out[i, 5:8] = cv2.resize(c, (2 * HALF, 2 * HALF), interpolation=cv2.INTER_AREA).transpose(2, 0, 1)
        out[i, 8] = cv2.resize(d1, (2 * HALF, 2 * HALF), interpolation=cv2.INTER_AREA)
        out[i, 9] = cv2.resize(d2, (2 * HALF, 2 * HALF), interpolation=cv2.INTER_AREA)
    return out


def cand_features(a: np.ndarray) -> np.ndarray:
    """(N, 8) float32 blob features from candidate rows (ball_detect.CAND_FIELDS)."""
    a = np.asarray(a, np.float64)
    return np.c_[np.log1p(a[:, 3]) / 6, a[:, 4] / 64, a[:, 5] / 64, a[:, 6] / 100, a[:, 7] / 100,
                 np.log1p(np.maximum(a[:, 10], 0)) / 6, a[:, 1] / FEATURE_NORM_W, a[:, 2] / FEATURE_NORM_H].astype(np.float32)


def _torch():
    import torch
    torch.set_num_threads(int(os.environ.get("BALL_TORCH_THREADS", "4")))
    return torch


def make_net():
    torch = _torch()
    nn = torch.nn

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            # ~1.4 MFLOP per candidate: it runs on ~5 M candidates per match on the CPU
            self.conv = nn.Sequential(
                nn.Conv2d(NCH, 12, 3, stride=2, padding=1), nn.ReLU(),              # 16 x 16
                nn.Conv2d(12, 24, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),        # 8 x 8
                nn.Conv2d(24, 32, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2))        # 4 x 4
            self.head = nn.Sequential(nn.Linear(32 * 16 + NFEAT, 64), nn.ReLU(), nn.Dropout(0.2),
                                      nn.Linear(64, 1))
            # differences are small numbers: scale them up next to the colour channels
            sc = torch.tensor([1, 1, 1, 4, 4] * 2, dtype=torch.float32) / 255.0
            self.register_buffer("scale", sc.view(1, NCH, 1, 1))

        def forward(self, x, f):
            z = self.conv(x.float() * self.scale).flatten(1)
            return self.head(torch.cat([z, f], 1)).squeeze(1)

    return Net()


def load_model(path=MODEL_PATH):
    torch = _torch()
    net = make_net()
    net.load_state_dict(torch.load(path, map_location="cpu"))
    net.eval()
    return net


def predict(net, X: np.ndarray, F: np.ndarray, batch=4096) -> np.ndarray:
    torch = _torch()
    out = []
    with torch.no_grad():
        for i in range(0, len(X), batch):
            out.append(torch.sigmoid(net(torch.from_numpy(X[i:i + batch]), torch.from_numpy(F[i:i + batch]))).numpy())
    return np.concatenate(out) if out else np.zeros(0, np.float32)


# ---------------------------------------------------------------------------
# Scoring every cached candidate
# ---------------------------------------------------------------------------

def score_path(match: str, cpath: str, root: str | None = None) -> str:
    """Where the scores of one candidate window go; root: the ball cache root (BallCache), default the match's."""
    return BallCache(match, root=root).verif_for(cpath)


def _score_job(args):
    return score_window(*args)


def score_window(match: str, cpath: str, root: str | None = None):
    """Score one cached candidate window (cpath) into score_path(match, cpath, root), unless it exists.
    Meant for a spawned worker (single-threaded cv2/torch). Returns (cpath, n candidates, seconds)."""
    import cv2
    cv2.setNumThreads(1)
    os.environ["BALL_TORCH_THREADS"] = "1"
    out = score_path(match, cpath, root)
    if os.path.exists(out):
        return cpath, 0, 0.0
    t = time.time()
    net = _W.get("net") or load_model()
    _W["net"] = net
    a, b = window_of(cpath)
    arr = np.load(cpath)["cands"]
    fr = arr[:, 0].astype(np.int64)
    order = np.argsort(fr, kind="stable")
    fs = fr[order]
    s = np.full(len(arr), np.nan, np.float32)
    s[arr[:, 6] < MIN_DMAX] = WEAK
    feats = cand_features(arr)
    buf, pend_i, pend_x = [], [], []

    def flush():
        if pend_i:
            ii = np.concatenate(pend_i)
            s[ii] = predict(net, np.concatenate(pend_x), feats[ii])
            pend_i.clear()
            pend_x.clear()

    for fi, img in iter_frames(find_video(match), a, b, threads=1):
        buf.append((fi, img))
        if len(buf) > 3:
            buf.pop(0)
        if len(buf) < 3:
            continue
        (_, pa), (fb, pb), (_, pc) = buf
        lo, hi = np.searchsorted(fs, [fb, fb + 1])
        if hi > lo:
            ii = order[lo:hi]
            ii = ii[arr[ii, 6] >= MIN_DMAX]
            if not len(ii):
                continue
            pend_i.append(ii)
            pend_x.append(frame_crops(pa, pb, pc, arr[ii, 1:3]))
            if sum(len(x) for x in pend_i) > 2048:
                flush()
    flush()
    os.makedirs(os.path.dirname(out), exist_ok=True)
    np.save(out + ".tmp.npy", s)
    os.replace(out + ".tmp.npy", out)
    return cpath, len(arr), time.time() - t


_W = {}


def score_all(match: str, workers=4, only=None):
    """Verifier score of every candidate of every cached window (resumable: one file per window).
    Candidates whose frame was not decoded (window edges) keep NaN. Workers are spawned, not
    forked: forked torch workers deadlocked on 6 of 199 windows."""
    import multiprocessing as mp
    files = BallCache(match).all_cands()
    if only:
        files = [f for f in files if any(o in f for o in only)]
    todo = [(match, f) for f in files if not os.path.exists(score_path(match, f))]
    todo.sort(key=lambda a: -os.path.getsize(a[1]))
    print(f"[verif] scoring {len(todo)} of {len(files)} windows", file=sys.stderr, flush=True)
    t = time.time()
    if not todo:
        return
    with mp.get_context("spawn").Pool(workers) as pool:
        for k, (p, n, dt) in enumerate(pool.imap_unordered(_score_job, todo), 1):
            print(f"[verif] {k}/{len(todo)} {os.path.basename(p)}: {n} cands in {dt:.0f} s, elapsed "
                  f"{time.time() - t:.0f} s", file=sys.stderr, flush=True)


def load_scores(match: str, cpath: str) -> np.ndarray | None:
    p = score_path(match, cpath)
    return np.load(p) if os.path.exists(p) else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["score"])
    match_cli.add_match_arg(ap, help="default: the only match (config.default_match)")  # help text as before
    ap.add_argument("--rallies", nargs="*", help="only cache files whose name contains one of these")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(argv)
    score_all(match_cli.match_arg(a), a.workers, a.rallies)


if __name__ == "__main__":
    main()
