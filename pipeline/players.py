#!/usr/bin/env python3
"""Player tracking for a fixed-camera padel video: 4 identities over the full match.

Stages (cached in work/<match>/players/; `all` skips a stage whose output is newer than its input):

  detect      ffmpeg pipe (fps=5) -> two-tile YOLO person detection (OpenVINO) -> foot point ->
              court metres. One det/*.npz per 60 s chunk (resumable). pipeline/ball.py also reads
              these files: key "det", columns t, x0, y0, x1, y1, conf, court x, court y, truncated.
  appearance  background-subtracted colour descriptor per detection -> app/*.npz (same rows)
  tracklets   court-space tracker -> short, conservative tracklets (break rather than guess)
  identify    end periods -> seeds -> 4 identities (colour per half + per-period team layout +
              occupancy + motion), line-ups, changeovers -> identities.json
  export      dense 5 Hz series per player (+ interpolation of gaps <= 1 s) -> ../players.json
  check       check images (boxes, ids, court positions, minimap)

Usage
  .venv/bin/python pipeline/players.py all            [--match court7_2026-12-16] [--workers 2]
  .venv/bin/python pipeline/players.py identify       # naming a stage always reruns it
  .venv/bin/python pipeline/players.py detect --start 600 --dur 60      # benchmark slice
  .venv/bin/python pipeline/players.py check --times 1500,3000

See docs/PLAYERS.md for the method, parameters and failure modes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import model as M  # noqa: E402  canonical projection API
import config as C  # noqa: E402  per-match config (data/<m>/match_config.json)

RATE = 5.0                    # samples per second (schema: players at 5 Hz)
DT = 1.0 / RATE
CHUNK_S = 60.0                # detection checkpoint granularity
MODEL = ROOT / "work/models/yolo11n.pt"
# OpenVINO export of MODEL: same weights and outputs, ~10x faster than torch on this CPU
MODEL_OV = ROOT / "work/models/yolo11n_openvino_model"

# Two detection tiles in source pixels: (name, x0, y0, x1, y1, scale, imgsz), and the first decoded
# row (crop_y0). Derived from the calibration (derive_tiles) unless match_config.json `detect` pins
# them (it does when detections were cached with other values: a change needs a re-detection).
#  far : the far half at native resolution (players there are 50-90 px tall)
#  near: the near half at NEAR_SCALE (players 100-500 px tall at 1x; 0.33x found the same near-half
#        players on a 20 s test, 0.4x keeps a margin for players right at the net)
NEAR_SCALE = 0.4
PLAYER_TOP = 2.3              # metres: head + raised racket, for the tile extents
DET_CONF = 0.20               # YOLO confidence floor (low; the court mask removes most junk)
COURT_MARGIN = 0.6            # metres outside the court lines still counted as "on court"
PLAYER_HEIGHT = 1.75          # metres; used to place feet of boxes truncated by the frame bottom

# ---------------------------------------------------------------------------
# Paths / config
# ---------------------------------------------------------------------------


class Ctx:
    def __init__(self, match: str):
        self.match = match
        self.work = ROOT / "work" / match
        self.dir = self.work / "players"
        self.det_dir = self.dir / "det"
        self.app_dir = self.dir / "app"
        self.check_dir = self.dir / "check"
        for d in (self.dir, self.det_dir, self.app_dir, self.check_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.cal_path = ROOT / "data" / match / "calibration.json"
        self.cal = json.loads(self.cal_path.read_text())
        self.video = C.video(match) or ROOT / self.cal["ext"]["provenance"]["video"]
        self.size = tuple(self.cal["image_size"])
        self.duration = video_duration(self.video)
        self.out = self.work / "players.json"
        det_cfg = C.load(match).get("detect") or {}
        derived = derive_tiles(self.cal)
        self.tiles = [tuple(t) for t in det_cfg["tiles"]] if det_cfg.get("tiles") else derived["tiles"]
        self.crop_y0 = int(det_cfg.get("crop_y0", derived["crop_y0"]))
        self.tiles_derived = derived


def video_duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                          "default=nw=1:nk=1", str(path)], capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


# ---------------------------------------------------------------------------
# Geometry (lens-aware, via the calibrated 3D camera)
# ---------------------------------------------------------------------------


class Geometry:
    """Raw px <-> court metres through the canonical lens-aware API in pipeline/model.py.
    Feet: ground projection of the box bottom-centre. Boxes cut by the frame bottom: the viewing ray
    through the box top meets z = PLAYER_HEIGHT (approximate: assumes an upright player)."""

    def __init__(self, cal: dict):
        self.cal = cal
        self.h = cal["image_size"][1]
        cam = cal["camera"]   # the 3D camera is required (court_from_px_at_height needs it too)
        R, t = np.array(M.rodrigues(cam["rvec"])), np.array(cam["tvec"])
        self.camera_y = float((-R.T @ t)[1])   # court y of the camera centre

    def ground(self, px) -> np.ndarray:
        """Raw px (N,2) -> court (N,2) on the ground plane (vectorised: model.py works on arrays)."""
        px = np.asarray(px, float).reshape(-1, 2)
        x, y = M.court_from_px(self.cal, (px[:, 0], px[:, 1]))
        return np.c_[x, y]

    def plane(self, px, z: float) -> np.ndarray:
        """Raw px (N,2) -> court (N,2) where the viewing ray meets the plane at height z."""
        out = [M.court_from_px_at_height(self.cal, p, z) for p in np.asarray(px, float).reshape(-1, 2)]
        return np.array([o if o is not None else (np.nan, np.nan) for o in out], float).reshape(-1, 2)

    def project(self, xyz) -> np.ndarray:
        out = [M.px_from_court3d(self.cal, p) for p in np.asarray(xyz, float).reshape(-1, 3)]
        return np.array([o if o is not None else (np.nan, np.nan) for o in out], float).reshape(-1, 2)

    def feet(self, boxes: np.ndarray):
        """boxes (N,4) x0,y0,x1,y1 raw px -> court (N,2), truncated flag (N,)."""
        if len(boxes) == 0:
            return np.zeros((0, 2)), np.zeros(0, bool)
        cx = (boxes[:, 0] + boxes[:, 2]) / 2
        xy = self.ground(np.c_[cx, boxes[:, 3]])
        trunc = boxes[:, 3] >= self.h - 4
        if trunc.any():
            xy[trunc] = self.plane(np.c_[cx[trunc], boxes[trunc, 1]], PLAYER_HEIGHT)
        return xy, trunc


def _round32(v: float) -> int:
    return int(math.ceil(v / 32.0) * 32)


def derive_tiles(cal: dict, pad: int = 16) -> dict:
    """Detection tiles from the calibrated camera: the far tile is the image box of the far half
    (court + COURT_MARGIN, ground to PLAYER_TOP) at full resolution; the near tile spans the frame
    width from the top of a player standing at the net down to the frame bottom, at NEAR_SCALE.
    crop_y0 is the first row either tile needs."""
    W, H = cal["image_size"]
    hw, hl = 5 + COURT_MARGIN, 10 + COURT_MARGIN

    def box(ys):
        pts = [(x, y, z) for x in (-hw, 0, hw) for y in ys for z in (0.0, PLAYER_TOP)]
        uv = np.array([p for p in (M.px_from_court3d(cal, q) for q in pts) if p is not None], float)
        return uv.min(0), uv.max(0)
    (fu0, fv0), (fu1, fv1) = box(np.linspace(0, hl, 6))
    fx0, fy0 = max(0, int(fu0) - pad), max(0, int(fv0) - pad)
    fx1, fy1 = min(W, int(fu1) + pad), min(H, int(fv1) + pad)
    (_, nv0), _ = box(np.linspace(-1.0, 0.5, 4))      # heads of players at the net
    ny0 = max(0, min(int(nv0) - pad, fy1 - 2 * pad))   # overlaps the far tile (cut boxes are dropped)
    tiles = [("far", fx0, fy0, fx1, fy1, 1.0, _round32(max(fx1 - fx0, fy1 - fy0))),
             ("near", 0, ny0, W, H, NEAR_SCALE, _round32(max(W, H - ny0) * NEAR_SCALE))]
    return {"tiles": tiles, "crop_y0": min(fy0, ny0)}


def on_court(xy: np.ndarray, margin: float = COURT_MARGIN) -> np.ndarray:
    return (np.abs(xy[:, 0]) <= 5 + margin) & (np.abs(xy[:, 1]) <= 10 + margin)


# ---------------------------------------------------------------------------
# Stage 1: detection
# ---------------------------------------------------------------------------


def _load_model(threads: int):
    """YOLO person detector. Prefers the OpenVINO export (created on first use)."""
    import torch
    torch.set_num_threads(threads)
    from ultralytics import YOLO
    try:
        import openvino  # noqa: F401
    except ImportError:
        return YOLO(str(MODEL))
    if not MODEL_OV.exists():
        YOLO(str(MODEL)).export(format="openvino", dynamic=True, half=False)
    return YOLO(str(MODEL_OV), task="detect")


def detect_frame(models, frame: np.ndarray, tile_spec: list, crop_y0: int):
    """frame: rows crop_y0..H of the source frame (BGR). models: one YOLO per tile (an ultralytics
    predictor keeps the image size of its first call, so tiles of different sizes need their own).
    Returns boxes (N,4 raw px), conf (N,)."""
    boxes, confs, tiles = [], [], []
    for ti, (name, x0, y0, x1, y1, scale, imgsz) in enumerate(tile_spec):
        tile = frame[y0 - crop_y0:y1 - crop_y0, x0:x1]
        if scale != 1.0:
            tile = cv2.resize(tile, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        res = models[ti].predict(tile, imgsz=imgsz, conf=DET_CONF, classes=[0], verbose=False)[0]
        b = res.boxes.xyxy.cpu().numpy() / scale + [x0, y0, x0, y0]
        c = res.boxes.conf.cpu().numpy()
        # Drop boxes cut by an internal tile edge (the other tile sees the whole person).
        keep = np.ones(len(b), bool)
        if name == "far":
            keep &= (b[:, 3] < y1 - 3) & (b[:, 0] > x0 + 3) & (b[:, 2] < x1 - 3)
        else:
            keep &= b[:, 1] > y0 + 3
        boxes.append(b[keep]); confs.append(c[keep]); tiles.append(np.full(keep.sum(), ti))
    b = np.concatenate(boxes) if boxes else np.zeros((0, 4))
    c = np.concatenate(confs) if confs else np.zeros(0)
    t = np.concatenate(tiles) if tiles else np.zeros(0, int)
    # Cross-tile duplicates: greedy NMS preferring the far tile (sharper) then confidence.
    order = np.lexsort((-c, t))
    kept = []
    for i in order:
        if all(_iou(b[i], b[j]) < 0.5 and _contain(b[i], b[j]) < 0.8 for j in kept):
            kept.append(i)
    kept = np.array(kept, int)
    return b[kept], c[kept]


def _iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter + 1e-9)


def _contain(a, b):
    """Fraction of the smaller box inside the other."""
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return ix * iy / (small + 1e-9)


def frames(video: Path, start: float, dur: float, size, crop_y0: int):
    """Yield (t, frame) at RATE Hz for [start, start+dur): rows crop_y0..H, BGR, source resolution."""
    W, H = size
    h = H - crop_y0
    cmd = ["ffmpeg", "-v", "error", "-threads", "2", "-ss", f"{start:.3f}", "-i", str(video),
           "-t", f"{dur:.3f}", "-an", "-vf", f"fps={RATE:g},crop={W}:{h}:0:{crop_y0}",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=W * h * 3 * 2)
    n = W * h * 3
    k = 0
    try:
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            yield round(start + k * DT, 3), np.frombuffer(buf, np.uint8).reshape(h, W, 3)
            k += 1
    finally:
        p.stdout.close()
        p.wait()




def _init_worker(counter, workers: int):
    """Pin each pool worker to its own slice of the logical CPUs (OpenVINO sizes its thread pool to
    the affinity mask, so unpinned workers oversubscribe the machine)."""
    with counter.get_lock():
        idx = counter.value
        counter.value += 1
    cpus = sorted(os.sched_getaffinity(0))
    per = max(1, len(cpus) // workers)
    mine = cpus[(idx % workers) * per:(idx % workers + 1) * per]
    if mine:
        os.sched_setaffinity(0, mine)


def detect_chunk(match: str, start: float, dur: float, threads: int, out: str) -> dict:
    """Worker: detect every frame of one chunk and write an .npz of boxes (DET_COLS)."""
    ctx = Ctx(match)
    geo = Geometry(ctx.cal)
    models = [_load_model(threads) for _ in ctx.tiles]
    rows = []
    t0 = time.time()
    nf = 0
    for t, fr in frames(ctx.video, start, dur, ctx.size, ctx.crop_y0):
        nf += 1
        b, c = detect_frame(models, fr, ctx.tiles, ctx.crop_y0)
        if len(b) == 0:
            continue
        xy, trunc = geo.feet(b)
        keep = on_court(xy, COURT_MARGIN + 1.0)   # keep a wider band; the tracker applies the margin
        for i in np.where(keep)[0]:
            rows.append([t, *b[i], c[i], *xy[i], trunc[i]])
    arr = np.array(rows, np.float64).reshape(-1, 9)
    np.savez_compressed(out + ".tmp.npz", det=arr, start=start, dur=dur, frames=nf,
                        tiles=json.dumps(ctx.tiles), crop_y0=ctx.crop_y0)
    os.replace(out + ".tmp.npz", out)
    return {"start": start, "frames": nf, "dets": len(arr), "sec": time.time() - t0}


DET_COLS = ["t", "x0", "y0", "x1", "y1", "conf", "cx", "cy", "trunc"]


def stage_detect(ctx: Ctx, workers: int, threads: int, start=None, dur=None, force=False):
    s0 = 0.0 if start is None else start
    s1 = ctx.duration if dur is None else min(ctx.duration, s0 + dur)
    jobs = []
    t = s0
    while t < s1 - 1e-6:
        d = min(CHUNK_S, s1 - t)
        out = ctx.det_dir / f"c{t:07.1f}_{d:04.1f}.npz"
        if force or not out.exists():
            jobs.append((t, d, str(out)))
        t += d
    prog = ctx.dir / "detect_progress.json"
    if not jobs:
        print("detect: all chunks cached")
        return
    print(f"detect: {len(jobs)} chunks to do, {workers} workers x {threads} threads")
    t_start = time.time()
    done = 0
    frames_done = 0
    import multiprocessing as mp
    counter = mp.Value("i", 0)
    with ProcessPoolExecutor(workers, initializer=_init_worker, initargs=(counter, workers)) as ex:
        futs = [ex.submit(detect_chunk, ctx.match, a, d, threads, o) for a, d, o in jobs]
        for f in as_completed(futs):
            r = f.result()
            done += 1
            frames_done += r["frames"]
            el = time.time() - t_start
            eta = el / done * (len(jobs) - done)
            msg = {"done": done, "total": len(jobs), "elapsed_s": round(el), "eta_s": round(eta),
                   "fps": round(frames_done / el, 2), "last": r}
            prog.write_text(json.dumps(msg))
            print(f"  chunk {r['start']:7.1f}: {r['frames']} fr {r['dets']} dets {r['sec']:.0f}s | "
                  f"{done}/{len(jobs)} {frames_done / el:.2f} fr/s eta {eta / 60:.1f} min", flush=True)


def det_chunks(ctx: Ctx) -> list:
    return sorted(f for f in ctx.det_dir.glob("c*.npz") if not f.name.endswith(".tmp.npz"))


def load_detections(ctx: Ctx, partial: bool = False):
    """All detections sorted by time, with their appearance rows (stage 'appearance').
    partial: skip chunks without appearance (to try later stages while detection still runs)."""
    det, desc, lab = [], [], []
    for f in det_chunks(ctx):
        zd = np.load(f)
        d = zd["det"]
        if "tiles" in zd.files and json.loads(str(zd["tiles"])) != [list(t) for t in ctx.tiles]:
            raise SystemExit(f"{f.name} was detected with other tiles: re-detect, or pin them in "
                             f"match_config.json `detect`")
        a = ctx.app_dir / f.name
        if not a.exists():
            if partial:
                continue
            raise SystemExit(f"appearance missing for {f.name}: run the 'appearance' stage")
        z = np.load(a)
        assert len(z["desc"]) == len(d), f.name
        det.append(d); desc.append(z["desc"]); lab.append(z["lab"])
    det = np.concatenate(det)
    o = np.argsort(det[:, 0], kind="stable")
    return det[o], np.concatenate(desc)[o], np.concatenate(lab)[o]


# ---------------------------------------------------------------------------
# Stage 1b: appearance (colour descriptor per detection, background-subtracted)
# ---------------------------------------------------------------------------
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
        out = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(ctx.video), "-frames:v", "1",
                              "-vf", f"crop={W}:{H - y0}:0:{y0}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                             capture_output=True, check=True).stdout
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


def fresh(out: Path, inputs: list) -> bool:
    """True when out exists and is newer than every input (PLAN principle 1: cached stages)."""
    if not out.exists():
        return False
    newest = max((p.stat().st_mtime for p in inputs if p.exists()), default=0)
    return out.stat().st_mtime >= newest


# ---------------------------------------------------------------------------
# Stage 2: tracklets (court-space tracker, conservative)
# ---------------------------------------------------------------------------
# Why not ByteTrack in pixel space: there are never more than ~4-6 people on court, the camera is
# fixed and calibrated, so association in court metres with a speed gate is simpler and stronger
# (a far player moving 1 m is ~10 px, a near player ~60 px: one gate in metres fits both). The tracker
# is deliberately conservative: whenever two people are close in the image or on court, the
# tracklets involved end, and the identity stage relinks them by appearance. A short tracklet is
# cheap; a tracklet that silently swaps identity is not.

GATE_M = 0.8                  # gate for a 1-frame step (m); grows by GATE_GROW per missing frame
GATE_GROW = 1.0
GATE_MAX = 3.5
MAX_MISS = 5                  # frames (1 s) a track may go unseen before its tracklet ends
CLOSE_M = 0.8                 # two people closer than this on court -> descriptors not "clean"
SWAP_MARGIN = 0.5             # m; an alternative association within this extra cost -> ambiguous
SPLIT_WIN = 8                 # clean detections on each side of a candidate colour-change split
SPLIT_D = 0.6                 # colour distance that splits a tracklet
DUP_M = 0.35                  # two detections closer than this on court -> same person
HEIGHT_RATIO = (0.45, 2.5)    # observed / expected box height (expected from the 3D camera). The upper
                              # bound is loose: right below the camera the silhouette seen from above
                              # is up to ~1.7x the vertical extent of a 1.75 m pole at the feet


def expected_height_px(geo: Geometry, xy: np.ndarray) -> np.ndarray:
    """Pixel height of a PLAYER_HEIGHT-tall person standing at court xy."""
    n = len(xy)
    if n == 0:
        return np.zeros(0)
    feet = geo.project(np.c_[xy, np.zeros(n)])
    head = geo.project(np.c_[xy, np.full(n, PLAYER_HEIGHT)])
    return np.abs(feet[:, 1] - head[:, 1])


def filter_detections(det: np.ndarray, geo: Geometry) -> np.ndarray:
    """Boolean mask of detections that can be a player on this court."""
    xy = det[:, 6:8]
    ok = on_court(xy)
    h = det[:, 4] - det[:, 2]
    ratio = h / np.maximum(expected_height_px(geo, xy), 1)
    trunc = det[:, 8] > 0
    ok &= trunc | ((ratio >= HEIGHT_RATIO[0]) & (ratio <= HEIGHT_RATIO[1]))
    return ok


def _ambiguous_tracks(pairs, D, gate) -> set:
    """Tracks (rows of D) whose match is not clearly better than an alternative: swapping detections
    with another matched track, or taking a free detection / being taken by a free track, costs less
    than SWAP_MARGIN more. Those tracklets end (a swap may be hiding there)."""
    amb = set()
    rows = {a for a, _ in pairs}
    cols = {b for _, b in pairs}
    for i, (a, b) in enumerate(pairs):
        for a2, b2 in pairs[i + 1:]:
            if D[a, b2] <= gate[a] and D[a2, b] <= gate[a2] and \
                    D[a, b2] + D[a2, b] - (D[a, b] + D[a2, b2]) < SWAP_MARGIN:
                amb |= {a, a2}
        free_d = [j for j in range(D.shape[1]) if j not in cols and D[a, j] <= gate[a]]
        if any(D[a, j] - D[a, b] < SWAP_MARGIN for j in free_d):
            amb.add(a)
        free_t = [r for r in range(D.shape[0]) if r not in rows and D[r, b] <= gate[r]]
        if any(D[r, b] - D[a, b] < SWAP_MARGIN for r in free_t):
            amb.add(a)
    return amb


def build_tracklets(det: np.ndarray, keep: np.ndarray):
    """Returns (track_id per detection, -1 if unused; 'clean' flag per detection = not overlapping
    another person, so usable for appearance)."""
    from scipy.optimize import linear_sum_assignment
    n = len(det)
    tid = np.full(n, -1, int)
    clean = np.zeros(n, bool)
    fidx = np.round(det[:, 0] * RATE).astype(int)
    idx_keep = np.where(keep)[0]
    # frame -> detection indices (kept only)
    order = idx_keep[np.argsort(fidx[idx_keep], kind="stable")]
    bounds = np.flatnonzero(np.diff(fidx[order])) + 1
    groups = np.split(order, bounds) if len(order) else []
    tracks = {}   # id -> dict(p, v, k)
    next_id = 0
    for g in groups:
        k = fidx[g[0]]
        # 1. drop duplicates within the frame (same person seen twice)
        g = g[np.argsort(-det[g, 5])]
        sel = []
        for i in g:
            if all(np.hypot(*(det[i, 6:8] - det[j, 6:8])) > DUP_M for j in sel):
                sel.append(i)
        g = np.array(sel, int)
        xy = det[g, 6:8]
        boxes = det[g, 1:5]
        # 2. detections close on court or overlapping in the image: their colours mix, so they are
        #    not used for appearance ("clean" = False)
        amb = np.zeros(len(g), bool)
        for a in range(len(g)):
            for b in range(a + 1, len(g)):
                if np.hypot(*(xy[a] - xy[b])) < CLOSE_M or _iou(boxes[a], boxes[b]) > 0.0:
                    amb[a] = amb[b] = True
        clean[g] = ~amb
        # 3. close stale tracks, predict live ones
        for t_id in [t for t, s in tracks.items() if k - s["k"] > MAX_MISS]:
            del tracks[t_id]
        ids = list(tracks)
        if ids and len(g):
            pred = np.array([tracks[t]["p"] + tracks[t]["v"] * (k - tracks[t]["k"]) for t in ids])
            gate = np.array([min(GATE_M + GATE_GROW * (k - tracks[t]["k"] - 1), GATE_MAX) for t in ids])
            D = np.hypot(pred[:, None, 0] - xy[None, :, 0], pred[:, None, 1] - xy[None, :, 1])
            C = np.where(D <= gate[:, None], D, 1e6)
            r, c = linear_sum_assignment(C)
            pairs = [(a, b) for a, b in zip(r, c) if C[a, b] < 1e6]
        else:
            pairs, D, gate = [], None, None
        matched_det = set()
        amb_trk = _ambiguous_tracks(pairs, D, gate) if pairs else set()
        for a, b in pairs:
            t_id = ids[a]
            if a in amb_trk:
                del tracks[t_id]                   # end the tracklet; the detection starts a new one
                continue
            s = tracks[t_id]
            step = k - s["k"]
            v_new = (xy[b] - s["p"]) / step
            s["v"] = 0.5 * s["v"] + 0.5 * v_new
            s["p"], s["k"], s["box"] = xy[b].copy(), k, boxes[b]
            tid[g[b]] = t_id
            matched_det.add(b)
        # 4. a track that lost its detection while its box overlapped someone else's is probably
        #    hidden behind that person: end it rather than let it coast and pick up the wrong one
        if len(g):
            for t_id in [t for t, s_ in tracks.items() if s_["k"] < k]:
                if any(_iou(tracks[t_id]["box"], boxes[b]) > 0 for b in matched_det):
                    del tracks[t_id]
        # 5. unmatched detections start new tracklets
        for b in range(len(g)):
            if b in matched_det:
                continue
            tracks[next_id] = {"p": xy[b].copy(), "v": np.zeros(2), "k": k, "box": boxes[b]}
            tid[g[b]] = next_id
            next_id += 1
    return tid, clean


def split_on_appearance(tid: np.ndarray, clean: np.ndarray, desc: np.ndarray, det: np.ndarray) -> np.ndarray:
    """Split tracklets where the colours change: the mean descriptor of the SPLIT_WIN clean
    detections before a point and after it differ by more than SPLIT_D (a swap the tracker missed,
    e.g. through a full occlusion). Returns new track ids."""
    out = tid.copy()
    next_id = tid.max() + 1
    order = np.argsort(tid, kind="stable")
    for g in np.split(order, np.flatnonzero(np.diff(tid[order])) + 1):
        if len(g) == 0 or tid[g[0]] < 0 or len(g) < 2 * SPLIT_WIN:
            continue
        g = g[np.argsort(det[g, 0], kind="stable")]
        cl = clean[g] & (desc[g].sum(1) > 0)
        if cl.sum() < 2 * SPLIT_WIN:
            continue
        gi = np.flatnonzero(cl)
        X = desc[g[gi]]
        cs = np.vstack([np.zeros(X.shape[1]), np.cumsum(X, 0)])
        best = []
        for j in range(SPLIT_WIN, len(gi) - SPLIT_WIN + 1):
            before = (cs[j] - cs[j - SPLIT_WIN]) / SPLIT_WIN
            after = (cs[j + SPLIT_WIN] - cs[j]) / SPLIT_WIN
            best.append(float(hellinger(before, after)))
        best = np.array(best)
        cuts = []
        for j in np.argsort(-best):
            if best[j] < SPLIT_D:
                break
            if all(abs(j - c) >= SPLIT_WIN for c in cuts):
                cuts.append(j)
        for c in sorted(cuts):
            pos = gi[c + SPLIT_WIN]                    # first clean sample after the cut
            out[g[pos:]] = next_id
            next_id += 1
    return out


def stage_tracklets(ctx: Ctx, force=False, partial=False):
    out = ctx.dir / "tracklets.npz"
    if not force and fresh(out, det_chunks(ctx) + list(ctx.app_dir.glob("c*.npz")) + [ctx.cal_path]):
        print("tracklets: cached")
        return
    det, desc, lab = load_detections(ctx, partial)
    geo = Geometry(ctx.cal)
    # Court positions are recomputed from the boxes, so a calibration change needs no re-detection.
    det[:, 6:8], trunc = geo.feet(det[:, 1:5])
    det[:, 8] = trunc
    keep = filter_detections(det, geo)
    tid, clean = build_tracklets(det, keep)
    tid = split_on_appearance(tid, clean, desc, det)
    np.savez_compressed(out, det=det, desc=desc, lab=lab, keep=keep, tid=tid, clean=clean)
    n_tr = len(np.unique(tid[tid >= 0]))
    lens = np.bincount(tid[tid >= 0])
    print(f"tracklets: {len(det)} detections, {keep.sum()} kept, {n_tr} tracklets, "
          f"median length {np.median(lens[lens > 0]) / RATE:.1f} s, "
          f"{(lens >= 5 * RATE).sum()} >= 5 s covering {lens[lens >= 5 * RATE].sum() / max(1, (tid >= 0).sum()):.0%}")


# ---------------------------------------------------------------------------
# Stage 3: identities (tracklets -> exactly 4 players), teams, changeovers
# ---------------------------------------------------------------------------
# 1. Each tracklet gets a colour descriptor: the weighted mean over its clean detections.
# 2. End periods: stretches between changeovers, found where the colours of BOTH halves change
#    (segment_periods). No identities needed, and the halves are compared only with themselves.
# 3. Seeds: within a period each half holds 2 players: constrained agglomerative clustering of that
#    half's tracklets (average linkage, Hellinger distance; tracklets that coexist cannot merge;
#    consecutive tracklets must be reachable at running speed), 2 biggest clusters. The periods'
#    clusters are linked to 4 identities by appearance only (Hungarian, same-half prototypes where
#    possible). Partnerships are NOT assumed constant: they rotate between sets in this match.
# 4. Refinement rounds: every tracklet, longest first, goes to the player with the lowest cost among
#    those free for its span and reachable from that player's neighbouring tracklets:
#      cost = appearance distance to the player's local prototype FOR THAT HALF of the court (far
#             players are smaller, blurrier and lit differently) + TEAM_W x team inconsistency
#             (fraction of the tracklet's samples where the candidate's partner in that period, from
#             the previous round, is on the other half, or an opponent on the same half).
#    The team term is what separates two similarly dressed opponents (here: black and dark olive
#    tops look alike at the far end). Prototypes and per-period partners are re-estimated each
#    round. Elimination and motion continuity place what colour alone cannot. Tracklets that match
#    no player (spectators, coaches, junk) stay unassigned.

SEED_S = 3.0                  # tracklets at least this long seed the clustering
MERGE_MAX = 0.55              # stop merging clusters above this appearance distance
ASSIGN_MAX = 0.95             # appearance distance above which a tracklet is never assigned
ASSIGN_SURE = 0.6             # below this cost a match needs no margin over the other players
ASSIGN_RATIO = 0.85           # otherwise its cost must be this much lower than any other player's
COST_MAX = 1.05               # total cost above which a tracklet stays unassigned
TEAM_W = 0.5                  # weight of the team-consistency term
ROUNDS = 5                    # refinement rounds
PROTO_WIN_S = 480.0           # local colour prototypes: tracklets within +- this many seconds
PROTO_BIN_S = 60.0
PROTO_MIN_W = 20.0            # minimum evidence (sum of detection weights) for a local prototype
ELIM_MIN_S = 2.0              # elimination applies to rejected tracklets at least this long
MOTION_GAP_S = 2.0            # motion continuity: max gap to the neighbouring tracklet
MOTION_JUMP_M = 0.7           # ... and max distance: this + MOTION_SPEED x gap
MOTION_SPEED = 4.0
TRIM_MAX = int(3 * RATE)      # a tracklet may overlap a player's other tracklets this much at its ends
RUN_SPEED = 7.0               # m/s; max plausible speed between tracklets of one player
JUMP_M = 1.5                  # plus this slack (m) for foot-point noise
# End periods. Nothing assumes how often ends change: the standard rule (after every odd game) gives
# periods of 1-2 games (~2-8 min), this match changed only at set breaks (35 and 30 min).
MIN_END_S = 90.0              # min length of an end period (period boundaries at least this far apart)
LAYOUT_BIN_S = 10.0           # time bins for the end-period segmentation
LAYOUT_MIN_W = 5.0            # min summed confidence per half for a bin to be used
PERIOD_WIN_S = 90.0           # seconds compared on each side of a candidate boundary (clipped at the
                              # boundaries already found, so short periods are not diluted)
PERIOD_GUARD_S = 20.0         # seconds skipped on each side of it (the changeover walk itself)
PERIOD_MIN_WIN_S = 30.0       # min usable seconds on each side
PERIOD_SPLIT = 0.55           # min same-half colour change on BOTH halves for a period boundary (changeovers
                              # scored 0.78 and 0.69 here, a warm-up hoodie coming off 0.45)


def hellinger(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Sum over the two regions of the Hellinger distance (0..2). a: (..., D), b: (..., D)."""
    n = REG_DIM
    out = 0
    for r in range(2):
        pa, pb = a[..., r * n:(r + 1) * n], b[..., r * n:(r + 1) * n]
        bc = np.sum(np.sqrt(np.clip(pa, 0, None) * np.clip(pb, 0, None)), axis=-1)
        out = out + np.sqrt(np.clip(1 - bc, 0, None))
    return out


class Tracklet:
    __slots__ = ("id", "idx", "k0", "k1", "p0", "p1", "desc", "w", "lab", "n", "ks", "sides", "half", "xy")

    def __init__(self, tid, idx, det, desc, lab, clean):
        self.id = tid
        self.idx = idx
        k = np.round(det[idx, 0] * RATE).astype(int)
        self.k0, self.k1, self.n = int(k[0]), int(k[-1]), len(idx)
        self.p0, self.p1 = det[idx[0], 6:8], det[idx[-1], 6:8]
        h = det[idx, 4] - det[idx, 2]
        w = det[idx, 5] * np.clip(h / 80, 0.3, 1.0) * np.where(clean[idx], 1.0, 0.05)
        w = w * (desc[idx].sum(1) > 0)
        self.w = float(w.sum())
        self.desc = (w[:, None] * desc[idx]).sum(0) / max(self.w, 1e-9)
        lw = w[:, None] * np.nan_to_num(lab[idx])
        self.lab = lw.sum(0) / max(self.w, 1e-9)
        self.ks = k
        self.xy = det[idx, 6:8]
        self.sides = np.sign(det[idx, 7]).astype(np.int8)       # +1 far half, -1 near half
        self.half = 1 if np.median(det[idx, 7]) > 0 else 0       # prototype index: 0 near, 1 far

    @property
    def dur(self):
        return (self.k1 - self.k0 + 1) / RATE

    def trimmed(self, lo: int, hi: int) -> "Tracklet | None":
        """Copy restricted to samples lo..hi (colour descriptor kept), or None if empty."""
        m = (self.ks >= lo) & (self.ks <= hi)
        if m.all():
            return self
        if not m.any():
            return None
        t = object.__new__(Tracklet)
        for f in self.__slots__:
            setattr(t, f, getattr(self, f))
        t.idx, t.ks, t.xy, t.sides = self.idx[m], self.ks[m], self.xy[m], self.sides[m]
        t.k0, t.k1, t.n = int(t.ks[0]), int(t.ks[-1]), int(m.sum())
        t.p0, t.p1 = t.xy[0], t.xy[-1]
        return t


def reachable(k_a, p_a, k_b, p_b) -> bool:
    gap = abs(k_b - k_a) / RATE
    return np.hypot(*(p_b - p_a)) <= JUMP_M + RUN_SPEED * gap


class Identity:
    """Occupancy of one player (sorted, non-overlapping tracklets) and colour prototypes per half."""

    def __init__(self, n: int):
        self.trs: list[Tracklet] = []
        self.dsum = np.zeros((2, DESC_DIM))
        self.wsum = np.zeros(2)
        self.side = np.zeros(n, np.int8)        # per sample: +1 far, -1 near, 0 not observed

    @property
    def desc(self):
        return self.dsum.sum(0) / max(self.wsum.sum(), 1e-9)

    def proto(self, half: int) -> np.ndarray:
        """Prototype for one half; falls back to the overall one when that half has little data."""
        if self.wsum[half] >= 20:
            return self.dsum[half] / self.wsum[half]
        return self.desc

    def _pos(self, tr):
        import bisect
        return bisect.bisect_left([t.k0 for t in self.trs], tr.k0)

    def place(self, tr: Tracklet) -> "Tracklet | None":
        """The tracklet as it can join this player, or None. Overlaps with the player's existing
        tracklets are allowed only at the ends (at most TRIM_MAX samples, less than half of it): the
        overlapping samples are trimmed (a person briefly seen twice, or a tracker hand-over). The
        result must be free and reachable from the neighbouring tracklets."""
        lo, hi = tr.k0, tr.k1
        for t in self.trs:
            if t.k1 < tr.k0 or t.k0 > tr.k1:
                continue
            if t.k0 <= tr.k0 and t.k1 - tr.k0 + 1 <= TRIM_MAX:
                lo = max(lo, t.k1 + 1)
            elif t.k1 >= tr.k1 and tr.k1 - t.k0 + 1 <= TRIM_MAX:
                hi = min(hi, t.k0 - 1)
            else:
                return None
        if hi - lo + 1 < max(1, (tr.k1 - tr.k0 + 1) / 2):
            return None
        tr = tr.trimmed(lo, hi)
        if tr is None:
            return None
        i = self._pos(tr)
        prev = self.trs[i - 1] if i > 0 else None
        nxt = self.trs[i] if i < len(self.trs) else None
        if prev is not None and (prev.k1 >= tr.k0 or not reachable(prev.k1, prev.p1, tr.k0, tr.p0)):
            return None
        if nxt is not None and (nxt.k0 <= tr.k1 or not reachable(tr.k1, tr.p1, nxt.k0, nxt.p0)):
            return None
        return tr

    def add(self, tr: Tracklet):
        self.trs.insert(self._pos(tr), tr)
        self.dsum[tr.half] += tr.w * tr.desc
        self.wsum[tr.half] += tr.w
        self.side[tr.ks] = tr.sides


class LocalPrototypes:
    """Colour prototype of each player per court half, from its tracklets within +-PROTO_WIN_S of a
    time (players change clothes: a hoodie comes off after the warm-up). Falls back to the
    whole-match prototype of that half, then to the overall one, when a window has little data."""

    def __init__(self, players: list, n: int):
        nb = int(math.ceil(n / RATE / PROTO_BIN_S)) + 1
        self.S = np.zeros((len(players), 2, nb + 1, DESC_DIM))
        self.W = np.zeros((len(players), 2, nb + 1))
        for i, p in enumerate(players):
            for t in p.trs:
                b = int((t.k0 + t.k1) / 2 / RATE // PROTO_BIN_S) + 1
                self.S[i, t.half, b] += t.w * t.desc
                self.W[i, t.half, b] += t.w
        self.S = np.cumsum(self.S, axis=2)
        self.W = np.cumsum(self.W, axis=2)
        self.players = players
        self.nb = nb
        self.r = int(round(PROTO_WIN_S / PROTO_BIN_S))

    def get(self, i: int, half: int, k: int) -> np.ndarray:
        b = int(k / RATE // PROTO_BIN_S) + 1
        lo, hi = max(b - self.r - 1, 0), min(b + self.r, self.nb)
        w = self.W[i, half, hi] - self.W[i, half, lo]
        if w >= PROTO_MIN_W:
            return (self.S[i, half, hi] - self.S[i, half, lo]) / w
        return self.players[i].proto(half)




def _junctions_ok(trs: list) -> bool:
    for a, b in zip(trs, trs[1:]):
        if not reachable(a.k1, a.p1, b.k0, b.p0):
            return False
    return True


def cluster_seeds(seeds: list) -> list:
    """Constrained agglomerative clustering. Returns list of clusters (lists of Tracklet)."""
    n = len(seeds)
    X = np.array([s.desc for s in seeds])
    W = np.array([s.w for s in seeds], float)
    D = hellinger(X[:, None, :], X[None, :, :]).astype(np.float64)
    k0 = np.array([s.k0 for s in seeds]); k1 = np.array([s.k1 for s in seeds])
    OV = (k0[:, None] <= k1[None, :]) & (k0[None, :] <= k1[:, None])
    np.fill_diagonal(D, np.inf)
    D[OV] = np.inf
    members = {i: [seeds[i]] for i in range(n)}
    alive = np.ones(n, bool)
    while True:
        flat = np.argmin(D)
        a, b = divmod(flat, n)
        if not np.isfinite(D[a, b]) or D[a, b] > MERGE_MAX:
            break
        merged = sorted(members[a] + members[b], key=lambda t: t.k0)
        if not _junctions_ok(merged):
            D[a, b] = D[b, a] = np.inf
            continue
        # merge b into a (Lance-Williams average linkage)
        wa, wb = W[a], W[b]
        D[a] = (wa * D[a] + wb * D[b]) / (wa + wb)
        D[:, a] = D[a]
        OV[a] |= OV[b]
        OV[:, a] = OV[a]
        D[a, OV[a]] = np.inf
        D[OV[a], a] = np.inf
        D[a, a] = np.inf
        D[b, :] = np.inf
        D[:, b] = np.inf
        W[a] = wa + wb
        members[a] = merged
        del members[b]
        alive[b] = False
    return list(members.values())


def segment_periods(det, desc, clean, tid, n: int):
    """Split the match into END PERIODS without identities: stretches in which every player stays on
    one half (between changeovers). Each LAYOUT_BIN_S bin gets the summed descriptor of its near-half
    and of its far-half detections. For a candidate boundary c, the PERIOD_WIN_S before and after it
    (minus a PERIOD_GUARD_S guard for the changeover walk) are compared:
      same  = min over halves of the colour change on that half (all four players move, or at
              least one per half when partners rotate). Same-half comparisons, so the lighting
              difference between the ends does not matter.
      swap  = mean over halves of (same-half change - change against the OTHER half after c). At a
              changeover the players who left a half reappear on the other one, so it is positive;
              a warm-up layer coming off, people leaving the court in a set break, or lighting drift
              change one or both halves without a swap (negative here: -0.05 to -0.3).
    Boundaries are taken greedily, strongest first, while same >= PERIOD_SPLIT and swap > 0; each
    accepted boundary clips the windows of its neighbours (short periods are compared only with
    themselves) and no two boundaries are closer than MIN_END_S. Returns [(k0, k1)] sample ranges
    and info."""
    nb = int(math.ceil(n / RATE / LAYOUT_BIN_S))
    S = np.zeros((nb, 2, DESC_DIM))
    Wt = np.zeros((nb, 2))
    m = clean & (desc.sum(1) > 0) & (tid >= 0)
    b = np.minimum((det[m, 0] / LAYOUT_BIN_S).astype(int), nb - 1)
    h = (det[m, 7] > 0).astype(int)
    np.add.at(S, (b, h), desc[m] * det[m, 5:6])
    np.add.at(Wt, (b, h), det[m, 5])
    valid = (Wt >= LAYOUT_MIN_W).all(1)
    win, guard = int(round(PERIOD_WIN_S / LAYOUT_BIN_S)), int(round(PERIOD_GUARD_S / LAYOUT_BIN_S))
    min_win = max(2, int(round(PERIOD_MIN_WIN_S / LAYOUT_BIN_S)))
    sep = int(math.ceil(MIN_END_S / LAYOUT_BIN_S))

    def mean(bins, hh):
        return S[bins, hh].sum(0) / max(Wt[bins, hh].sum(), 1e-9)

    def score(c, cuts):
        prev = max([x for x in cuts if x < c], default=0)
        nxt = min([x for x in cuts if x > c], default=nb)
        lo = [i for i in range(max(prev + (guard if prev else 0), c - guard - win), c - guard) if valid[i]]
        hi = [i for i in range(c + guard, min(nxt - (guard if nxt < nb else 0), c + guard + win)) if valid[i]]
        if len(lo) < min_win or len(hi) < min_win:
            return 0.0, 0.0
        same = [float(hellinger(mean(lo, hh), mean(hi, hh))) for hh in (0, 1)]
        cross = [float(hellinger(mean(lo, hh), mean(hi, 1 - hh))) for hh in (0, 1)]
        return min(same), float(np.mean(same) - np.mean(cross))

    cuts, scores = [], []
    while True:
        best = (0.0, 0.0, None)
        for c in range(1, nb):
            if any(abs(c - x) < sep for x in cuts):
                continue
            same, swap = score(c, cuts)
            if swap > 0 and same > best[0]:
                best = (same, swap, c)
        if best[2] is None or best[0] < PERIOD_SPLIT:
            break
        cuts.append(best[2])
        scores.append(best[:2])
    order = np.argsort(cuts)
    cuts = [cuts[i] for i in order]
    scores = [scores[i] for i in order]
    edges = [0] + cuts + [nb]
    periods = [(int(a_ * LAYOUT_BIN_S * RATE), min(int(b_ * LAYOUT_BIN_S * RATE), n))
               for a_, b_ in zip(edges, edges[1:])]
    info = {"valid_bins": int(valid.sum()), "bin_s": LAYOUT_BIN_S,
            "boundaries_s": [round(c * LAYOUT_BIN_S, 1) for c in cuts],
            "boundary_scores": [round(sc[0], 3) for sc in scores],
            "boundary_swap": [round(sc[1], 3) for sc in scores]}
    return periods, info


def _cluster_mean(cluster):
    w = sum(t.w for t in cluster)
    return sum(t.w * t.desc for t in cluster) / w


def period_seeds(trs: dict, periods: list):
    """Initial 4 players. In each period each half holds 2 players: cluster that half's tracklets
    (constrained agglomerative clustering, same lighting and scale) and keep the 2 biggest clusters.
    Then link the periods' clusters to 4 identities, longest period first: Hungarian assignment of
    the period's 4 clusters to the identities, comparing with the identity's prototype for the same
    half when it has one (the same player seen on that half in another period), else the other
    half. Partnerships may change between periods (they rotate for set 3 here), so nothing is
    assumed about teams. Returns 4 lists of tracklets and per-period info."""
    from scipy.optimize import linear_sum_assignment
    found = []
    for pi, (k0, k1) in enumerate(periods):
        halves = []
        for h in (0, 1):
            sub = [t for t in trs.values() if t.w > 0 and t.dur >= SEED_S and t.half == h
                   and k0 <= (t.k0 + t.k1) // 2 < k1]
            cl = sorted(cluster_seeds(sub), key=lambda c_: -sum(t.dur for t in c_)) if sub else []
            halves.append(cl[:2])
        found.append((pi, halves))
    found.sort(key=lambda f: -(periods[f[0]][1] - periods[f[0]][0]))
    players = [[] for _ in range(4)]
    proto = np.full((4, 2, DESC_DIM), np.nan)        # identity x half
    info = []
    for pi, halves in found:
        clusters = [(h, c) for h in (0, 1) for c in halves[h]]
        if not clusters:
            continue
        if all(len(p) == 0 for p in players):
            ids = list(range(len(clusters)))
        else:
            C = np.zeros((len(clusters), 4))
            for r, (h, c) in enumerate(clusters):
                d = _cluster_mean(c)
                for i in range(4):
                    pr = proto[i, h] if not np.isnan(proto[i, h]).any() else proto[i, 1 - h]
                    C[r, i] = float(hellinger(d, pr)) if not np.isnan(pr).any() else 1.0
            rows, ids_ = linear_sum_assignment(C)
            ids = [None] * len(clusters)
            for r, i in zip(rows, ids_):
                ids[r] = int(i)
        for (h, c), i in zip(clusters, ids):
            if i is None:
                continue
            players[i] += c
            pr = proto[i, h]
            d = _cluster_mean(c)
            proto[i, h] = d if np.isnan(pr).any() else (pr + d) / 2
        info.append({"period_s": [round(periods[pi][0] / RATE, 1), round(periods[pi][1] / RATE, 1)],
                     "near": [i for (h, c), i in zip(clusters, ids) if h == 0],
                     "far": [i for (h, c), i in zip(clusters, ids) if h == 1]})
    return players, info


def make_tracklets(det, desc, lab, tid, clean) -> dict:
    order = np.argsort(tid, kind="stable")
    split = np.split(order, np.flatnonzero(np.diff(tid[order])) + 1)
    trs = {}
    for g in split:
        if len(g) == 0 or tid[g[0]] < 0:
            continue
        g = g[np.argsort(det[g, 0], kind="stable")]
        trs[int(tid[g[0]])] = Tracklet(int(tid[g[0]]), g, det, desc, lab, clean)
    return trs


def best_pairing(sides: np.ndarray):
    """sides (4, n) in {-1, 0, +1}. The pairing ((a, b), (c, d)) whose partners share a half and
    whose opponents do not, on samples where all 4 are observed. Returns (pairing, score)."""
    m = (sides != 0).all(0)
    best, best_score = ((0, 1), (2, 3)), -1.0
    for pair in (((0, 1), (2, 3)), ((0, 2), (1, 3)), ((0, 3), (1, 2))):
        (a, b), (c, d) = pair
        if not m.any():
            break
        sc = float(np.mean((sides[a, m] == sides[b, m]) & (sides[c, m] == sides[d, m]) & (sides[a, m] != sides[c, m])))
        if sc > best_score:
            best, best_score = pair, sc
    return best, best_score


def partner_array(sides: np.ndarray, periods: list):
    """(4, n) partner of each player per sample (-1 unknown): per end period, the pairing under
    which partners share a half and opponents do not (best_pairing on that period's samples).
    Partnerships are re-estimated per period because they can change between sets."""
    n = sides.shape[1]
    partner = np.full((4, n), -1, np.int8)
    scores = []
    for k0, k1 in periods:
        pairing, sc = best_pairing(sides[:, k0:k1])
        scores.append(round(sc, 3))
        if sc < 0.5:
            continue
        for a_, b_ in pairing:
            partner[a_, k0:k1] = b_
            partner[b_, k0:k1] = a_
    return partner, scores


def team_cost(tr: Tracklet, i: int, sides: np.ndarray, partner: np.ndarray) -> float:
    """Fraction of the tracklet's samples where candidate player i would break the team layout of
    its end period: partner on the other half or an opponent on the same half (only samples where
    they are seen)."""
    pj = partner[i, tr.ks]
    bad = tot = 0
    for p in np.unique(pj):
        if p < 0:
            continue
        sel = pj == p
        ks, ts = tr.ks[sel], tr.sides[sel]
        for j in range(4):
            if j == i:
                continue
            sj = sides[j, ks]
            seen = sj != 0
            agree = sj[seen] == ts[seen]
            bad += np.sum(~agree if j == p else agree)
            tot += seen.sum()
    return bad / tot if tot else 0.0


def _continuous(a: Tracklet, b: Tracklet) -> bool:
    """b starts where a ended: short gap and a walkable distance (tighter than `reachable`)."""
    gap = (b.k0 - a.k1) / RATE
    return 0 < gap <= MOTION_GAP_S and np.hypot(*(b.p0 - a.p1)) <= MOTION_JUMP_M + MOTION_SPEED * gap


def fill_by_motion(players: list, rejected: list, protos) -> int:
    """Motion continuity for tracklets the colours could not decide (short, occluded, mixed): one
    goes to a player when it continues that player's track within MOTION_GAP_S on one side, does
    not break it on the other, its colours do not contradict (appearance <= ASSIGN_MAX), and no
    other player fits that way. Longest first; returns how many were assigned."""
    n = 0
    for t in sorted(rejected, key=lambda t: -t.dur):
        fits = []
        for i, p in enumerate(players):
            tt = p.place(t)
            if tt is None:
                continue
            if t.w > 0 and float(hellinger(t.desc, protos.get(i, t.half, (t.k0 + t.k1) // 2))) > ASSIGN_MAX:
                continue
            j = p._pos(tt)
            prev = p.trs[j - 1] if j > 0 else None
            nxt = p.trs[j] if j < len(p.trs) else None
            c_prev = prev is not None and _continuous(prev, tt)
            c_next = nxt is not None and _continuous(tt, nxt)
            if c_prev or c_next:
                fits.append((i, tt))
        if len(fits) == 1:
            players[fits[0][0]].add(fits[0][1])
            n += 1
    return n


def assign_identities(det, desc, lab, tid, clean, n: int):
    trs = make_tracklets(det, desc, lab, tid, clean)
    periods, layout_info = segment_periods(det, desc, clean, tid, n)
    seed_lists, seed_info = period_seeds(trs, periods)
    layout_info["seeds"] = seed_info
    print(f"  periods: {layout_info}")
    players = []
    for c in seed_lists:
        idn = Identity(n)
        for t in sorted(c, key=lambda t: -t.dur):
            tt = idn.place(t)
            if tt is not None:
                idn.add(tt)
        players.append(idn)
    order = sorted(trs.values(), key=lambda t: -t.dur)
    history = []
    for rnd in range(ROUNDS):
        sides = np.array([p.side for p in players])
        partner, pscores = partner_array(sides, periods)
        use_team = True
        protos = LocalPrototypes(players, n)
        new = [Identity(n) for _ in range(4)]
        n_elim = 0
        rejected = []
        for t in order:
            cands = []
            kmid = (t.k0 + t.k1) // 2
            apps = [float(hellinger(t.desc, protos.get(i, t.half, kmid))) if t.w > 0 else 0.5
                    for i in range(4)]
            costs = [apps[i] + (TEAM_W * team_cost(t, i, sides, partner) if use_team else 0.0)
                     for i in range(4)]
            for i in range(4):
                tt = new[i].place(t)
                if tt is None:
                    continue
                # absolute colour gate, and clearly cheaper than any other player (the team term
                # included: it is what separates two dark tops on different teams)
                others = min(costs[j] for j in range(4) if j != i)
                if apps[i] > ASSIGN_MAX or (costs[i] > ASSIGN_SURE and costs[i] > ASSIGN_RATIO * others):
                    continue
                cands.append((costs[i], i, tt))
            cands.sort(key=lambda c: c[:2])
            if cands and cands[0][0] <= COST_MAX and (t.w > 0 or (len(cands) == 1 and t.dur <= 1.0)):
                new[cands[0][1]].add(cands[0][2])   # (no colour evidence: only short ones forced)
                continue
            # Elimination: exactly 4 players. A tracklet that matches nobody's colours (e.g. new
            # clothes) is the one free, reachable player when the other 3 are present during its
            # span and the team layout agrees (both judged on the previous round's assignment).
            if use_team and t.dur >= ELIM_MIN_S:
                present = [np.mean(sides[j, t.ks] != 0) for j in range(4)]
                absent = [i for i in range(4) if present[i] < 0.1]
                i = absent[0] if len(absent) == 1 else None
                tt = new[i].place(t) if i is not None else None
                if tt is not None and min(present[j] for j in range(4) if j != i) >= 0.5 \
                        and team_cost(tt, i, sides, partner) <= 0.2:
                    new[i].add(tt)
                    n_elim += 1
                    continue
            rejected.append(t)
        n_motion = fill_by_motion(new, rejected, protos)
        n_rej = len(rejected) - n_motion
        prev_ids = [{tr.id for tr in p.trs} for p in players]
        changed = sum(1 for i in range(4) for tr in new[i].trs if tr.id not in prev_ids[i])
        players = new
        history.append({"round": rnd, "period_pairing_scores": pscores,
                        "assigned_samples": int(sum(sum(tr.n for tr in p.trs) for p in players)),
                        "rejected": n_rej, "by_elimination": n_elim, "by_motion": n_motion, "moved_tracklets": changed})
        print(f"  round {rnd}: pairing scores {pscores}, rejected {n_rej}, "
              f"by elimination {n_elim}, by motion {n_motion}, moved {changed}")
    return players, trs, periods, layout_info, n_rej, history


def lineups_and_changeovers(sides: np.ndarray, periods: list) -> tuple[list, list]:
    """Per end period: which pair is on the near half and which on the far half (partners share a
    half), from the final identities. Consecutive periods with the same line-up are merged. A
    changeover is the switch between two line-ups; its interval runs from the last sample with the
    old near pair both on the near half to the first sample with the new near pair both there,
    searched between the midpoints to the neighbouring boundaries (periods can be short). Line-up
    boundaries are then moved to the changeover END (t_to): the old line-up holds until the new
    one is in place."""
    lineups = []
    for k0, k1 in periods:
        (p1, p2), sc = best_pairing(sides[:, k0:k1])
        seg = sides[:, k0:k1]
        near_first = np.mean(seg[list(p1)][seg[list(p1)] != 0] < 0) if (seg[list(p1)] != 0).any() else 0.5
        near, far = (p1, p2) if near_first >= 0.5 else (p2, p1)
        lu = {"k0": k0, "k1": k1, "near": sorted(map(int, near)), "far": sorted(map(int, far)),
              "pairing_score": round(sc, 3)}
        if lineups and lineups[-1]["near"] == lu["near"] and lineups[-1]["far"] == lu["far"]:
            lineups[-1]["k1"] = k1
        else:
            lineups.append(lu)
    changes = []
    for a_, b_ in zip(lineups, lineups[1:]):
        bnd = b_["k0"]
        lo, hi = (a_["k0"] + bnd) // 2, (bnd + b_["k1"]) // 2
        old_ok = np.flatnonzero((sides[a_["near"], lo:hi] < 0).all(0)) + lo
        old_ok = old_ok[old_ok <= bnd + int(30 * RATE)]
        t_from = int(old_ok.max()) if len(old_ok) else bnd
        new_ok = np.flatnonzero((sides[b_["near"], lo:hi] < 0).all(0)) + lo
        new_ok = new_ok[new_ok > t_from]
        t_to = int(new_ok.min()) if len(new_ok) else bnd
        changes.append({"t_from": round(t_from / RATE, 1), "t_to": round(t_to / RATE, 1),
                        "near_before": a_["near"], "near_after": b_["near"]})
        a_["k1"] = b_["k0"] = t_to
    return lineups, changes


def median_lab(lab, clean, det, mine) -> list:
    """Typical Lab colour (torso, legs) of a player: median over its clean near-half detections
    (large and well lit); the median also ignores a warm-up hoodie worn for a minority of the time."""
    m = mine & clean & (det[:, 7] < 0) & ~np.isnan(lab).any(1)
    if m.sum() < 20:
        m = mine & ~np.isnan(lab).any(1)
    return np.median(lab[m], axis=0).tolist() if m.any() else [np.nan] * 6


def stage_identify(ctx: Ctx, force=False):
    out = ctx.dir / "identities.json"
    if not force and fresh(out, [ctx.dir / "tracklets.npz"]):
        print("identify: cached")
        return
    z = np.load(ctx.dir / "tracklets.npz")
    det, desc, lab, tid, clean = z["det"], z["desc"], z["lab"], z["tid"], z["clean"]
    n = int(math.ceil(ctx.duration * RATE))
    players, trs, periods, layout_info, rejected, history = assign_identities(det, desc, lab, tid, clean, n)
    owner = np.full(len(det), -1, int)
    for i, p in enumerate(players):
        for t in p.trs:
            owner[t.idx] = i
    sides = np.array([p.side for p in players])
    lineups, changes = lineups_and_changeovers(sides, periods)
    res = {
        "owner": owner.tolist(),
        "lineups": lineups,
        "changeovers": changes,
        "periods": layout_info,
        "unassigned_tracklets": rejected,
        "rounds": history,
        "n_tracklets": len(trs),
        "prototypes": [p.desc.tolist() for p in players],
        "prototypes_half": [[p.proto(0).tolist(), p.proto(1).tolist()] for p in players],
        "labs": [median_lab(lab, clean, det, owner == i) for i in range(4)],
        "consistency": identity_consistency(det, desc, clean, owner, LocalPrototypes(players, n)),
    }
    out.write_text(json.dumps(res))
    print(f"identify: {len(trs)} tracklets, unassigned {rejected}, line-ups "
          f"{[(round(l['k0'] / RATE), l['near'], l['far'], l['pairing_score']) for l in lineups]}, "
          f"changeovers {changes}")


# ---------------------------------------------------------------------------
# Stage 4: export (dense 5 Hz series per player)
# ---------------------------------------------------------------------------

NAME_WIN_S = 120.0            # naming: median x over this long after the warm-up (Astra overview)
INTERP_MAX = int(1.0 * RATE)  # interpolate gaps of at most this many samples
SMOOTH = 3                    # centred moving-average window (samples) on court x, y; 1 = off

HUE_NAMES = ["red-orange", "orange-yellow", "yellow", "lime", "green", "green", "teal", "blue", "blue",
             "purple", "pink", "red"]                       # 12 bins of 30 degrees from 0
V_NAMES = ["black", "very dark", "dark", "mid grey", "light grey", "white"]   # V_EDGES bins


def colour_name(hist: np.ndarray) -> str:
    """Name of the dominant colour of one region histogram (REG_DIM). Under this venue's blue cast
    dark clothes are named by brightness only (see the descriptor notes)."""
    scores = {}
    for j, nm in enumerate(HUE_NAMES):
        scores[nm] = scores.get(nm, 0) + hist[j]
    for j, nm in enumerate(V_NAMES):
        scores[nm] = scores.get(nm, 0) + hist[N_HUE + j]
    return max(scores, key=scores.get)


def lab_hex(lab3) -> str:
    lab = np.uint8([[np.clip(np.nan_to_num(lab3), 0, 255)]])
    rgb = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)[0, 0][::-1].astype(int)
    return "#%02x%02x%02x" % tuple(rgb)


# Hidden feet (export only). The box bottom is the feet only when the feet are visible. Two places
# hide them systematically (docs/PLAYERS.md "Hidden feet"):
#  * frame bottom: the camera hangs above the near back glass, so a near player deeper than the
#    bottom frame edge (|y| ~ 8.95 m here) has no feet in the image;
#  * net tape: from this camera height the far ground closer than ~2.8 m to the net is seen only
#    through the net mesh, where YOLO stops the box at the tape. Such far players were all placed on
#    the tape's ground line (a pile-up at 2.8-3.0 m, almost nothing at 2.0-2.5 m).
# For these boxes the position comes from the box top: the ray through it meets a plane at height z,
# where z is calibrated on the same match so that, for boxes whose feet ARE visible in the band next
# to the hidden region, the box-top estimate lands on the feet in the median (top_height_for). z is
# not the body height: right below the camera the box top lands like a point ~2.3 m up (the fixed
# 1.75 m of the tracklets stage put those players ~0.5 m too close to the net). The result is then
# clamped into the region where the feet must be (behind the frame edge, or between the net and the
# tape's ground line).
TRUNC_PX = 10                 # box bottom this close to the frame bottom: feet cut off (YOLO stops 1-8 px short)
NET_TAPE_PX = (-2.0, 3.0)     # far box bottom within this of the net tape's image row: feet behind the tape
NET_TAPE_Z = 0.9              # metres: height of the net tape (0.88 centre, 0.92 posts)
REF_BAND_M = 0.75             # metres: band of visible feet next to a hidden region that calibrates z
NET_MIN_Y = 0.3               # metres: a far player's feet cannot be closer than this to the net


def top_height_for(geo: Geometry, boxes: np.ndarray, feet: np.ndarray, n_max: int = 2000) -> float:
    """The plane height z (m) at which the box tops' viewing rays land, in the median, on the
    visible feet's court y (bisection: a higher plane meets every ray closer to the camera)."""
    if len(boxes) > n_max:
        pick = np.random.default_rng(0).choice(len(boxes), n_max, replace=False)
        boxes, feet = boxes[pick], feet[pick]
    top = np.c_[(boxes[:, 0] + boxes[:, 2]) / 2, boxes[:, 1]]
    toward_cam = np.sign(feet[:, 1] - geo.camera_y)           # +1: y decreases towards the camera
    lo, hi = 0.5, 3.5
    for _ in range(25):
        z = (lo + hi) / 2
        err = np.nanmedian((geo.plane(top, z)[:, 1] - feet[:, 1]) * toward_cam)
        lo, hi = (z, hi) if err > 0 else (lo, z)
    return (lo + hi) / 2


def net_tape_row(geo: Geometry, u: np.ndarray) -> np.ndarray:
    """Image row of the net tape at image column u (raw px)."""
    xs = np.linspace(-6, 6, 121)
    tape = geo.project(np.c_[xs, np.zeros_like(xs), np.full_like(xs, NET_TAPE_Z)])
    return np.interp(u, tape[:, 0], tape[:, 1])


def refine_hidden_feet(det: np.ndarray, geo: Geometry, use: np.ndarray):
    """Court positions of the rows in `use` with hidden feet re-estimated from the box top.
    Returns (xy (N, 2) for all rows, kind (N,) 0 visible / 1 frame bottom / 2 net tape, report)."""
    boxes = det[:, 1:5]
    cx = (boxes[:, 0] + boxes[:, 2]) / 2
    xy = geo.ground(np.c_[cx, boxes[:, 3]])
    kind = np.zeros(len(det), np.int8)
    trunc = use & (boxes[:, 3] >= geo.h - TRUNC_PX)
    dv = boxes[:, 3] - net_tape_row(geo, cx)
    tape = use & ~trunc & (xy[:, 1] > 0) & (dv >= NET_TAPE_PX[0]) & (dv < NET_TAPE_PX[1])
    edge = geo.ground(np.c_[cx, np.full(len(det), geo.h - 1.0)])       # ground at the frame bottom
    tape_y = xy[:, 1].copy()                                             # ground under the tape row
    visible = use & ~trunc & ~tape
    # reference bands: visible feet within REF_BAND_M of the hidden region's boundary
    y, edge_y = xy[:, 1], np.nanmedian(edge[:, 1])
    tape_y0 = np.nanmedian(tape_y[tape]) if tape.any() else np.nan
    ref_trunc = visible & (y < 0) & (y > edge_y) & (y < edge_y + REF_BAND_M)
    ref_tape = visible & (y > 0) & (dv < NET_TAPE_PX[0]) & (y < tape_y0 + REF_BAND_M)
    report = {}
    for k, name, hidden, ref in ((1, "frame_bottom", trunc, ref_trunc), (2, "net_tape", tape, ref_tape)):
        if not hidden.any() or ref.sum() < 50:
            report[name] = {"n": int(hidden.sum()), "z_m": None, "note": "too few reference boxes; left as is"}
            continue
        z = top_height_for(geo, boxes[ref], xy[ref])
        est = geo.plane(np.c_[cx[hidden], boxes[hidden, 1]], z)
        if k == 1:      # the feet are behind the frame edge (y below the edge's ground y), inside the glass
            est[:, 1] = np.clip(est[:, 1], -M.COURT["half_length"] - 0.2, edge[hidden, 1])
        else:           # the feet are between the net and the tape's ground line
            est[:, 1] = np.clip(est[:, 1], NET_MIN_Y, tape_y[hidden])
        before = det[hidden, 7]          # the tracklets stage's estimate (box bottom; box top at PLAYER_HEIGHT)
        ok = ~np.isnan(est).any(1)
        idx = np.flatnonzero(hidden)[ok]
        xy[idx] = est[ok]
        kind[idx] = k
        report[name] = {"n": int(ok.sum()), "z_m": round(z, 3), "n_ref": int(ref.sum()),
                        "median_abs_y_before": round(float(np.median(np.abs(before[ok]))), 2),
                        "median_abs_y_after": round(float(np.median(np.abs(est[ok, 1]))), 2)}
    return xy, kind, report


def _runs(mask: np.ndarray):
    """(start, end_exclusive) of runs of True."""
    m = np.r_[False, mask, False].astype(int)
    d = np.diff(m)
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


def stage_export(ctx: Ctx, force=False):
    if not force and fresh(ctx.out, [ctx.dir / "identities.json"]):
        print("export: cached")
        return
    z = np.load(ctx.dir / "tracklets.npz")
    det, desc, tid = z["det"], z["desc"], z["tid"]
    idn = json.loads((ctx.dir / "identities.json").read_text())
    owner = np.array(idn["owner"])
    # tracklets' positions are association-only; the exported ones re-place boxes with hidden feet
    det = det.copy()
    det[:, 6:8], _, hidden_feet = refine_hidden_feet(det, Geometry(ctx.cal), owner >= 0)
    n = int(math.ceil(ctx.duration * RATE))
    k_all = np.clip(np.round(det[:, 0] * RATE).astype(int), 0, n - 1)
    cols = {c: np.full((4, n), np.nan) for c in ("x", "y", "bx", "by", "bw", "bh", "conf")}
    for i in range(4):
        m = owner == i
        k = k_all[m]
        d = det[m]
        cols["x"][i, k], cols["y"][i, k] = d[:, 6], d[:, 7]
        cols["bx"][i, k], cols["by"][i, k] = d[:, 1], d[:, 2]
        cols["bw"][i, k], cols["bh"][i, k] = d[:, 3] - d[:, 1], d[:, 4] - d[:, 2]
        cols["conf"][i, k] = d[:, 5]
    observed = ~np.isnan(cols["x"])
    raw_xy = np.stack([cols["x"].copy(), cols["y"].copy()])
    interp = np.zeros((4, n), bool)
    for i in range(4):
        for a, b in _runs(~observed[i]):
            if a == 0 or b == n or b - a > INTERP_MAX:
                continue
            w = (np.arange(a, b) - (a - 1)) / (b - (a - 1))
            for c in cols:
                v0, v1 = cols[c][i, a - 1], cols[c][i, b]
                cols[c][i, a:b] = v0 + (v1 - v0) * w
            cols["conf"][i, a:b] = 0.5 * np.minimum(cols["conf"][i, a - 1], cols["conf"][i, b])
            interp[i, a:b] = True
        if SMOOTH > 1:
            for c in ("x", "y"):
                v = cols[c][i]
                for a, b in _runs(~np.isnan(v)):
                    if b - a >= SMOOTH:
                        seg = v[a:b]
                        pad = np.pad(seg, SMOOTH // 2, mode="edge")
                        v[a:b] = np.convolve(pad, np.ones(SMOOTH) / SMOOTH, mode="valid")
    names, order, naming = name_players(ctx, idn, cols, observed)
    pid_of = {i: pid for pid, i in zip(names, order)}
    players = {}
    for pid, i in zip(names, order):
        lab = np.array(idn["labs"][i])
        near_proto = np.array(idn["prototypes_half"][i][0])
        torso, legs = colour_name(near_proto[:REG_DIM]), colour_name(near_proto[REG_DIM:])
        torso_hex, legs_hex = lab_hex(lab[:3]), lab_hex(lab[3:])
        players[pid] = {
            "team": "A" if pid in near_or_far(idn["lineups"][0], pid_of, "P1") else "B",  # at the start; see "lineups"
            "appearance": f"{torso} top, {legs} shorts",
            "colours": {"torso": torso_hex, "legs": legs_hex},
            "descriptor": [round(v, 4) for v in idn["prototypes"][i]],
            "coverage": round(float(observed[i].mean()), 4),
            "x": _q(cols["x"][i], 2), "y": _q(cols["y"][i], 2),
            "bx": _q(cols["bx"][i], 0), "by": _q(cols["by"][i], 0),
            "bw": _q(cols["bw"][i], 0), "bh": _q(cols["bh"][i], 0),
            "conf": _q(cols["conf"][i], 2),
            "interpolated": interp[i].astype(int).tolist(),
        }
    # Line-ups: team A is always the pair with P1 (partnerships can change between sets). Boundaries
    # are the changeover ends (t_to), see lineups_and_changeovers.
    lineups = []
    for lu in idn["lineups"]:
        near = sorted(pid_of[i] for i in lu["near"])
        far = sorted(pid_of[i] for i in lu["far"])
        a_pair, b_pair = (near, far) if "P1" in near else (far, near)
        lineups.append({"t0": round(lu["k0"] / RATE, 1), "t1": round(lu["k1"] / RATE, 1),
                        "teams": {"A": a_pair, "B": b_pair}, "near": "A" if "P1" in near else "B",
                        "pairing_score": lu["pairing_score"]})
    changeovers = [{"t_from": c["t_from"], "t_to": c["t_to"],
                    "near_before": sorted(pid_of[i] for i in c["near_before"]),
                    "near_after": sorted(pid_of[i] for i in c["near_after"])} for c in idn["changeovers"]]
    # on-court count: plausible people on court per sample (detections after filtering + dedupe)
    kk = k_all[tid >= 0]
    on_count = np.bincount(kk, minlength=n)[:n]
    tracked = (~np.isnan(cols["x"])).sum(0)
    metrics = compute_metrics(cols, observed, raw_xy, on_count, idn, order)
    out = {
        "schema": "padel-players/1",
        "match_id": ctx.match,
        "rate_hz": RATE, "t0": 0.0, "n": n,
        "units": {"x": "m", "y": "m", "bx": "px (source, bbox top-left)", "by": "px", "bw": "px", "bh": "px"},
        "players": players,
        "lineups": lineups,
        "changeovers": changeovers,
        "on_court_count": on_count.tolist(),
        "tracked_count": tracked.tolist(),
        "metrics": metrics,
        "naming": naming,
        "params": {"tiles": ctx.tiles, "crop_y0": ctx.crop_y0, "det_conf": DET_CONF, "court_margin_m": COURT_MARGIN,
                   "gate_m": GATE_M, "close_m": CLOSE_M, "seed_s": SEED_S, "merge_max": MERGE_MAX,
                   "assign_max": ASSIGN_MAX, "interp_max_samples": INTERP_MAX, "smooth": SMOOTH,
                   "hidden_feet": hidden_feet},
        "provenance": {"stage": "players", "model": MODEL.name, "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                       "video": str(ctx.video.relative_to(ROOT)),
                       "calibration_sha256": hashlib.sha256(ctx.cal_path.read_bytes()).hexdigest()[:16],
                       "code": code_version()},
    }
    ctx.out.write_text(json.dumps(out, separators=(",", ":")))
    print(f"export: {ctx.out} ({ctx.out.stat().st_size / 1e6:.1f} MB)")
    print(json.dumps(metrics, indent=1))


def code_version() -> str:
    """git HEAD of the repo, with '+dirty' when pipeline/players.py has uncommitted changes."""
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "pipeline/players.py", "pipeline/model.py"],
                               cwd=ROOT, capture_output=True, text=True).stdout.strip()
        return head + ("+dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def near_or_far(lu: dict, pid_of: dict, anchor: str) -> list:
    """Player ids of the pair (in line-up `lu`, identity indices) that contains `anchor`."""
    for pair in (lu["near"], lu["far"]):
        ids = [pid_of[j] for j in pair]
        if anchor in ids:
            return ids
    return []


# Lightness / hue words in free-text clothing descriptors (Astra overview), for the naming check.
LIGHT_WORDS = {"white": 9, "off-white": 9, "pale": 8, "cream": 8, "light": 7, "yellow": 7, "orange": 6,
               "red": 5, "grey": 5, "gray": 5, "blue": 4, "green": 4, "olive": 3, "charcoal": 3,
               "navy": 2, "dark": 2, "black": 1}
RED_WORDS = ("orange", "red", "pink", "coral")


def _first_clause(desc: str) -> str:
    return desc.lower().split(",")[0]


def name_players(ctx: Ctx, idn: dict, cols: dict, observed: np.ndarray):
    """P1..P4 for the 4 identities. With an Astra overview, its own facts decide: each overview
    player has start_end (near/far) and start_position (left/right, camera view) at the start of
    play; the identity in that place over NAME_WIN_S after the overview's warm-up end gets that id.
    Without one: P1, P2 = near pair, P3, P4 = far pair, each left to right. Either way the names are
    then checked against the overview's clothing words (lightest, darkest, reddest top) and the
    result is reported, not silently trusted. Returns (names, identity order, naming info)."""
    lus = idn["lineups"]
    l0 = lus[0]
    warm = C.warmup_end_s(ctx.match)
    s0 = min(max(l0["k0"], int((warm or 0.0) * RATE)), l0["k1"] - 1)
    e0 = min(s0 + int(NAME_WIN_S * RATE), l0["k1"])

    def by_x(pair):
        return sorted(pair, key=lambda i: np.nanmedian(cols["x"][i, s0:e0]) if observed[i, s0:e0].any() else 0)

    slots = {("near", "left"): None, ("near", "right"): None, ("far", "left"): None, ("far", "right"): None}
    (slots[("near", "left")], slots[("near", "right")]) = by_x(l0["near"])
    (slots[("far", "left")], slots[("far", "right")]) = by_x(l0["far"])
    ov = C.overview(ctx.match)
    ov_players = (ov or {}).get("players") or []
    keyed = {(p.get("start_end"), p.get("start_position")): p["id"] for p in ov_players}
    if set(keyed) == set(slots) and len(set(keyed.values())) == 4:
        method = "Astra overview start_end/start_position"
        pairs = sorted((keyed[k], i) for k, i in slots.items())
    else:
        method = "convention (no usable overview): near pair left-right, then far pair"
        pairs = list(zip(["P1", "P2", "P3", "P4"], slots.values()))
    names, order = [p for p, _ in pairs], [i for _, i in pairs]
    # appearance check against the overview descriptors
    checks = {}
    if ov_players:
        L = {pid: idn["labs"][i][0] for pid, i in pairs}        # torso Lab L (0-255)
        A = {pid: idn["labs"][i][1] for pid, i in pairs}        # torso Lab a (red-green)
        light = {p["id"]: next((v for w, v in sorted(LIGHT_WORDS.items(), key=lambda x: -len(x[0]))
                                if w in _first_clause(p["descriptor"])), None) for p in ov_players}
        if all(v is not None for v in light.values()):
            for kind, pick in (("lightest", max), ("darkest", min)):
                best = pick(light.values())
                said = [p for p, v in light.items() if v == best]
                if len(said) == 1:
                    checks[kind] = {"overview": said[0], "tracked": pick(L, key=L.get)}
        red = [p["id"] for p in ov_players if any(w in _first_clause(p["descriptor"]) for w in RED_WORDS)]
        if len(red) == 1:
            checks["reddest"] = {"overview": red[0], "tracked": max(A, key=A.get)}
    agrees = all(c["overview"] == c["tracked"] for c in checks.values()) if checks else None
    if agrees is False:
        print(f"  WARNING naming: tracked colours disagree with the overview descriptors: {checks}")
    info = {"method": method, "window_s": [round(s0 / RATE, 1), round(e0 / RATE, 1)],
            "warmup_end_s": warm, "appearance_checks": checks, "appearance_agrees": agrees}
    return names, order, info


def _q(v: np.ndarray, nd: int):
    return [None if np.isnan(a) else (round(float(a), nd) if nd else int(round(a))) for a in v]


def _jitter(x: np.ndarray, y: np.ndarray):
    """|p_i - (p_{i-1} + p_{i+1}) / 2| over consecutive valid triples, and the y of the middle one."""
    ok = ~np.isnan(x[:-2]) & ~np.isnan(x[1:-1]) & ~np.isnan(x[2:])
    d = np.hypot(x[1:-1] - (x[:-2] + x[2:]) / 2, y[1:-1] - (y[:-2] + y[2:]) / 2)
    return d[ok], y[1:-1][ok]


def compute_metrics(cols, observed, raw_xy, on_count, idn, order) -> dict:
    """Coverage is reported over the whole match and over the samples when all 4 players are on
    court (4+ plausible people detected within +-2 s; excludes breaks off court and changeovers)."""
    import pandas as pd
    n = observed.shape[1]
    have = ~np.isnan(cols["x"])
    all_on = pd.Series(on_count).rolling(int(4 * RATE) + 1, center=True, min_periods=1).max().to_numpy() >= 4
    for c in idn["changeovers"]:
        all_on[int(c["t_from"] * RATE):int(c["t_to"] * RATE) + 1] = False
    m = {"samples": n, "samples_all_on_court": int(all_on.sum())}
    m["pct_all4_observed"] = round(float((observed.sum(0) == 4).mean()) * 100, 1)
    m["pct_all4_with_interp"] = round(float((have.sum(0) == 4).mean()) * 100, 1)
    m["pct_all4_observed_when_on_court"] = round(float((observed.sum(0) == 4)[all_on].mean()) * 100, 1)
    m["pct_all4_with_interp_when_on_court"] = round(float((have.sum(0) == 4)[all_on].mean()) * 100, 1)
    m["pct_ge3_with_interp_when_on_court"] = round(float((have.sum(0) >= 3)[all_on].mean()) * 100, 1)
    m["per_player_coverage_when_on_court_pct"] = [round(float(have[i, all_on].mean()) * 100, 1) for i in order]
    raw = [_jitter(raw_xy[0, i], raw_xy[1, i]) for i in range(4)]
    raw_j = np.concatenate([r[0] for r in raw])
    raw_y = np.concatenate([r[1] for r in raw])
    sm_j = np.concatenate([_jitter(cols["x"][i], cols["y"][i])[0] for i in range(4)])
    m["jitter_raw_median_m"] = round(float(np.median(raw_j)), 3)
    m["jitter_raw_median_near_m"] = round(float(np.median(raw_j[raw_y < 0])), 3)
    m["jitter_raw_median_far_m"] = round(float(np.median(raw_j[raw_y >= 0])), 3)
    m["jitter_smoothed_median_m"] = round(float(np.median(sm_j)), 3)
    m["changeovers"] = len(idn["changeovers"])
    m["lineup_pairing_scores"] = [lu["pairing_score"] for lu in idn["lineups"]]
    m["unassigned_tracklets"] = idn["unassigned_tracklets"]
    cons = idn["consistency"]
    m["appearance_consistent_windows_pct"] = [cons["appearance_consistent_windows_pct"][i] for i in order]
    m["suspected_switch_runs"] = cons["suspected_switch_runs"]
    m["windows_checked"] = cons["windows_checked"]
    return m


def identity_consistency(det, desc, clean, owner, protos: "LocalPrototypes", win_s=10.0) -> dict:
    """Appearance check of the identities: per player, 10 s windows of its clean detections (on one
    half). A window is consistent when its mean colour is closer to that player's local prototype
    than to any other player's. Runs of inconsistent windows count as suspected identity switches.
    (Prototypes come from the same assignment, so this finds windows that look like someone else;
    it cannot see a switch between two players who look the same.)"""
    per, switches, total = [], 0, 0
    kwin = np.floor(det[:, 0] / win_s).astype(int)
    half = (det[:, 7] > 0).astype(int)
    for i in range(4):
        m = (owner == i) & clean & (desc.sum(1) > 0)
        if not m.any():
            per.append(None)
            continue
        key = kwin[m] * 2 + half[m]
        uk, inv = np.unique(key, return_inverse=True)
        mean = np.zeros((len(uk), desc.shape[1]))
        np.add.at(mean, inv, desc[m])
        cnt = np.bincount(inv)
        mean /= cnt[:, None]
        ok = []
        for u, d, c in zip(uk, mean, cnt):
            if c < 10:
                continue
            kmid = int((u // 2 + 0.5) * win_s * RATE)
            dist = [float(hellinger(d, protos.get(j, int(u % 2), kmid))) for j in range(4)]
            ok.append(int(np.argmin(dist)) == i)
        ok = np.array(ok, bool)
        per.append(round(float(ok.mean()) * 100, 1) if len(ok) else None)
        total += len(ok)
        switches += int(np.sum(np.diff(np.r_[0, (~ok).astype(int)]) == 1))
    return {"appearance_consistent_windows_pct": per, "suspected_switch_runs": switches,
            "windows_checked": total}


# ---------------------------------------------------------------------------
# Stage 5: check images
# ---------------------------------------------------------------------------

PCOL = {"P1": (60, 80, 230), "P2": (40, 200, 250), "P3": (230, 120, 40), "P4": (200, 60, 200)}  # BGR


def grab(video: Path, t: float, size) -> np.ndarray:
    out = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(out, np.uint8).reshape(size[1], size[0], 3).copy()


def minimap(data: dict, k: int, scale=22, trail=25) -> np.ndarray:
    W, H = int(10 * scale) + 40, int(20 * scale) + 40
    img = np.full((H, W, 3), 40, np.uint8)
    def P(x, y):
        return int(20 + (x + 5) * scale), int(20 + (10 - y) * scale)
    cv2.rectangle(img, P(-5, 10), P(5, -10), (200, 200, 200), 1)
    for y in (0, 6.95, -6.95):
        cv2.line(img, P(-5, y), P(5, y), (200, 200, 200) if y else (255, 255, 255), 1 if y else 2)
    cv2.line(img, P(0, 6.95), P(0, -6.95), (200, 200, 200), 1)
    for pid, d in data["players"].items():
        pts = [(d["x"][j], d["y"][j]) for j in range(max(0, k - trail), k + 1) if d["x"][j] is not None]
        for a, b in zip(pts, pts[1:]):
            cv2.line(img, P(*a), P(*b), PCOL[pid], 1)
        if d["x"][k] is not None:
            cv2.circle(img, P(d["x"][k], d["y"][k]), 6, PCOL[pid], -1)
            cv2.putText(img, pid, (P(d["x"][k], d["y"][k])[0] + 7, P(d["x"][k], d["y"][k])[1] + 4),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
    return img


def render_check(ctx: Ctx, data: dict, t: float, label: str) -> Path:
    img = grab(ctx.video, t, ctx.size)
    k = int(round(t * RATE))
    for pid, d in data["players"].items():
        if d["bx"][k] is None:
            continue
        x, y, w, h = d["bx"][k], d["by"][k], d["bw"][k], d["bh"][k]
        col = PCOL[pid]
        cv2.rectangle(img, (x, y), (x + w, y + h), col, 2 if not d["interpolated"][k] else 1)
        txt = f"{pid}{'*' if d['interpolated'][k] else ''} ({d['x'][k]:+.1f},{d['y'][k]:+.1f})"
        cv2.putText(img, txt, (x, max(12, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 3)
        cv2.putText(img, txt, (x, max(12, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 1)
    mm = minimap(data, k)
    W = img.shape[1]
    img[10:10 + mm.shape[0], W - mm.shape[1] - 10:W - 10] = mm
    lu = next((x for x in data["lineups"] if x["t0"] <= t < x["t1"]), None)
    lu_txt = f"A={'+'.join(lu['teams']['A'])} {'near' if lu['near'] == 'A' else 'far'}" if lu else "A=?"
    head = f"t={t:.1f}s {label} on_court={data['on_court_count'][k]} {lu_txt}"
    cv2.putText(img, head, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 5)
    cv2.putText(img, head, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    y0 = 80
    for pid, d in data["players"].items():
        s = f"{pid}: {d['appearance']}"
        cv2.putText(img, s, (20, y0), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 4)
        cv2.putText(img, s, (20, y0), cv2.FONT_HERSHEY_SIMPLEX, 0.6, PCOL[pid], 2)
        y0 += 26
    out = ctx.check_dir / f"check_{int(t):05d}_{label}.jpg"
    cv2.imwrite(str(out), img[:, :, :], [cv2.IMWRITE_JPEG_QUALITY, 85])
    return out


def stage_check(ctx: Ctx, times=None):
    data = json.loads(ctx.out.read_text())
    if times is None:
        dur = data["n"] / RATE
        times = [(dur * f, "spread") for f in (0.12, 0.3, 0.5, 0.7, 0.88)]
        for c in data["changeovers"][:3]:
            times.append((c["t_to"] + 15.0, "after_changeover"))
    for t, label in times:
        print("check:", render_check(ctx, data, t, label))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["detect", "appearance", "tracklets", "identify", "export", "check", "all"])
    ap.add_argument("--match", help="default: the only data/<m>/match_config.json, or $PADEL_MATCH")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--start", type=float, help="detect: first second (benchmark slices)")
    ap.add_argument("--dur", type=float, help="detect: seconds to process")
    ap.add_argument("--times", type=str, help="check: comma-separated seconds")
    ap.add_argument("--force", action="store_true", help="recompute this stage even if cached")
    ap.add_argument("--partial", action="store_true", help="tracklets: use only chunks with appearance")
    a = ap.parse_args(argv)
    ctx = Ctx(a.match or C.default_match())
    st = a.stage
    if st in ("detect", "all"):
        stage_detect(ctx, a.workers, a.threads, a.start, a.dur, a.force and st == "detect")
    if st in ("appearance", "all"):
        stage_appearance(ctx, a.workers, a.force and st == "appearance")
    # 'all' reruns a stage when its input is newer than its output; naming a stage always runs it
    if st in ("tracklets", "all"):
        stage_tracklets(ctx, force=a.force or st == "tracklets", partial=a.partial)
    if st in ("identify", "all"):
        stage_identify(ctx, force=a.force or st == "identify")
    if st in ("export", "all"):
        stage_export(ctx, force=a.force or st == "export")
    if st in ("check", "all"):
        times = [(float(x), "t") for x in a.times.split(",")] if a.times else None
        stage_check(ctx, times)


if __name__ == "__main__":
    main()
