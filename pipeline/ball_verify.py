#!/usr/bin/env python3
"""Ball candidate verifier (ball tracker v3): a tiny CNN that scores "is this candidate the ball".

Input per candidate (docs/BALL.md, "Candidate verifier"):
  - a 32x32 crop around the candidate from its frame at full resolution: B, G, R and the absolute
    green differences to the previous and the next frame (5 channels);
  - the same 5 channels over a 64x64 context, averaged down to 32x32 (who is around it: a head on a
    body, a racket in a hand, an empty floor);
  - the candidate's blob features (size, box, peak/mean difference, crowd, image position).

Labels are weak, from the v2 flights (`label_rally`): positives are inliers of well-fitted flights,
mid-flight and with continuous support; negatives are the other candidates of the same frames, far
from the ball (heads, rackets, feet, shadows, people on the other courts).

  python pipeline/ball_verify.py dataset [--rallies ...]   # crops + labels -> work/<m>/ball/verif_train/
  python pipeline/ball_verify.py train                     # -> pipeline/models/ball_verifier.pt
  python pipeline/ball_verify.py score [--workers 4]       # scores of every cached candidate -> work/<m>/ball/verif/
  python pipeline/ball_verify.py sheet                     # hand-check sheet of verifier decisions
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ball  # noqa: E402
import ball_flight as bf  # noqa: E402

ROOT = ball.ROOT
MODEL_PATH = os.path.join(ROOT, "pipeline", "models", "ball_verifier.pt")
HALF, CTX = 16, 32           # crop half sizes (px): 32x32 centre, 64x64 context
NCH = 10
NFEAT = 8
# candidates with a peak difference below MIN_DMAX are not scored (22 % of all, 0.1 % of the ball
# positives): they get the score WEAK
MIN_DMAX = 18
WEAK = 0.15
# rallies never used for training or validation: the eye-check rallies of docs/BALL.md
EVAL_RALLIES = ("r018", "r019", "r027", "r028", "r031", "r075", "r123", "r162", "r165", "r191")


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
    """(N, 8) float32 blob features from candidate rows (ball.CAND_FIELDS)."""
    a = np.asarray(a, np.float64)
    return np.c_[np.log1p(a[:, 3]) / 6, a[:, 4] / 64, a[:, 5] / 64, a[:, 6] / 100, a[:, 7] / 100,
                 np.log1p(np.maximum(a[:, 10], 0)) / 6, a[:, 1] / 1920, a[:, 2] / 1080].astype(np.float32)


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
# Weak labels from the v2 flights
# ---------------------------------------------------------------------------

def cands_file(match: str, t0: float, t1: float) -> str:
    return os.path.join(ROOT, "work", match, "ball", "cands", f"cands_{ball.window_tag(t0, t1)}.npz")


def label_rally(rec: dict, arr: np.ndarray, cam, inp: np.ndarray, fps=50.0):
    """Weak labels for the raw candidate rows `arr` of a rally window from its v2 record.
    Returns (idx, label, kind) arrays; kind: 0 positive, 1 negative inside a person box, 2 other
    negative."""
    fr = arr[:, 0].astype(np.int64)
    order = np.argsort(fr, kind="stable")
    fs = fr[order]
    lab = {}
    for f in rec["flights"]:
        if not f["n_inliers"] or f["rms_px"] is None or f["rms_px"] > 2.6 or f["n_inliers"] < 15 \
                or f["obs_share"] < 0.4:
            continue
        ch = bf.Chain.from_dict(f["chain"])
        inl = np.array(sorted(f["inliers"]), np.int64)
        for k, fi in enumerate(inl):
            t = fi / fps
            if t - ch.T[0] < 0.12 or ch.T[-1] - t < 0.12:
                continue
            near4 = np.sum(np.abs(inl - fi) <= 4)
            a, b = np.searchsorted(fs, [fi, fi + 1])
            ii = order[a:b]
            if not len(ii):
                continue
            uv = cam.project(ch.pos(np.array([t])))[0]
            d = np.linalg.norm(arr[ii, 1:3] - uv, axis=1)
            j = int(np.argmin(d))
            if d[j] > 3.0:
                continue
            pos = ii[j]
            if near4 < (8 if inp[pos] else 6):
                continue
            lab[pos] = 0
            for m, dd in zip(ii, np.linalg.norm(arr[ii, 1:3] - arr[pos, 1:3], axis=1)):
                if dd > 25 and m not in lab:
                    lab[m] = 1 if inp[m] else 2
    idx = np.array(sorted(lab), np.int64)
    kind = np.array([lab[i] for i in idx], np.int64)
    return idx, (kind == 0).astype(np.int64), kind


# ---------------------------------------------------------------------------
# Dataset (decode the rally windows of the training rallies once)
# ---------------------------------------------------------------------------

def _person_flags(match, arr, cam, t0, t1):
    C = ball.Cands(arr, cam, 50.0)
    C.mark_people(ball.load_person_boxes(match, t0, t1))
    inp = np.zeros(len(arr), bool)
    order = np.argsort(arr[:, 0], kind="stable")
    inp[order] = C.inp
    q = np.zeros(len(arr))
    q[order] = C.q
    return inp, q


def window_crops(video: str, t0: float, t1: float, arr: np.ndarray, sel: np.ndarray):
    """Crops of the candidate rows `sel` of `arr` (decoded as the detector decoded the window)."""
    fr = arr[:, 0].astype(np.int64)
    want = {}
    for i in sel:
        want.setdefault(int(fr[i]), []).append(int(i))
    X = np.zeros((len(sel), NCH, 2 * HALF, 2 * HALF), np.uint8)
    pos = {int(i): k for k, i in enumerate(sel)}
    buf = []
    for fi, img in ball.iter_frames(video, t0, t1, threads=1):
        buf.append((fi, img))
        if len(buf) > 3:
            buf.pop(0)
        if len(buf) < 3:
            continue
        (_, a), (fb, b), (_, c) = buf
        if fb in want:
            ii = want.pop(fb)
            X[[pos[i] for i in ii]] = frame_crops(a, b, c, arr[ii, 1:3])
        if not want:
            break
    return X


def _dataset_job(args):
    match, rid, out = args
    import cv2
    cv2.setNumThreads(1)
    pth = ball._paths(match)
    cam = ball.Camera(json.load(open(pth["cal"])))
    rec = json.load(open(os.path.join(pth["ball"], "rallies_v2", f"{rid}.json")))
    if "error" in rec:
        return rid, 0
    t0, t1 = rec["t0"], rec["t1"]
    arr = np.load(cands_file(match, t0, t1))["cands"]
    inp, q = _person_flags(match, arr, cam, t0, t1)
    idx, y, kind = label_rally(rec, arr, cam, inp)
    rng = np.random.default_rng(int(rid[1:]))
    # keep every positive, a third of the in-person negatives (about 20 per frame otherwise); other
    # negatives sampled, weighted towards the strong ones (weak blobs are easy)
    r = rng.random(len(kind))
    keep = (kind == 0) | ((kind == 1) & (r < 0.35)) | ((kind == 2) & (r < 0.04 + 0.5 * q[idx]))
    idx, y, kind = idx[keep], y[keep], kind[keep]
    X = window_crops(ball.find_video(match), t0, t1, arr, idx)
    np.savez_compressed(out, X=X, F=cand_features(arr[idx]), y=y, kind=kind, idx=idx,
                        frame=arr[idx, 0], uv=arr[idx, 1:3], t0=t0, t1=t1)
    return rid, len(idx)


def build_dataset(match: str, rallies=None, workers=4, n_max=400):
    import multiprocessing as mp
    out_dir = os.path.join(ROOT, "work", match, "ball", "verif_train")
    os.makedirs(out_dir, exist_ok=True)
    recs = sorted(glob.glob(os.path.join(ROOT, "work", match, "ball", "rallies_v2", "r*.json")))
    ids = [os.path.basename(p)[:-5] for p in recs]
    ids = [r for r in ids if r not in EVAL_RALLIES]
    if rallies:
        ids = [r for r in ids if r in rallies]
    else:
        ids = ids[::max(1, len(ids) // n_max)][:n_max]
    todo = [(match, r, os.path.join(out_dir, f"{r}.npz")) for r in ids
            if not os.path.exists(os.path.join(out_dir, f"{r}.npz"))]
    print(f"[verif] dataset: {len(todo)} of {len(ids)} rallies to do", file=sys.stderr, flush=True)
    with mp.get_context("fork").Pool(workers) as pool:
        for rid, n in pool.imap_unordered(_dataset_job, todo):
            print(f"[verif] {rid}: {n} samples", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# Training
# ---------------------------------------------------------------------------

def _augment(torch, x):
    # flips and 90-degree turns: the ball has no orientation, a streak can go any way
    if np.random.rand() < 0.5:
        x = x.flip(3)
    if np.random.rand() < 0.5:
        x = x.flip(2)
    return x


def train(match: str, epochs=12, val_frac=0.2, seed=0, neg_ratio=4):
    torch = _torch()
    torch.manual_seed(seed)
    files = sorted(glob.glob(os.path.join(ROOT, "work", match, "ball", "verif_train", "r*.npz")))
    rng = np.random.default_rng(seed)
    ids = [os.path.basename(p)[:-4] for p in files]
    val_ids = set(rng.choice(ids, max(1, int(len(ids) * val_frac)), replace=False))
    D = {"tr": [], "va": []}
    for p, rid in zip(files, ids):
        d = np.load(p)
        if not len(d["y"]):
            continue
        y, kind = d["y"], d["kind"]
        # at most neg_ratio negatives per positive per rally (memory)
        npos = int(y.sum())
        neg = np.nonzero(y == 0)[0]
        neg = rng.permutation(neg)[: neg_ratio * max(npos, 20)]
        sel = np.sort(np.r_[np.nonzero(y == 1)[0], neg])
        D["va" if rid in val_ids else "tr"].append((d["X"][sel], d["F"][sel], y[sel], kind[sel]))
    cat = {k: [np.concatenate([a[j] for a in v]) for j in range(4)] for k, v in D.items()}
    Xtr, Ftr, ytr, ktr = cat["tr"]
    Xva, Fva, yva, kva = cat["va"]
    print(f"[verif] train {len(ytr)} ({ytr.sum()} pos), val {len(yva)} ({yva.sum()} pos) from "
          f"{len(ids) - len(val_ids)}/{len(val_ids)} rallies", file=sys.stderr, flush=True)
    net = make_net()
    opt = torch.optim.AdamW(net.parameters(), lr=2e-3, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=3e-3, total_steps=epochs * (len(ytr) // 256 + 1))
    # balance: positives and in-person negatives weighted up
    w_cls = np.where(ytr == 1, 0.5 * len(ytr) / max(1, ytr.sum()), 1.0) * np.where(ktr == 1, 2.0, 1.0)
    Xt, Ft = torch.from_numpy(Xtr), torch.from_numpy(Ftr)
    yt, wt = torch.from_numpy(ytr.astype(np.float32)), torch.from_numpy(w_cls.astype(np.float32))
    lossf = torch.nn.BCEWithLogitsLoss(reduction="none")
    for ep in range(epochs):
        net.train()
        perm = torch.randperm(len(yt))
        tl, t = 0.0, time.time()
        for i in range(0, len(perm), 256):
            b = perm[i:i + 256]
            x = _augment(torch, Xt[b])
            loss = (lossf(net(x, Ft[b]), yt[b]) * wt[b]).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            tl += float(loss.detach()) * len(b)
        net.eval()
        s = predict(net, Xva, Fva)
        print(f"[verif] epoch {ep}: loss {tl / len(yt):.4f}, val " + val_report(s, yva, kva) +
              f" ({time.time() - t:.0f} s)", file=sys.stderr, flush=True)
    os.makedirs(os.path.dirname(MODEL_PATH), exist_ok=True)
    torch.save(net.state_dict(), MODEL_PATH)
    return MODEL_PATH


def val_report(s, y, kind) -> str:
    out = []
    for th in (0.3, 0.5, 0.7):
        p = s >= th
        prec = (p & (y == 1)).sum() / max(1, p.sum())
        rec = (p & (y == 1)).sum() / max(1, (y == 1).sum())
        out.append(f"@{th}: P {prec:.3f} R {rec:.3f}")
    fp_inp = (s[kind == 1] >= 0.5).mean() if (kind == 1).any() else float("nan")
    return ", ".join(out) + f", in-person neg >=0.5: {fp_inp:.3f}"


# ---------------------------------------------------------------------------
# Scoring every cached candidate
# ---------------------------------------------------------------------------

def score_path(match: str, cpath: str) -> str:
    return os.path.join(ROOT, "work", match, "ball", "verif", os.path.basename(cpath).replace("cands_", "verif_").replace(".npz", ".npy"))


def _score_job(args):
    match, cpath = args
    import cv2
    cv2.setNumThreads(1)
    os.environ["BALL_TORCH_THREADS"] = "1"
    out = score_path(match, cpath)
    if os.path.exists(out):
        return cpath, 0, 0.0
    t = time.time()
    net = _W.get("net") or load_model()
    _W["net"] = net
    a, b = map(float, os.path.basename(cpath)[6:-4].split("_"))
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

    for fi, img in ball.iter_frames(ball.find_video(match), a, b, threads=1):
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
    files = sorted(glob.glob(os.path.join(ROOT, "work", match, "ball", "cands", "cands_*.npz")))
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


# ---------------------------------------------------------------------------
# Hand check
# ---------------------------------------------------------------------------

def check_sheet(match: str, n=40, seed=1, out=None):
    """Crops of n verifier decisions on the eval rallies (never trained on): half scored >= 0.5,
    half < 0.5 among strong candidates, for an eye check. Writes the sheet and a JSON key."""
    import cv2
    rng = np.random.default_rng(seed)
    pth = ball._paths(match)
    items = []
    for rid in EVAL_RALLIES:
        rec = json.load(open(os.path.join(pth["ball"], "rallies_v2", f"{rid}.json")))
        cp = cands_file(match, rec["t0"], rec["t1"])
        s = load_scores(match, cp)
        if s is None:
            continue
        arr = np.load(cp)["cands"]
        q = np.clip((arr[:, 6] - 15) / 50, 0, 1) / (1 + np.maximum(arr[:, 10], 0) / 30)
        ok = np.isfinite(s) & (q >= 0.15)
        for want_hi in (True, False):
            pool = np.nonzero(ok & ((s >= 0.5) if want_hi else (s < 0.5)))[0]
            for i in rng.choice(pool, min(2, len(pool)), replace=False):
                items.append((rid, rec["t0"], rec["t1"], int(i), float(arr[i, 0]), arr[i, 1:3].tolist(), float(s[i])))
    rng.shuffle(items)
    items = items[:n]
    tiles = []
    for rid, t0, t1, i, f, uv, sc in items:
        tiles.append(dict(t=f / 50, win=(t0, t1), c=uv, marks=[(uv[0], uv[1], (0, 0, 255))],
                          label=f"#{len(tiles)} {rid}"))
    out = out or os.path.join(ROOT, "work", "ball_check", "v3", "verifier_check.jpg")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    ball.crop_sheet(ball.find_video(match), tiles, out, half=40, zoom=3, cols=8)
    with open(out.replace(".jpg", ".json"), "w") as fh:
        json.dump([dict(n=k, rally=it[0], frame=it[4], uv=it[5], score=round(it[6], 3)) for k, it in enumerate(items)], fh, indent=1)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["dataset", "train", "score", "sheet"])
    ap.add_argument("--match", default="court7_2026-12-16")
    ap.add_argument("--rallies", nargs="*")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--epochs", type=int, default=12)
    a = ap.parse_args(argv)
    if a.cmd == "dataset":
        build_dataset(a.match, a.rallies, a.workers)
    elif a.cmd == "train":
        print(train(a.match, a.epochs))
    elif a.cmd == "score":
        score_all(a.match, a.workers, a.rallies)
    else:
        print(check_sheet(a.match))


if __name__ == "__main__":
    main()
