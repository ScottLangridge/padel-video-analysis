"""Stage `tracklets`: court-space tracker -> short, conservative tracklets (break rather than
guess) -> tracklets.npz."""
from __future__ import annotations

import numpy as np

from .appearance import hellinger
from .common import PLAYER_HEIGHT, RATE, Ctx, Geometry, box_iou, fresh, on_court
from .detect import det_chunks, load_detections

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
                if np.hypot(*(xy[a] - xy[b])) < CLOSE_M or box_iou(boxes[a], boxes[b]) > 0.0:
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
                if any(box_iou(tracks[t_id]["box"], boxes[b]) > 0 for b in matched_det):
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
