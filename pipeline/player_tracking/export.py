"""Stage `export`: dense 5 Hz series per player (+ interpolation of gaps <= 1 s, hidden feet
re-estimated from the box top), line-ups, changeovers and metrics -> work/<m>/players.json."""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import time

import numpy as np

import jsonio
from court import net_tape_height
from schema import COURT

from .appearance import REG_DIM
from .common import COURT_MARGIN, DET_CONF, MODEL, RATE, ROOT, Ctx, Geometry, fresh
from .identify import ASSIGN_MAX, MERGE_MAX, SEED_S
from .naming import colour_name, lab_hex, name_players, near_or_far
from .tracklets import CLOSE_M, GATE_M

INTERP_MAX = int(1.0 * RATE)  # interpolate gaps of at most this many samples
SMOOTH = 3                    # centred moving-average window (samples) on court x, y; 1 = off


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
    """Image row of the net tape at image column u (raw px); the tape sags from the posts to the
    centre (court.net_tape_height)."""
    xs = np.linspace(-6, 6, 121)
    tape = geo.project(np.c_[xs, np.zeros_like(xs), net_tape_height(xs)])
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
            est[:, 1] = np.clip(est[:, 1], -COURT["half_length"] - 0.2, edge[hidden, 1])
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
    det, tid = z["det"], z["tid"]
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
    jsonio.write_json(ctx.out, out, indent=None, separators=(",", ":"))
    print(f"export: {ctx.out} ({ctx.out.stat().st_size / 1e6:.1f} MB)")
    print(json.dumps(metrics, indent=1))


def code_version() -> str:
    """git HEAD of the repo, with '+dirty' when the player tracking code (pipeline/players.py,
    pipeline/player_tracking/, pipeline/model.py) has uncommitted changes."""
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "pipeline/players.py", "pipeline/player_tracking",
                                "pipeline/model.py"],
                               cwd=ROOT, capture_output=True, text=True).stdout.strip()
        return head + ("+dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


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
