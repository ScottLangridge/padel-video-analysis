"""Eye check of tracked rallies (docs/BALL.md, Accuracy): contact sheets of crops at random track
samples and at every reported contact.

  .venv/bin/python -m tools.ball.check --rallies r031 [--rec-dir work/<m>/ball/rallies_v2] [--out D]
      -> D/check_<rid>_s.jpg (samples), D/check_<rid>_e.jpg (contacts), default D work/ball_check/v3
"""
from __future__ import annotations

import argparse
import json
import os

import cv2
import numpy as np

from tools.pipeline_path import add_pipeline_to_path

add_pipeline_to_path()   # before the first pipeline import
from artefacts import ROOT  # noqa: E402

import match_cli  # noqa: E402
from ball_cache import BallCache, find_video, load_calibration  # noqa: E402
from ball_camera import Camera  # noqa: E402
from ball_detect import iter_frames  # noqa: E402
from ball_export import _event_conf, flight_events, rally_samples  # noqa: E402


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


def crop_sheet(video: str, items: list, out_path: str, half=90, zoom=2, cols=6, *, fps: float):
    """Contact sheet of crops. items: dicts with t, win (t0, t1) of the candidate window the time
    belongs to, c (centre px), marks [(u, v, bgr)], label. fps: the video's frame rate (the
    rally record's `fps`, or ball_cache.source_fps)."""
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
    """Every reported contact of a rally record: the live contacts with conf/evidence (as exported),
    or for an earlier tracker's record without `inlier_vs` (work/<m>/ball/rallies_v2) its stored
    contacts."""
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
    w, h = cam.size
    ok = np.nonzero((sm["conf"] >= 0.5) & (sm["u"] > 0) & (sm["u"] < w) & (sm["v"] > 0) & (sm["v"] < h))[0]
    rng = np.random.default_rng(seed)
    pick = sorted(rng.choice(ok, min(n, len(ok)), replace=False)) if len(ok) else []
    win = (rec["t0"], rec["t1"])
    items = [dict(t=float(sm["t"][i]), win=win, c=(sm["u"][i], sm["v"][i]), marks=[(sm["u"][i], sm["v"][i], (0, 0, 255))],
                  label=f"S{k} {sm['t'][i]:.2f} c{sm['conf'][i]:.2f}") for k, i in enumerate(pick)]
    ev = []
    for k, c in enumerate(rally_contacts(rec, cam)):
        t = round(c["t"] * rec["fps"]) / rec["fps"]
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
    fps = rec["fps"]
    outs = [crop_sheet(video, items, os.path.join(out_dir, f"check_{rid}_s.jpg"), half=60, zoom=2, cols=6, fps=fps),
            crop_sheet(video, ev, os.path.join(out_dir, f"check_{rid}_e.jpg"), half=50, zoom=2, cols=6, fps=fps)]
    return [o for o in outs if o]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    match_cli.add_match_arg(ap, help="default: the only match (config.default_match)")  # help text as before
    ap.add_argument("--rallies", nargs="*", help="Astra rally ids")
    ap.add_argument("--out", default=os.path.join(ROOT, "work", "ball_check", "v3"))
    ap.add_argument("--rec-dir", help="rally records to check (default work/<match>/ball/rallies)")
    a = ap.parse_args(argv)
    match = match_cli.match_arg(a)
    for rid in a.rallies or []:
        print(*check_rally(match, rid, a.out, rec_dir=a.rec_dir), sep="\n")


if __name__ == "__main__":
    main()
