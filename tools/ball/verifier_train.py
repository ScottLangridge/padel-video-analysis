"""Training and hand check of the ball candidate verifier (pipeline/ball_verify.py: the network and
the scoring the stage runs). docs/BALL.md, Method §1b.

  .venv/bin/python -m tools.ball.verifier_train dataset [--rallies ...]  # crops + weak labels -> work/<m>/ball/verif_train/
  .venv/bin/python -m tools.ball.verifier_train train                    # -> pipeline/models/ball_verifier.pt
  .venv/bin/python -m tools.ball.verifier_train sheet                    # hand-check sheet of verifier decisions

Labels are weak, from the frozen records of the earlier tracker in work/<m>/ball/rallies_v2/
(`label_rally`; that folder is not reproducible by the current tracker, keep it): positives are
inliers of well-fitted flights, mid-flight and with continuous support; negatives are the other
candidates of the same frames, far from the ball (heads, rackets, feet, shadows, people on the
other courts). The holdout rallies (ball_config.verifier_holdout) are never used.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time

import numpy as np

from tools.pipeline_path import add_pipeline_to_path

add_pipeline_to_path()   # before the first pipeline import
from artefacts import ROOT  # noqa: E402

import ball_flight as bf  # noqa: E402
import ball_config  # noqa: E402
import match_cli  # noqa: E402
from ball_cache import BallCache, find_video, load_calibration, load_person_boxes, source_fps  # noqa: E402
from ball_camera import Camera  # noqa: E402
from ball_detect import Cands, iter_frames, quality_prior  # noqa: E402
from ball_verify import (HALF, MODEL_PATH, NCH, _torch, cand_features, frame_crops, load_scores, make_net,  # noqa: E402
                         predict)  # noqa: E402
from tools.ball.check import crop_sheet  # noqa: E402


# ---------------------------------------------------------------------------
# Weak labels from the frozen records of the earlier tracker (rallies_v2)
# ---------------------------------------------------------------------------

def label_rally(rec: dict, arr: np.ndarray, cam, inp: np.ndarray, fps: float):
    """Weak labels for the raw candidate rows `arr` of a rally window from its rallies_v2 record.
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
    C = Cands(arr, cam, source_fps(match))
    C.mark_people(load_person_boxes(match, t0, t1))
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
    for fi, img in iter_frames(video, t0, t1, threads=1):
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
    cache = BallCache(match)
    cam = Camera(load_calibration(match))
    with open(cache.records_v2(rid)) as fh:
        rec = json.load(fh)
    if "error" in rec:
        return rid, 0
    t0, t1 = rec["t0"], rec["t1"]
    arr = np.load(cache.cands(t0, t1))["cands"]
    inp, q = _person_flags(match, arr, cam, t0, t1)
    idx, y, kind = label_rally(rec, arr, cam, inp, source_fps(match))
    rng = np.random.default_rng(int(rid[1:]))
    # keep every positive, a third of the in-person negatives (about 20 per frame otherwise); other
    # negatives sampled, weighted towards the strong ones (weak blobs are easy)
    r = rng.random(len(kind))
    keep = (kind == 0) | ((kind == 1) & (r < 0.35)) | ((kind == 2) & (r < 0.04 + 0.5 * q[idx]))
    idx, y, kind = idx[keep], y[keep], kind[keep]
    X = window_crops(find_video(match), t0, t1, arr, idx)
    np.savez_compressed(out, X=X, F=cand_features(arr[idx]), y=y, kind=kind, idx=idx,
                        frame=arr[idx, 0], uv=arr[idx, 1:3], t0=t0, t1=t1)
    return rid, len(idx)


def build_dataset(match: str, rallies=None, workers=4, n_max=400):
    import multiprocessing as mp
    cache = BallCache(match)
    out_dir = cache.verif_train_dir
    os.makedirs(out_dir, exist_ok=True)
    recs = sorted(glob.glob(os.path.join(cache.records_v2(), "r*.json")))
    ids = [os.path.basename(p)[:-5] for p in recs]
    holdout = ball_config.verifier_holdout(match)
    ids = [r for r in ids if r not in holdout]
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
    files = sorted(glob.glob(os.path.join(BallCache(match).verif_train_dir, "r*.npz")))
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
# Hand check
# ---------------------------------------------------------------------------

def check_sheet(match: str, n=40, seed=1, out=None):
    """Crops of n verifier decisions on the holdout rallies (never trained on): half scored >= 0.5,
    half < 0.5 among strong candidates, for an eye check. Writes the sheet and a JSON key."""
    rng = np.random.default_rng(seed)
    cache = BallCache(match)
    items = []
    for rid in ball_config.verifier_holdout(match):
        with open(cache.records_v2(rid)) as fh:
            rec = json.load(fh)
        cp = cache.cands(rec["t0"], rec["t1"])
        s = load_scores(match, cp)
        if s is None:
            continue
        arr = np.load(cp)["cands"]
        q = quality_prior(arr)
        ok = np.isfinite(s) & (q >= 0.15)
        for want_hi in (True, False):
            pool = np.nonzero(ok & ((s >= 0.5) if want_hi else (s < 0.5)))[0]
            for i in rng.choice(pool, min(2, len(pool)), replace=False):
                items.append((rid, rec["t0"], rec["t1"], int(i), float(arr[i, 0]), arr[i, 1:3].tolist(), float(s[i])))
    rng.shuffle(items)
    items = items[:n]
    tiles = []
    fps = source_fps(match)
    for rid, t0, t1, i, f, uv, sc in items:
        tiles.append(dict(t=f / fps, win=(t0, t1), c=uv, marks=[(uv[0], uv[1], (0, 0, 255))],
                          label=f"#{len(tiles)} {rid}"))
    out = out or os.path.join(ROOT, "work", "ball_check", "v3", "verifier_check.jpg")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    crop_sheet(find_video(match), tiles, out, half=40, zoom=3, cols=8, fps=fps)
    with open(out.replace(".jpg", ".json"), "w") as fh:
        json.dump([dict(n=k, rally=it[0], frame=it[4], uv=it[5], score=round(it[6], 3)) for k, it in enumerate(items)], fh, indent=1)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["dataset", "train", "sheet"])
    match_cli.add_match_arg(ap, help="default: the only match (config.default_match)")  # help text as before
    ap.add_argument("--rallies", nargs="*")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--epochs", type=int, default=12)
    a = ap.parse_args(argv)
    match = match_cli.match_arg(a)
    if a.cmd == "dataset":
        build_dataset(match, a.rallies, a.workers)
    elif a.cmd == "train":
        print(train(match, a.epochs))
    else:
        print(check_sheet(match))


if __name__ == "__main__":
    main()
