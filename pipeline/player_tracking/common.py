"""Shared parts of the player tracking stages: constants, the per-match context, the calibrated
geometry, the detection tiles and cache freshness."""
from __future__ import annotations

import json
import math
import sys
from functools import cached_property
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from artefacts import ROOT  # noqa: E402  (the repo root, one definition)
import config as C  # noqa: E402  per-match config (data/<m>/match_config.json)
import artefacts  # noqa: E402
import media  # noqa: E402  ffmpeg / ffprobe
import model as M  # noqa: E402  canonical projection API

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
        self.work = artefacts.work_dir(match)
        self.dir = self.work / "players"
        self.det_dir = self.dir / "det"
        self.app_dir = self.dir / "app"
        self.check_dir = self.dir / "check"
        for d in (self.dir, self.det_dir, self.app_dir, self.check_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.cal_path = artefacts.artefact(match, "calibration")
        self.cal = json.loads(self.cal_path.read_text())
        self.video = C.video(match) or ROOT / self.cal["ext"]["provenance"]["video"]
        self.size = tuple(self.cal["image_size"])
        self.out = artefacts.artefact(match, "players")
        det_cfg = C.load(match).get("detect") or {}
        derived = derive_tiles(self.cal)
        self.tiles = [tuple(t) for t in det_cfg["tiles"]] if det_cfg.get("tiles") else derived["tiles"]
        self.crop_y0 = int(det_cfg.get("crop_y0", derived["crop_y0"]))
        self.tiles_derived = derived

    @cached_property
    def duration(self) -> float:
        """Source video duration (s); probed on first use (the check stage does not need it)."""
        return media.probe_duration(self.video)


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
    crop_y0 is the first row either tile needs, rounded down to even: ffmpeg's crop of a yuv420
    source snaps an odd offset, and the frame readers would then read one row too many per frame."""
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
    return {"tiles": tiles, "crop_y0": min(fy0, ny0) // 2 * 2}


def on_court(xy: np.ndarray, margin: float = COURT_MARGIN) -> np.ndarray:
    return (np.abs(xy[:, 0]) <= 5 + margin) & (np.abs(xy[:, 1]) <= 10 + margin)


def box_iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter + 1e-9)


def box_containment(a, b):
    """Fraction of the smaller box inside the other."""
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return ix * iy / (small + 1e-9)


def fresh(out: Path, inputs: list) -> bool:
    """True when out exists and is newer than every input (PLAN principle 1: cached stages)."""
    if not out.exists():
        return False
    newest = max((p.stat().st_mtime for p in inputs if p.exists()), default=0)
    return out.stat().st_mtime >= newest
