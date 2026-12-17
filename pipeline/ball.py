#!/usr/bin/env python3
"""Ball tracking (stage `ball`): per-frame candidates -> trusted 3D seed segments -> flights between
Astra hits, each a piecewise 3D ballistic path (floor bounces, glass/fence/net contacts) fitted to
the 2D candidates through the calibrated camera; plus an image-space track for the video overlay.
Method, output format, accuracy: docs/BALL.md.

  1. Candidates, every source frame (ball_detect): symmetric 3-frame difference on the green
     channel, blobs on a 4x4 grid, quality prior; scored by a small CNN (ball_verify).
  2. Seed segments (ball_seeds): 2D tracklets grown and verified as short 3D projectile segments.
  3. Flights (ball_rally, ball_flight): hits (Astra, refined) split a rally; per flight, model
     selection over contact sequences, then a robust quadratic-drag refinement.
  4. Export (ball_export): 25 Hz track group, contact events, flights with outcomes, rally quality;
     the video overlay columns from the image track (ball_image, ball_sync).

Files: ball_cache.py (work/<match>/ball/ layout). Parameters: ball_params.py.

Usage
  python pipeline/ball.py track [--rallies r031 ...] [--workers 6] [--skip-verifier]
  python pipeline/ball.py hits [--rallies ...]
  python pipeline/ball.py export
  python pipeline/ball.py check --rallies r031 ...
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ball_cache import BallCache, find_video, load_calibration  # noqa: E402
from ball_camera import Camera  # noqa: E402
from ball_detect import iter_frames  # noqa: E402
from ball_export import _event_conf, export, flight_events, rally_samples  # noqa: E402
from ball_rally import hits_all, track_all  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def window_frames(video: str, t0: float, t1: float, labels) -> dict:
    """Frames of the window [t0, t1) decoded exactly as the candidate detector decoded them, so a
    frame label (round(t0 * fps) + k, see iter_frames) shows the same image the candidates came
    from. Returns {label: BGR image} for the requested labels."""
    want = set(int(x) for x in labels)
    out = {}
    for fi, img in iter_frames(video, t0, t1):
        if fi in want:
            out[fi] = img.copy()
        if len(out) == len(want):
            break
    return out


def crop_sheet(video: str, items: list, out_path: str, half=90, zoom=2, cols=6, fps=50.0):
    """Contact sheet of crops. items: dicts with t, win (t0, t1) of the candidate window the time
    belongs to, c (centre px), marks [(u, v, bgr)], label."""
    tiles = []
    frames = {}
    for w in sorted(set(it["win"] for it in items)):
        labs = [int(round(it["t"] * fps)) for it in items if it["win"] == w]
        frames[w] = window_frames(video, w[0], w[1], labs)
    for it in items:
        img = frames[it["win"]][int(round(it["t"] * fps))]
        cu = int(np.clip(round(it["c"][0]), 0, img.shape[1] - 1))
        cv_ = int(np.clip(round(it["c"][1]), 0, img.shape[0] - 1))
        pad = cv2.copyMakeBorder(img, half, half, half, half, cv2.BORDER_CONSTANT, value=(40, 40, 40))
        crop = pad[cv_: cv_ + 2 * half, cu: cu + 2 * half].copy()
        crop = cv2.resize(crop, (2 * half * zoom, 2 * half * zoom), interpolation=cv2.INTER_NEAREST)
        for (u, v, col) in it.get("marks", []):
            p = (int((u - cu + half) * zoom), int((v - cv_ + half) * zoom))
            cv2.circle(crop, p, 9 * zoom, col, 1)
        cv2.putText(crop, it["label"], (4, 14), 0, 0.45, (255, 255, 255), 2)
        cv2.putText(crop, it["label"], (4, 14), 0, 0.45, (0, 0, 0), 1)
        tiles.append(crop)
    if not tiles:
        return None
    th, tw = tiles[0].shape[:2]
    rows = (len(tiles) + cols - 1) // cols
    sheet = np.full((rows * th, cols * tw, 3), 255, np.uint8)
    for i, tl in enumerate(tiles):
        r, c = divmod(i, cols)
        sheet[r * th:(r + 1) * th, c * tw:(c + 1) * tw] = tl
    cv2.imwrite(out_path, sheet)
    return out_path


def rally_contacts(rec: dict, cam: Camera) -> list:
    """Every reported contact of a rally record (v3: live contacts with conf/evidence; v2: all)."""
    out = []
    for j, f in enumerate(rec["flights"]):
        if "inlier_vs" in f:
            cs = flight_events(f, rec)[0]
        else:
            cs = [dict(c, conf=_event_conf(f, c["t"], rec["fps"]), evidence=None) for c in f["contacts"]]
        for c in cs:
            out.append(dict(c, flight=j))
    return out


def check_rally(match: str, rid: str, out_dir: str, n=12, seed=0, rec_dir=None) -> list:
    """Eye check of one tracked rally (docs/BALL.md, Accuracy): check_<rid>_s.jpg, crops at n random
    25 Hz samples with conf >= 0.5 (red ring: the track); check_<rid>_e.jpg, a 3-frame strip
    (t - 0.06, t, t + 0.06 s) at every reported contact, labelled kind, conf and evidence. A JSON
    key lists the items in order."""
    cam = Camera(load_calibration(match))
    with open(os.path.join(rec_dir or BallCache(match).rallies_dir, f"{rid}.json")) as fh:
        rec = json.load(fh)
    sm = rally_samples(rec, cam)
    ok = np.nonzero((sm["conf"] >= 0.5) & (sm["u"] > 0) & (sm["u"] < 1920) & (sm["v"] > 0) & (sm["v"] < 1080))[0]
    rng = np.random.default_rng(seed)
    pick = sorted(rng.choice(ok, min(n, len(ok)), replace=False)) if len(ok) else []
    win = (rec["t0"], rec["t1"])
    items = [dict(t=float(sm["t"][i]), win=win, c=(sm["u"][i], sm["v"][i]), marks=[(sm["u"][i], sm["v"][i], (0, 0, 255))],
                  label=f"S{k} {sm['t'][i]:.2f} c{sm['conf'][i]:.2f}") for k, i in enumerate(pick)]
    ev = []
    for k, c in enumerate(rally_contacts(rec, cam)):
        t = round(c["t"] * 50) / 50
        uv = cam.project(np.array(c["pos"])[None])[0]
        if not (win[0] + 0.1 <= t < win[1] - 0.1):
            continue
        lab = f"E{k} {c['t']:.2f} {c['kind']}{' in' if c.get('in') else ''} c{c['conf']:.2f}"
        if c.get("evidence") is not None:
            lab += f" e{c['evidence']:.0f}"
        for d in (-0.06, 0.0, 0.06):
            ev.append(dict(t=t + d, win=win, c=uv, marks=[(uv[0], uv[1], (0, 255, 255))],
                           label=lab if d == 0 else f"{d:+.2f}"))
    os.makedirs(out_dir, exist_ok=True)
    video = find_video(match)
    outs = [crop_sheet(video, items, os.path.join(out_dir, f"check_{rid}_s.jpg"), half=60, zoom=2, cols=6),
            crop_sheet(video, ev, os.path.join(out_dir, f"check_{rid}_e.jpg"), half=50, zoom=2, cols=6)]
    return [o for o in outs if o]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["track", "hits", "export", "check"])
    ap.add_argument("--match", default="court7_2026-12-16")
    ap.add_argument("--rallies", nargs="*", help="Astra rally ids (default: all)")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--skip-verifier", action="store_true",
                    help="track without computing missing CNN scores (faster, physics-only fallback)")
    ap.add_argument("--out", default=os.path.join(ROOT, "work", "ball_check", "v3"))
    ap.add_argument("--rec-dir", help="rally records to check (default work/<match>/ball/rallies)")
    a = ap.parse_args(argv)
    if a.cmd == "track":
        track_all(a.match, a.workers, a.rallies, verify=not a.skip_verifier)
    elif a.cmd == "hits":
        hits_all(a.match, a.workers, a.rallies)
    elif a.cmd == "export":
        print(export(a.match))
    else:
        for rid in a.rallies or []:
            print(*check_rally(a.match, rid, a.out, rec_dir=a.rec_dir), sep="\n")


if __name__ == "__main__":
    main()
