"""Stage `appearance`: a background-subtracted colour descriptor per detection -> app/*.npz (same
rows as det/*.npz), and the descriptor distance `hellinger`."""
from __future__ import annotations

import os
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import cv2
import numpy as np

from .common import RATE, Ctx, fresh, media
from .detect import det_chunks, frames

# Separate from detection so the descriptor can change without re-running YOLO (decoding again
# costs ~0.1 CPU-s per frame, YOLO ~1 CPU-s).
# Per region (torso, legs): 12 hue bins for clearly coloured pixels (chroma max-min of BGR >= 60) and
# 6 brightness bins for the rest, L1 normalised, over FOREGROUND pixels only: pixels that differ from
# the median background of the fixed camera. Without the mask the blue court between the legs and
# around small far players dominates every histogram.
# Why chroma and fine brightness bins: the blue court tints everything, so a black shirt is BGR
# ~(54, 32, 22) and a dark olive one ~(98, 77, 64): both "blue" by hue, with HSV saturation > 100.
# Their absolute chroma is low (32, 42) and their brightness differs (V 54 vs 98): brightness is what
# separates dark clothes here. Also the mean Lab colour per region (foreground), for descriptions.
N_HUE, N_ACH = 12, 6
CHROMA_MIN = 60
V_EDGES = [45, 75, 110, 145, 185]
REG_DIM = N_HUE + N_ACH
DESC_DIM = 2 * REG_DIM
REGIONS = (("torso", 0.18, 0.48), ("legs", 0.50, 0.70))
FG_THRESH = 28                # max |frame - background| over BGR channels for a foreground pixel
BG_FRAMES = 31


def background(ctx: Ctx) -> np.ndarray:
    """Per-pixel median of BG_FRAMES frames spread over the match (cached), rows crop_y0..H."""
    path = ctx.dir / "background.png"
    W, H = ctx.size
    y0 = ctx.crop_y0
    if path.exists():
        bg = cv2.imread(str(path))
        if bg.shape[:2] == (H - y0, W):
            return bg
    stack = []
    for t in np.linspace(30, ctx.duration - 30, BG_FRAMES):
        out = media.grab_frame_raw(ctx.video, t, log_flag="-v", ss_fmt=".2f", vf=f"crop={W}:{H - y0}:0:{y0}")
        stack.append(np.frombuffer(out, np.uint8).reshape(H - y0, W, 3))
    bg = np.median(np.array(stack), axis=0).astype(np.uint8)
    cv2.imwrite(str(path), bg)
    return bg


def colour_descriptor(img: np.ndarray, bg: np.ndarray, box) -> tuple[np.ndarray, np.ndarray, float]:
    """img, bg: BGR arrays in the same pixel frame as box (x0, y0, x1, y1).
    Returns descriptor (DESC_DIM), mean Lab per region (6, NaN if empty), foreground fraction."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    desc = np.zeros(DESC_DIM, np.float32)
    lab = np.full(6, np.nan, np.float32)
    fg_n = tot = 0
    for r, (_, f0, f1) in enumerate(REGIONS):
        ya, yb = max(int(y0 + f0 * h), 0), min(int(y0 + f1 * h), img.shape[0])
        xa, xb = max(int(x0 + 0.2 * w), 0), min(int(x1 - 0.2 * w), img.shape[1])
        if yb - ya < 2 or xb - xa < 2:
            continue
        patch = img[ya:yb, xa:xb]
        fg = np.abs(patch.astype(np.int16) - bg[ya:yb, xa:xb]).max(2) > FG_THRESH
        tot += fg.size
        fg_n += fg.sum()
        if fg.sum() < 4:
            continue
        px = patch[fg][None]
        hsv = cv2.cvtColor(px, cv2.COLOR_BGR2HSV)[0].astype(np.int32)
        hh, vv = hsv[:, 0], hsv[:, 2]
        c = px[0].max(1).astype(np.int32) - px[0].min(1)
        chroma = c >= CHROMA_MIN
        hb = np.bincount(hh[chroma] * N_HUE // 180, minlength=N_HUE)[:N_HUE]
        vb = np.bincount(np.digitize(vv[~chroma], V_EDGES), minlength=N_ACH)[:N_ACH]
        hist = np.r_[hb, vb].astype(np.float32)
        desc[r * REG_DIM:(r + 1) * REG_DIM] = hist / hist.sum()
        lab[r * 3:(r + 1) * 3] = cv2.cvtColor(px, cv2.COLOR_BGR2LAB)[0].mean(0)
    return desc, lab, fg_n / max(tot, 1)


def appearance_chunk(match: str, det_file: str, out: str) -> dict:
    ctx = Ctx(match)
    bg = background(ctx)
    z = np.load(det_file)
    det = z["det"]
    start, dur = float(z["start"]), float(z["dur"])
    desc = np.zeros((len(det), DESC_DIM), np.float32)
    lab = np.full((len(det), 6), np.nan, np.float32)
    fgf = np.zeros(len(det), np.float32)
    k_det = np.round(det[:, 0] * RATE).astype(int)
    t0 = time.time()
    y0 = ctx.crop_y0
    for t, fr in frames(ctx.video, start, dur, ctx.size, y0):
        for i in np.flatnonzero(k_det == int(round(t * RATE))):
            desc[i], lab[i], fgf[i] = colour_descriptor(fr, bg, det[i, 1:5] - [0, y0, 0, y0])
    np.savez_compressed(out + ".tmp.npz", desc=desc, lab=lab, fg=fgf)
    os.replace(out + ".tmp.npz", out)
    return {"start": start, "dets": len(det), "sec": time.time() - t0}


def stage_appearance(ctx: Ctx, workers: int, force=False):
    background(ctx)
    jobs = [(str(f), str(ctx.app_dir / f.name)) for f in det_chunks(ctx)
            if force or not fresh(ctx.app_dir / f.name, [f])]
    if not jobs:
        print("appearance: all chunks cached")
        return
    print(f"appearance: {len(jobs)} chunks, {workers} workers")
    t_start = time.time()
    with ProcessPoolExecutor(workers) as ex:
        futs = [ex.submit(appearance_chunk, ctx.match, a, o) for a, o in jobs]
        for n, f in enumerate(as_completed(futs), 1):
            r = f.result()
            el = time.time() - t_start
            print(f"  appearance {r['start']:7.1f}: {r['dets']} dets {r['sec']:.0f}s | {n}/{len(jobs)} "
                  f"eta {el / n * (len(jobs) - n) / 60:.1f} min", flush=True)


def hellinger(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Sum over the two regions of the Hellinger distance (0..2). a: (..., D), b: (..., D)."""
    n = REG_DIM
    out = 0
    for r in range(2):
        pa, pb = a[..., r * n:(r + 1) * n], b[..., r * n:(r + 1) * n]
        bc = np.sum(np.sqrt(np.clip(pa, 0, None) * np.clip(pb, 0, None)), axis=-1)
        out = out + np.sqrt(np.clip(1 - bc, 0, None))
    return out
