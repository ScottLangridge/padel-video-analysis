"""Stage `detect`: ffmpeg pipe (fps=RATE) -> two-tile YOLO person detection (OpenVINO) -> foot
point -> court metres. One det/*.npz per CHUNK_S chunk (resumable)."""
from __future__ import annotations

import json
import os
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import cv2
import numpy as np

import jsonio

from .common import (CHUNK_S, COURT_MARGIN, DET_CONF, DT, MODEL, MODEL_OV, RATE, Ctx, Geometry, box_containment,
                     box_iou, media, on_court)

# Columns of the "det" array in det/*.npz (pipeline/ball.py reads these files too)
DET_COLS = ["t", "x0", "y0", "x1", "y1", "conf", "cx", "cy", "trunc"]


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
        if all(box_iou(b[i], b[j]) < 0.5 and box_containment(b[i], b[j]) < 0.8 for j in kept):
            kept.append(i)
    kept = np.array(kept, int)
    return b[kept], c[kept]


def frames(video: Path, start: float, dur: float, size, crop_y0: int):
    """Yield (t, frame) at RATE Hz for [start, start+dur): rows crop_y0..H, BGR, source resolution."""
    W, H = size
    h = H - crop_y0
    vf = f"fps={RATE:g},crop={W}:{h}:0:{crop_y0}"
    for k, buf in enumerate(media.stream_raw(video, start, dur, vf, W * h * 3, threads=2)):
        yield round(start + k * DT, 3), np.frombuffer(buf, np.uint8).reshape(h, W, 3)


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
    arr = np.array(rows, np.float64).reshape(-1, len(DET_COLS))
    np.savez_compressed(out + ".tmp.npz", det=arr, start=start, dur=dur, frames=nf,
                        tiles=json.dumps(ctx.tiles), crop_y0=ctx.crop_y0)
    os.replace(out + ".tmp.npz", out)
    return {"start": start, "frames": nf, "dets": len(arr), "sec": time.time() - t0}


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
            jsonio.write_json(prog, msg, indent=None)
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
        if ("tiles" in zd.files and json.loads(str(zd["tiles"])) != [list(t) for t in ctx.tiles]) or \
                ("crop_y0" in zd.files and int(zd["crop_y0"]) != ctx.crop_y0):
            raise SystemExit(f"{f.name} was detected with other tiles or crop_y0: re-detect, or pin them in "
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
