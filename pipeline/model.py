#!/usr/bin/env python3
"""Canonical match data model (padel-match/3). The spec is docs/SCHEMA.md.

Stdlib only, so it runs with any python3 (venv or system).

Contents
  * Constants: COURT geometry, ZONES, enums
  * Dataclasses mirroring the schema: Match, Player, Rally, Shot, Event, Segment, ...
    Unknown JSON keys are preserved in each record's `ext_unknown` and written back on save.
  * load_match / save_match   (match.json + tracks.json sidecar)
  * apply_overrides           (overrides.json merge, identical rules to web/js/model.js)
  * validate                  (lightweight structural + consistency checks)
  * normalise                 (derived fields both loaders agree on: event.rally_id, serve attempts,
                               rally summaries; identical rules to web/js/model.js)
  * Geometry: the canonical lens-aware projection (court_from_px, px_from_court, px_from_court3d,
    court_from_px_at_height); web/js/geometry.js is its port

CLI
  python3 pipeline/model.py validate data/synthetic/match.json [--overrides]
"""

from __future__ import annotations

import copy
import dataclasses
import json
import math
import os
import sys
from dataclasses import dataclass, field
from typing import Any, Optional

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import score  # noqa: E402  (the score tally that follows corrected winners; standard library only)

SCHEMA = "padel-match/3"
OLD_SCHEMAS = ("padel-match/1", "padel-match/2")     # upgrade() converts these
TRACKS_SCHEMA = "padel-tracks/1"
OVERRIDES_SCHEMA = "padel-overrides/1"

# ---------------------------------------------------------------------------
# Constants (keep in sync with web/js/config.js)
# ---------------------------------------------------------------------------

COURT = {
    "width": 10.0,            # x: -5 .. +5
    "length": 20.0,           # y: -10 .. +10
    "half_width": 5.0,
    "half_length": 10.0,
    "service_line": 6.95,     # |y| of the service lines
    "net_height_centre": 0.88,
    "net_height_post": 0.92,
    "back_glass_height": 3.0,
    "side_glass_tall": (8.0, 10.0),   # |y| range of 3 m high side glass
    "side_glass_low": (6.0, 8.0),     # |y| range of 2 m high side glass
    "mesh_height": 4.0,
}

# Depth zones by distance from the net d = |y| (metres). Upper bounds, ascending.
ZONES = [("net", 4.5), ("mid", 7.0), ("back", math.inf)]   # |y| upper bounds; rationale in web/js/config.js ZONES

TEAMS = ("A", "B")
SIDES = ("near", "far")
SOURCES = ("astra", "cv", "audio", "fused", "manual", "synthetic")
END_REASONS = ("winner", "error", "out_left", "out_right", "out_back", "net",
               "double_fault", "let", "unknown")
SHOT_TYPES = ("serve", "forehand", "backhand", "volley", "smash", "bandeja",
              "vibora", "lob", "other", "unknown")
# Rally shots: in | winner | net | out_*. Serves: in | winner (ace) | fault | let.
SHOT_OUTCOMES = ("in", "out_left", "out_right", "out_back", "net", "winner", "fault", "let", "unknown")
ERROR_OUTCOMES = ("out_left", "out_right", "out_back", "net")
FAULT_REASONS = ("net", "long", "wrong_box", "wall_first", "mesh", "foot_fault", "other", "unknown")
SUMMARY_FIELDS = ("serve_t", "server", "serving_team", "last_hitter")
# Hand-checked results (SCHEMA.md §5): fields only a person sets, through overrides.json.
ERROR_TYPES = ("forced", "unforced")
POINT_LABELS = ("0", "15", "30", "40", "AD")
EVENT_TYPES = ("hit", "bounce", "wall", "net", "out")       # stored types
WALLS = ("back_glass", "side_glass", "side_mesh", "unknown")
SEGMENT_KINDS = ("warmup", "play", "dead", "changeover", "break", "unknown")
# Session phases (SCHEMA.md §3.3): only rallies in a "match" phase (or without a phase) are points.
PHASE_KINDS = ("warmup", "match", "practice")

Vec2 = list  # [x, y]


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------
# Each record dataclass has:
#   ext          dict  - the schema's explicit extension slot ("ext" in JSON)
#   ext_unknown  dict  - any other JSON keys we don't model; preserved on save
# Optional[...] fields default to None and are written as null.

class _Record:
    """Mixin: generic dict <-> dataclass conversion that keeps unknown keys."""

    # nested record fields: name -> (class, is_list)
    _nested: dict = {}

    @classmethod
    def from_dict(cls, d: dict):
        d = dict(d or {})
        kwargs, known = {}, set()
        for f in dataclasses.fields(cls):
            if f.name == "ext_unknown":
                continue
            known.add(f.name)
            if f.name not in d:
                continue
            v = d[f.name]
            sub = cls._nested.get(f.name)
            if sub and v is not None:
                sub_cls, is_list = sub
                v = [sub_cls.from_dict(x) for x in v] if is_list else sub_cls.from_dict(v)
            kwargs[f.name] = v
        obj = cls(**kwargs)
        obj.ext_unknown = {k: v for k, v in d.items() if k not in known}
        return obj

    def to_dict(self) -> dict:
        out = {}
        for f in dataclasses.fields(self):
            if f.name == "ext_unknown":
                continue
            v = getattr(self, f.name)
            if isinstance(v, _Record):
                v = v.to_dict()
            elif isinstance(v, list) and v and isinstance(v[0], _Record):
                v = [x.to_dict() for x in v]
            out[f.name] = v
        out.update(getattr(self, "ext_unknown", {}) or {})
        return out


@dataclass
class VideoFile(_Record):
    path: str = ""
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    duration: Optional[float] = None
    ext_unknown: dict = field(default_factory=dict, repr=False)


@dataclass
class Video(_Record):
    source: VideoFile = field(default_factory=VideoFile)
    proxy: Optional[VideoFile] = None
    warmup_end: Optional[float] = None
    ext_unknown: dict = field(default_factory=dict, repr=False)
    _nested = {"source": (VideoFile, False), "proxy": (VideoFile, False)}


@dataclass
class Calibration(_Record):
    image_size: list = field(default_factory=lambda: [1920, 1080])
    H_px_to_court: Optional[list] = None
    H_court_to_px: Optional[list] = None
    keypoints: list = field(default_factory=list)   # [{name, px, court}]
    reprojection_error_px: Optional[float] = None
    distortion: Optional[dict] = None    # lens model: {model, K, dist, fold_radius, H_undistorted_px_to_court, ...}
    camera: Optional[dict] = None        # 3D pose: {rvec, tvec} (uses distortion.K)
    source: Optional[str] = None
    confidence: Optional[float] = None
    ext_unknown: dict = field(default_factory=dict, repr=False)


@dataclass
class Player(_Record):
    id: str = ""
    team: str = "A"
    name: str = ""
    colour: str = "#888888"
    appearance: str = ""
    handedness: Optional[str] = None
    ext: dict = field(default_factory=dict)
    ext_unknown: dict = field(default_factory=dict, repr=False)


@dataclass
class Rally(_Record):
    id: str = ""
    index: int = 0
    start_t: Optional[float] = None          # required; None only so validate can flag it
    end_t: Optional[float] = None
    serve_t: Optional[float] = None          # summary (derivable from shots)
    server: Optional[str] = None             # summary
    serving_team: Optional[str] = None       # summary
    sides: Optional[dict] = None             # {"A": "near"|"far", "B": ...}; None = unknown
    teams: Optional[dict] = None             # line-up {"A": [pid, pid], "B": [...]}; None = players[].team
    phase: Optional[str] = None              # "match" | "practice" | "warmup"; None = match (SCHEMA.md §3.3)
    winner_team: Optional[str] = None
    end_reason: str = "unknown"
    last_hitter: Optional[str] = None        # summary
    score_before: Optional[dict] = None
    confidence: Optional[float] = None
    source: Optional[str] = None
    prov: dict = field(default_factory=dict)
    ext: dict = field(default_factory=dict)
    ext_unknown: dict = field(default_factory=dict, repr=False)


@dataclass
class Shot(_Record):
    """Semantic grouping over events. Hitter/time/positions live on events."""
    id: str = ""
    rally_id: str = ""
    index: int = 0
    type: str = "unknown"
    outcome: str = "unknown"
    attempt: Optional[int] = None            # serves only: 1 or 2 (a let serve keeps its attempt)
    fault_reason: Optional[str] = None       # serves with outcome "fault" only
    confidence: Optional[float] = None
    source: Optional[str] = None
    prov: dict = field(default_factory=dict)
    ext: dict = field(default_factory=dict)
    ext_unknown: dict = field(default_factory=dict, repr=False)


@dataclass
class Event(_Record):
    id: str = ""
    type: str = "hit"
    t: float = 0.0
    px: Optional[list] = None        # [x, y] source pixels
    court: Optional[list] = None     # [x, y] metres
    z: Optional[float] = None
    rally_id: Optional[str] = None
    shot_id: Optional[str] = None
    player: Optional[str] = None     # hit only
    # `in` is a Python keyword, so the attribute is `in_` and the JSON key is "in".
    in_: Optional[bool] = None       # bounce only
    wall: Optional[str] = None       # wall only
    pre_serve: Optional[bool] = None  # bounce only: the server's bounce before an underhand serve
    confidence: Optional[float] = None
    source: Optional[str] = None
    prov: dict = field(default_factory=dict)
    ext: dict = field(default_factory=dict)
    ext_unknown: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, d):
        d = dict(d or {})
        if "in" in d:
            d["in_"] = d.pop("in")
        return super().from_dict(d)

    def to_dict(self):
        out = super().to_dict()
        out["in"] = out.pop("in_")
        return out


@dataclass
class Segment(_Record):
    t0: float = 0.0
    t1: float = 0.0
    kind: str = "unknown"
    rally_id: Optional[str] = None
    ext_unknown: dict = field(default_factory=dict, repr=False)


@dataclass
class Match(_Record):
    schema: str = SCHEMA
    id: str = ""
    title: str = ""
    recorded_at: Optional[str] = None
    recorded_end: Optional[str] = None
    format: Optional[dict] = None    # scoring rules: golden_point, golden_point_by_set, sets, final_set
    phases: Optional[list] = None    # [{kind, t0, t1, ...}] session phases (SCHEMA.md §3.3); None = all match
    video: Video = field(default_factory=Video)
    calibration: Optional[Calibration] = None
    teams: dict = field(default_factory=lambda: {"A": {"name": "Team A"}, "B": {"name": "Team B"}})
    players: list = field(default_factory=list)
    rallies: list = field(default_factory=list)
    shots: list = field(default_factory=list)
    events: list = field(default_factory=list)
    segments: list = field(default_factory=list)
    # Track groups (dict as in tracks.json "groups"), kept as plain dicts: they are
    # big columnar arrays and don't benefit from dataclasses. See TrackGroup helpers.
    tracks: Optional[dict] = None
    sidecars: dict = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)
    ext: dict = field(default_factory=dict)
    ext_unknown: dict = field(default_factory=dict, repr=False)
    _nested = {
        "video": (Video, False), "calibration": (Calibration, False),
        "players": (Player, True), "rallies": (Rally, True), "shots": (Shot, True),
        "events": (Event, True), "segments": (Segment, True),
    }

    # -- convenience accessors (not serialised) --
    @property
    def duration(self) -> Optional[float]:
        return self.video.source.duration

    def player(self, pid: str) -> Optional[Player]:
        return next((p for p in self.players if p.id == pid), None)

    def shots_of(self, rally_id: str) -> list:
        return sorted((s for s in self.shots if s.rally_id == rally_id), key=lambda s: s.index)

    def events_of_shot(self, shot_id: str) -> list:
        return sorted((e for e in self.events if e.shot_id == shot_id), key=lambda e: e.t)

    def hit_of(self, shot_id: str) -> Optional[Event]:
        return next((e for e in self.events_of_shot(shot_id) if e.type == "hit"), None)


def default_players() -> list:
    """The 4 default players: P1/P2 team A (near at start), P3/P4 team B."""
    colours = ["#e6553a", "#f2a93b", "#3a8fe6", "#46c2a5"]
    return [Player(id=f"P{i}", team="A" if i <= 2 else "B", name=f"Player {i}",
                   colour=colours[i - 1]) for i in range(1, 5)]


# ---------------------------------------------------------------------------
# Tracks: columnar, fixed-rate spans of quantised integers (SCHEMA.md §10)
# ---------------------------------------------------------------------------

def make_track_group(rate_hz: float, columns: dict, source: str = "cv") -> dict:
    """columns: {name: {"unit": "m", "scale": 0.01}}"""
    return {"rate_hz": rate_hz, "columns": columns, "spans": [], "source": source}


def add_track_span(group: dict, t0: float, data: dict) -> None:
    """Append a span. data: {entity: {column: [float|None, ...]}} in real units.

    Values are quantised with each column's scale. All columns must have equal length.
    """
    n = None
    q = {}
    for ent, cols in data.items():
        q[ent] = {}
        for name, vals in cols.items():
            scale = group["columns"][name]["scale"]
            if n is None:
                n = len(vals)
            elif len(vals) != n:
                raise ValueError(f"span column {ent}.{name} has {len(vals)} samples, expected {n}")
            q[ent][name] = [None if (v is None or (isinstance(v, float) and math.isnan(v)))
                            else int(round(v / scale)) for v in vals]
    group["spans"].append({"t0": round(t0, 3), "n": n or 0, "data": q})


def track_sample(group: dict, entity: str, t: float) -> Optional[dict]:
    """Nearest-sample lookup: {column: value} at time t, or None outside spans."""
    rate = group["rate_hz"]
    for sp in group["spans"]:
        i = int(round((t - sp["t0"]) * rate))
        if 0 <= i < sp["n"] and entity in sp["data"]:
            out = {}
            for name, arr in sp["data"][entity].items():
                v = arr[i]
                out[name] = None if v is None else v * group["columns"][name]["scale"]
            return out
    return None


# ---------------------------------------------------------------------------
# Geometry (SCHEMA.md §3.2). The ONE Python implementation of the projection; web/js/geometry.js
# is its port and tests/geometry checks the two agree. pipeline/calibrate.py imports these.
#
# The lens functions use only arithmetic and comparisons, so they work elementwise on numpy
# arrays as well as on floats (calibrate.py passes arrays; the rest of the pipeline floats).
# ---------------------------------------------------------------------------

UNDISTORT_ITERS = 20       # Newton steps; converges to < 1e-12 px well inside the fold radius


def mat3_inv(m: list) -> list:
    """Inverse of a 3x3 matrix (row-major nested lists)."""
    (a, b, c), (d, e, f), (g, h, i) = m
    A, B, C = e * i - f * h, -(d * i - f * g), d * h - e * g
    det = a * A + b * B + c * C
    if abs(det) < 1e-12:
        raise ValueError("singular homography")
    inv = [[A, -(b * i - c * h), b * f - c * e],
           [B, a * i - c * g, -(a * f - c * d)],
           [C, -(a * h - b * g), a * e - b * d]]
    return [[v / det for v in row] for row in inv]


def apply_h(H: list, x, y) -> tuple:
    u = H[0][0] * x + H[0][1] * y + H[0][2]
    v = H[1][0] * x + H[1][1] * y + H[1][2]
    w = H[2][0] * x + H[2][1] * y + H[2][2]
    return (u / w, v / w)


def homography_from_points(src: list, dst: list) -> list:
    """DLT homography mapping 4+ src points [x,y] to dst points (least squares if >4).

    Solves the normal equations of the 8-unknown linear system with h33 = 1.
    """
    rows, rhs = [], []
    for (x, y), (u, v) in zip(src, dst):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); rhs.append(u)
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y]); rhs.append(v)
    # normal equations: (A^T A) h = A^T b
    n = 8
    ata = [[sum(r[i] * r[j] for r in rows) for j in range(n)] for i in range(n)]
    atb = [sum(r[i] * b for r, b in zip(rows, rhs)) for i in range(n)]
    # Gaussian elimination with partial pivoting
    M = [ata[i] + [atb[i]] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        M[col], M[piv] = M[piv], M[col]
        for r in range(n):
            if r != col:
                f = M[r][col] / M[col][col]
                M[r] = [a - f * b for a, b in zip(M[r], M[col])]
    h = [M[i][n] / M[i][i] for i in range(n)] + [1.0]
    return [h[0:3], h[3:6], h[6:9]]


# -- lens: OpenCV's 5-coefficient model [k1, k2, p1, p2, k3] on normalised coordinates --

def _pick(cond, a, b):
    """a where cond else b, for floats or numpy arrays (no numpy import needed)."""
    if isinstance(cond, bool):
        return a if cond else b
    c = cond * 1.0
    return c * a + (1 - c) * b


def lens_fold_radius(dist) -> float:
    """Normalised radius where the radial polynomial stops being monotone (d r_d / d r < 0.2),
    capped at 5. Beyond 0.95 of it the model is meaningless, so points there are left as they are."""
    k1, k2, k3 = dist[0], dist[1], dist[4]
    for i in range(2001):
        r = 5.0 * i / 2000
        if 1 + 3 * k1 * r ** 2 + 5 * k2 * r ** 4 + 7 * k3 * r ** 6 < 0.2:
            return r
    return 5.0


def distort_normalised(x, y, dist, fold_radius=None):
    """Ideal normalised image coordinates -> distorted normalised coordinates."""
    k1, k2, p1, p2, k3 = (list(dist) + [0.0] * 5)[:5]
    r2 = x * x + y * y
    rad = 1 + r2 * (k1 + r2 * (k2 + r2 * k3))
    xd = x * rad + 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
    yd = y * rad + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y
    lim = 0.95 * (fold_radius if fold_radius is not None else lens_fold_radius(dist))
    ok = r2 < lim * lim
    return _pick(ok, xd, x), _pick(ok, yd, y)


def undistort_normalised(xd, yd, dist, fold_radius=None):
    """Distorted normalised coordinates -> ideal ones (Newton's method on distort_normalised)."""
    k1, k2, p1, p2, k3 = (list(dist) + [0.0] * 5)[:5]
    fr = fold_radius if fold_radius is not None else lens_fold_radius(dist)
    x, y = xd, yd
    for _ in range(UNDISTORT_ITERS):
        r2 = x * x + y * y
        rad = 1 + r2 * (k1 + r2 * (k2 + r2 * k3))
        drad = k1 + r2 * (2 * k2 + 3 * k3 * r2)            # d rad / d r2
        fx = x * rad + 2 * p1 * x * y + p2 * (r2 + 2 * x * x) - xd
        fy = y * rad + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y - yd
        a = rad + 2 * x * x * drad + 2 * p1 * y + 6 * p2 * x
        b = 2 * x * y * drad + 2 * p1 * x + 2 * p2 * y
        d = rad + 2 * y * y * drad + 6 * p1 * y + 2 * p2 * x
        det = a * d - b * b
        x, y = x - (d * fx - b * fy) / det, y - (a * fy - b * fx) / det
    lim = 0.95 * fr
    ok = x * x + y * y < lim * lim       # outside: distort_normalised is the identity there
    return _pick(ok, x, xd), _pick(ok, y, yd)


def distort_px(u, v, K, dist, fold_radius=None) -> tuple:
    """Ideal (undistorted) pinhole px -> raw image px."""
    fx, fy, cx, cy = K[0][0], K[1][1], K[0][2], K[1][2]
    x, y = distort_normalised((u - cx) / fx, (v - cy) / fy, dist, fold_radius)
    return (x * fx + cx, y * fy + cy)


def undistort_px(u, v, K, dist, fold_radius=None) -> tuple:
    """Raw image px -> ideal (undistorted) pinhole px with the same K."""
    fx, fy, cx, cy = K[0][0], K[1][1], K[0][2], K[1][2]
    x, y = undistort_normalised((u - cx) / fx, (v - cy) / fy, dist, fold_radius)
    return (x * fx + cx, y * fy + cy)


def rodrigues(rvec) -> list:
    """Rotation vector -> 3x3 rotation matrix (as cv2.Rodrigues)."""
    rx, ry, rz = rvec
    th = math.sqrt(rx * rx + ry * ry + rz * rz)
    if th < 1e-12:
        return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    kx, ky, kz = rx / th, ry / th, rz / th
    c, s, C = math.cos(th), math.sin(th), 1 - math.cos(th)
    return [[c + kx * kx * C, kx * ky * C - kz * s, kx * kz * C + ky * s],
            [ky * kx * C + kz * s, c + ky * ky * C, ky * kz * C - kx * s],
            [kz * kx * C - ky * s, kz * ky * C + kx * s, c + kz * kz * C]]


# -- calibration-level helpers: the canonical px <-> court API --

def _cal(cal) -> dict:
    return cal if isinstance(cal, dict) else cal.to_dict()


def _scale_px(px, from_size, to_size):
    if not from_size or list(from_size) == list(to_size):
        return (px[0], px[1])
    return (px[0] * to_size[0] / from_size[0], px[1] * to_size[1] / from_size[1])


def _lens(c: dict):
    d = c.get("distortion")
    return d if d and d.get("K") and d.get("dist") else None


def court_from_px(cal: Calibration | dict, px, image_size=None) -> tuple:
    """Image pixel [u, v] -> court [x, y] metres on the ground plane (lens-aware).

    image_size: size of the image `px` refers to, if not the calibration's.
    """
    c = _cal(cal)
    u, v = _scale_px(px, image_size, c["image_size"])
    lens = _lens(c)
    if not lens:
        return apply_h(c["H_px_to_court"], u, v)
    u, v = undistort_px(u, v, lens["K"], lens["dist"], lens.get("fold_radius"))
    return apply_h(lens["H_undistorted_px_to_court"], u, v)


def px_from_court(cal: Calibration | dict, court, image_size=None) -> tuple:
    """Court [x, y] metres (ground plane) -> image pixel [u, v] (lens-aware)."""
    c = _cal(cal)
    lens = _lens(c)
    if not lens:
        u, v = apply_h(c["H_court_to_px"], court[0], court[1])
    else:
        u, v = apply_h(lens["H_court_to_undistorted_px"], court[0], court[1])
        u, v = distort_px(u, v, lens["K"], lens["dist"], lens.get("fold_radius"))
    return _scale_px((u, v), c["image_size"], image_size) if image_size else (u, v)


def px_from_court3d(cal: Calibration | dict, xyz, image_size=None) -> Optional[tuple]:
    """Court [x, y, z] metres (z up) -> image pixel [u, v] through the 3D camera and the lens.

    None if the calibration has no camera or the point is behind the camera. Without a camera
    a point on the ground (z = 0) falls back to px_from_court.
    """
    c = _cal(cal)
    cam, lens = c.get("camera"), _lens(c)
    if not (cam and lens):
        return px_from_court(c, xyz[:2], image_size) if (len(xyz) < 3 or not xyz[2]) else None
    R, t = rodrigues(cam["rvec"]), cam["tvec"]
    X = [R[i][0] * xyz[0] + R[i][1] * xyz[1] + R[i][2] * xyz[2] + t[i] for i in range(3)]
    if X[2] <= 1e-9:
        return None
    K = lens["K"]
    x, y = distort_normalised(X[0] / X[2], X[1] / X[2], lens["dist"], lens.get("fold_radius"))
    u, v = x * K[0][0] + K[0][2], y * K[1][1] + K[1][2]
    return _scale_px((u, v), c["image_size"], image_size) if image_size else (u, v)


def court_from_px_at_height(cal: Calibration | dict, px, z: float, image_size=None) -> Optional[tuple]:
    """Image pixel [u, v] -> court [x, y] where the viewing ray meets the plane at height z (metres).

    Needs calibration.camera; without it only z = 0 works (court_from_px). None if the ray does not
    reach the plane in front of the camera.
    """
    c = _cal(cal)
    cam, lens = c.get("camera"), _lens(c)
    if not (cam and lens):
        return court_from_px(c, px, image_size) if not z else None
    u, v = _scale_px(px, image_size, c["image_size"])
    K = lens["K"]
    x, y = undistort_normalised((u - K[0][2]) / K[0][0], (v - K[1][2]) / K[1][1],
                                lens["dist"], lens.get("fold_radius"))
    R, t = rodrigues(cam["rvec"]), cam["tvec"]
    ray = [R[0][i] * x + R[1][i] * y + R[2][i] for i in range(3)]          # R^T [x, y, 1]
    C = [-(R[0][i] * t[0] + R[1][i] * t[1] + R[2][i] * t[2]) for i in range(3)]   # -R^T t
    if abs(ray[2]) < 1e-12:
        return None
    s = (z - C[2]) / ray[2]
    if s <= 0:
        return None
    return (C[0] + s * ray[0], C[1] + s * ray[1])


def depth_zone(y: float, zones=ZONES) -> str:
    """'net' | 'mid' | 'back' from distance to the net |y|."""
    d = abs(y)
    for name, upper in zones:
        if d < upper:
            return name
    return zones[-1][0]


def court_half(y: float) -> str:
    return "near" if y < 0 else "far"


def hitter_left_right(x: float, hitter_side: str) -> str:
    """'left' | 'right' of a court x as seen by a hitter on `hitter_side`, facing the opponent.
    A near-side hitter's left is -x; a far-side hitter's left is +x."""
    return "left" if (x < 0) == (hitter_side == "near") else "right"


def out_side(x_wall: float, hitter_side: str) -> str:
    """Error outcome for a ball whose first contact after the net was a side wall at court x."""
    return "out_" + hitter_left_right(x_wall, hitter_side)


# ---------------------------------------------------------------------------
# Overrides (SCHEMA.md §12). Works on plain dicts, before dataclass conversion.
# web/js/model.js applyOverrides implements the same steps; tests/model checks they agree.
# ---------------------------------------------------------------------------

_COLLECTIONS = ("players", "rallies", "shots", "events", "segments")

# A patch for an id that matches no record creates one only if it has these keys.
REQUIRED_TO_CREATE = {
    "players": ("team",),
    "rallies": ("start_t", "end_t"),
    "shots": ("rally_id",),
    "events": ("type", "t"),
    "segments": ("t0", "t1", "kind"),
}


def num_key(t: float) -> str:
    """A time as an override key: the shortest decimal that round-trips, without a trailing ".0".
    Same string as JS String(Number(t)) for any time a match can hold (0 or >= 1e-4 s, < 1e16 s)."""
    s = repr(float(t))
    return s[:-2] if s.endswith(".0") else s


def segment_key(seg: dict) -> str:
    """Override key of a segment: its rally_id for play segments, else its t0 (num_key)."""
    return seg["rally_id"] if seg.get("rally_id") else num_key(seg["t0"])


def _merge_patch(target: Any, patch: Any) -> Any:
    """RFC 7386 JSON merge patch; keys starting with '_' are annotations and skipped."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    if not isinstance(target, dict):
        target = {}
    for k, v in patch.items():
        if k.startswith("_"):
            continue
        if v is None:
            target.pop(k, None)
        else:
            target[k] = _merge_patch(target.get(k), v)
    return target


def apply_overrides(match: dict, overrides: dict, warnings: Optional[list] = None) -> dict:
    """Return a new match dict with an overrides layer applied (input untouched).

    Problems (a malformed layer, ids that match nothing, incomplete new records) never raise:
    the offending part is skipped and a message is appended to `warnings` if given.
    Track arrays are shared with the input, not copied (overrides never touch them).
    """
    warn = (warnings.append if warnings is not None else (lambda msg: None))
    m = {k: v for k, v in match.items() if k != "tracks"}
    m = copy.deepcopy(m)
    m["tracks"] = match.get("tracks")
    if not overrides:
        return m
    if not isinstance(overrides, dict):
        warn("overrides: layer is not a JSON object; ignored")
        return m
    manual = {"source": "manual", "confidence": 1.0}

    def patches_of(coll):
        p = overrides.get(coll)
        if p is None:
            return {}
        if not isinstance(p, dict):
            warn(f"overrides: {coll} must be an object keyed by id; ignored")
            return {}
        out = {}
        for k, v in p.items():
            if v is not None and not isinstance(v, dict):
                warn(f"overrides: {coll}.{k} must be an object or null; ignored")
                continue
            out[k] = v
        return out

    layers = {c: patches_of(c) for c in _COLLECTIONS}

    # Shot sugar: shots.<id>.player -> the shot's hit event.
    for sid, patch in list(layers["shots"].items()):
        if isinstance(patch, dict) and "player" in patch:
            patch = dict(patch)
            pid = patch.pop("player")
            layers["shots"][sid] = patch
            hit = next((e for e in m.get("events", [])
                        if e.get("shot_id") == sid and e.get("type") == "hit"), None)
            if hit:
                ep = dict(layers["events"].get(hit["id"]) or {})
                ep["player"] = pid
                layers["events"][hit["id"]] = ep
            else:
                warn(f"overrides: shots.{sid}.player: the shot has no hit event; ignored")

    deleted = {"rallies": set(), "shots": set()}
    for coll in _COLLECTIONS:
        key = segment_key if coll == "segments" else (lambda r: r["id"])
        recs = {key(r): r for r in m.get(coll, [])}
        for rid, patch in layers[coll].items():
            if patch is None:
                if rid in recs:
                    del recs[rid]
                    if coll in deleted:
                        deleted[coll].add(rid)
                else:
                    warn(f"overrides: {coll}.{rid} (delete) matches no record")
                continue
            if rid in recs:
                rec = _merge_patch(recs[rid], patch)
            else:
                missing = [k for k in REQUIRED_TO_CREATE[coll] if patch.get(k) is None]
                if missing:
                    warn(f"overrides: {coll}.{rid} matches no record and lacks {', '.join(missing)} "
                         f"to create one; skipped")
                    continue
                rec = _merge_patch({} if coll == "segments" else {"id": rid}, patch)
            if coll != "segments":
                prov = rec.get("prov") or {}
                for k in patch:
                    if not k.startswith("_") and k not in ("prov", "id"):
                        prov[k] = dict(manual)
                rec["prov"] = prov
            recs[rid] = rec
        m[coll] = list(recs.values())

    # Cascading deletes.
    if deleted["rallies"]:
        gone = {s["id"] for s in m["shots"] if s.get("rally_id") in deleted["rallies"]}
        deleted["shots"] |= gone
        m["shots"] = [s for s in m["shots"] if s["id"] not in gone]
        m["events"] = [e for e in m["events"] if e.get("rally_id") not in deleted["rallies"]]
        for seg in m["segments"]:          # its play window becomes dead time
            if seg.get("rally_id") in deleted["rallies"]:
                seg["kind"] = "dead"
                seg.pop("rally_id", None)
    if deleted["shots"]:
        m["events"] = [e for e in m["events"] if e.get("shot_id") not in deleted["shots"]]

    # Keep chronological order (stable; records without a time keep their place at the end).
    inf = float("inf")
    m["rallies"].sort(key=lambda r: inf if r.get("start_t") is None else r["start_t"])
    m["events"].sort(key=lambda e: inf if e.get("t") is None else e["t"])
    m["segments"].sort(key=lambda s: inf if s.get("t0") is None else s["t0"])

    if overrides.get("match"):
        if isinstance(overrides["match"], dict):
            _merge_patch(m, {k: v for k, v in overrides["match"].items() if k not in _COLLECTIONS + ("tracks",)})
        else:
            warn("overrides: match must be an object; ignored")
    return m


# ---------------------------------------------------------------------------
# Normalise: derived fields that both loaders fill the same way (SCHEMA.md §5, §6, §9).
# web/js/model.js hydrate() applies the same rules.
# ---------------------------------------------------------------------------

def is_serve_fault(shot: dict) -> bool:
    return shot.get("type") == "serve" and (shot.get("outcome") == "fault" or shot.get("outcome") in ERROR_OUTCOMES)


def normalise(m: dict) -> dict:
    """In place: event.rally_id from its shot; serve attempts where missing; rally summaries.

    Summary priority per field: a manual override (prov[field].source == "manual") > the value
    derived from the shots > the stored pipeline value.
    """
    shots = {s.get("id"): s for s in m.get("shots", [])}
    for e in m.get("events", []):
        s = shots.get(e.get("shot_id"))
        if s is not None:
            e["rally_id"] = s.get("rally_id")
    hits = {}
    for e in m.get("events", []):
        if e.get("type") == "hit" and e.get("shot_id") in shots and e["shot_id"] not in hits:
            hits[e["shot_id"]] = e
    teams = {p.get("id"): p.get("team") for p in m.get("players", [])}
    by_rally = {}
    for s in m.get("shots", []):
        by_rally.setdefault(s.get("rally_id"), []).append(s)
    for r in m.get("rallies", []):
        ss = sorted(by_rally.get(r.get("id"), []), key=lambda s: s.get("index") or 0)
        attempt = 1
        for s in ss:
            if s.get("type") != "serve":
                continue
            if s.get("attempt") is None:
                s["attempt"] = attempt
            if is_serve_fault(s):
                attempt = min(2, s["attempt"] + 1)
            elif s.get("outcome") != "let":
                attempt = s["attempt"]
        serves = [s for s in ss if s.get("type") == "serve"]
        deciding = hits.get(serves[-1]["id"]) if serves else None
        last = hits.get(ss[-1]["id"]) if ss else None
        derived = {"serve_t": deciding and deciding.get("t"),
                   "server": deciding and deciding.get("player"),
                   "last_hitter": last and last.get("player")}
        prov = r.get("prov") or {}
        manual = lambda f: (prov.get(f) or {}).get("source") == "manual"
        for f, v in derived.items():
            if not manual(f) and v is not None:
                r[f] = v
        st = rally_team_of(r, r.get("server"), teams.get(r.get("server")))
        if not manual("serving_team") and st:
            r["serving_team"] = st
    return m


def rally_team_of(rally: dict, pid: Optional[str], fallback: Optional[str]) -> Optional[str]:
    """A player's team in one rally: the rally's line-up (`rally.teams`) if it has one, otherwise
    `fallback` (their players[].team). SCHEMA.md §5: partners may rotate between sets."""
    for team, ps in ((rally or {}).get("teams") or {}).items():
        if pid in (ps or []):
            return team
    return fallback


# ---------------------------------------------------------------------------
# Load / save
# ---------------------------------------------------------------------------

# Does the rally belong to the scored match? Rallies in a practice or warm-up phase (`rally.phase`,
# SCHEMA.md §3.3) are kept for playback but are never points. No phase = match.
is_scored = score.is_scored


def upgrade(m: dict) -> dict:
    """In place: convert an older match dict to the current schema (SCHEMA.md §14)."""
    if m.get("schema") == "padel-match/1":
        # v1 stored a service let as its own rally (end_reason "let", last serve outcome "net")
        # and had no serve attempts; v2 keeps service lets inside the point. Old let rallies stay
        # as they are (a let rally replays the point) and attempts are derived by normalise().
        cal = m.get("calibration")
        if cal is not None:
            cal.setdefault("camera", None)
        m["schema"] = "padel-match/2"
    if m.get("schema") == "padel-match/2":
        # v3 adds session phases (`phases`, `rally.phase`). A v2 file has none: every rally is
        # part of the match, which is what v2 meant.
        m["schema"] = SCHEMA
    return m


def load_match_dict(path: str, overrides: bool | str = True, tracks: bool = True,
                    derive: bool = True, warnings: Optional[list] = None) -> dict:
    """Load match.json as a dict, plus the tracks sidecar and overrides.json.

    overrides: True = use <dir>/overrides.json if present; a path = that file; False = none.
    derive: apply normalise() (derived fields, summaries). validate() wants derive=False.
    warnings: list that collects override problems (bad JSON, unmatched ids, ...).
    """
    base = os.path.dirname(os.path.abspath(path))
    with open(path, encoding="utf-8") as fh:
        m = upgrade(json.load(fh))
    if tracks and not m.get("tracks") and (m.get("sidecars") or {}).get("tracks"):
        tp = os.path.join(base, m["sidecars"]["tracks"])
        if os.path.exists(tp):
            with open(tp, encoding="utf-8") as fh:
                m["tracks"] = json.load(fh).get("groups")
    snap = score.pipeline_snapshot(m)
    if overrides:
        op = overrides if isinstance(overrides, str) else os.path.join(base, "overrides.json")
        if os.path.exists(op):
            try:
                with open(op, encoding="utf-8") as fh:
                    layer = json.load(fh)
            except ValueError as e:
                layer = None
                if warnings is not None:
                    warnings.append(f"overrides: {op} is not valid JSON ({e}); ignored")
            if layer is not None:
                m = apply_overrides(m, layer, warnings)
    if not derive:
        return m
    m = normalise(m)
    score.rescore(m, snap)   # corrected winners -> score_before (score.py; no-op without manual winners)
    return m


def load_match(path: str, overrides: bool | str = True, tracks: bool = True,
               warnings: Optional[list] = None) -> Match:
    """Load match.json (+ sidecars + overrides, normalised) into a Match dataclass."""
    return Match.from_dict(load_match_dict(path, overrides, tracks, warnings=warnings))


def save_match(match: Match | dict, path: str, tracks_sidecar: bool = True, indent=None) -> None:
    """Write match.json; if tracks_sidecar, put match.tracks into tracks.json next to it.

    indent=None writes compact JSON (one line, smallest); pass 1 or 2 for diffable output.
    """
    d = match.to_dict() if isinstance(match, Match) else copy.deepcopy(match)
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    if tracks_sidecar and d.get("tracks"):
        name = (d.get("sidecars") or {}).get("tracks") or "tracks.json"
        side = {"schema": TRACKS_SCHEMA, "match_id": d.get("id"), "groups": d["tracks"]}
        _write_json(os.path.join(os.path.dirname(os.path.abspath(path)), name), side, None)
        d["tracks"] = None
        d.setdefault("sidecars", {})["tracks"] = name
    _write_json(path, d, indent)


def _write_json(path, obj, indent):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=indent, separators=(",", ":") if indent is None else None,
                  ensure_ascii=False, allow_nan=False)
    os.replace(tmp, path)   # atomic: readers never see a half-written file


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate(match: Match | dict) -> list:
    """Return a list of (level, message) with level 'error' or 'warning'."""
    m = match.to_dict() if isinstance(match, Match) else match
    issues = []
    err = lambda msg: issues.append(("error", msg))
    warn = lambda msg: issues.append(("warning", msg))

    if m.get("schema") != SCHEMA:
        err(f"schema is {m.get('schema')!r}, expected {SCHEMA!r}")
    for k in ("id", "video", "players", "rallies", "shots", "events", "segments"):
        if k not in m:
            err(f"missing top-level key {k!r}")
    dur = ((m.get("video") or {}).get("source") or {}).get("duration")
    if not dur:
        err("video.source.duration missing")
        dur = math.inf
    fmt = m.get("format")
    if fmt is not None:
        by = fmt.get("golden_point_by_set") if isinstance(fmt, dict) else None
        if not isinstance(fmt, dict) or (by is not None and not (
                isinstance(by, dict) and all(k.isdigit() and isinstance(v, bool) for k, v in by.items()))):
            err("format.golden_point_by_set must map set numbers (\"1\", \"2\", ...) to true/false")

    phases = m.get("phases")
    if phases is not None:
        if not isinstance(phases, list):
            err("phases must be a list or null")
            phases = []
        prev_t1 = -math.inf
        for i, ph in enumerate(phases):
            t0, t1 = (ph or {}).get("t0"), (ph or {}).get("t1")
            if (ph or {}).get("kind") not in PHASE_KINDS:
                err(f"phases[{i}].kind: {(ph or {}).get('kind')!r} not in {PHASE_KINDS}")
            if not (isinstance(t0, (int, float)) and isinstance(t1, (int, float)) and t0 < t1):
                err(f"phases[{i}]: needs numbers t0 < t1")
                continue
            if t0 < prev_t1 - 1e-6:
                err(f"phases[{i}] overlaps the previous phase")
            if t0 < 0 or t1 > dur + 1e-6:
                err(f"phases[{i}]: [{t0}, {t1}] outside [0, {dur}]")
            prev_t1 = t1
        if phases and not any((ph or {}).get("kind") == "match" for ph in phases):
            warn("phases has no match phase: no rally is a point")

    def in_time(t, what):
        if t is None:
            return
        if not (0 <= t <= dur):
            err(f"{what}: t={t} outside [0, {dur}]")

    def enum(v, allowed, what, nullable=True):
        if v is None and nullable:
            return
        if v not in allowed:
            err(f"{what}: {v!r} not in {allowed}")

    def check_prov(r, what):
        enum(r.get("source"), SOURCES, f"{what}.source")
        c = r.get("confidence")
        if c is not None and not (0 <= c <= 1):
            err(f"{what}.confidence {c} outside 0..1")

    # players
    players = {p.get("id"): p for p in m.get("players", [])}
    if len(players) != 4 or set(players) != {"P1", "P2", "P3", "P4"}:
        err(f"players must be exactly P1..P4, got {sorted(players)}")
    for p in players.values():
        enum(p.get("team"), TEAMS, f"player {p.get('id')}.team", nullable=False)

    # calibration
    cal = m.get("calibration")
    if cal:
        H, Hi = cal.get("H_px_to_court"), cal.get("H_court_to_px")
        if not (H and Hi):
            err("calibration needs both H_px_to_court and H_court_to_px")
        else:
            for court in ([0, 0], [-5, -6.95], [5, 6.95]):
                u, v = apply_h(Hi, *court)
                x, y = apply_h(H, u, v)
                if math.hypot(x - court[0], y - court[1]) > 0.05:
                    err("calibration matrices are not inverses of each other")
                    break
        d = cal.get("distortion")
        if d:
            if not all(d.get(k) for k in ("K", "dist", "H_undistorted_px_to_court", "H_court_to_undistorted_px")):
                err("calibration.distortion needs K, dist, H_undistorted_px_to_court and H_court_to_undistorted_px")
            else:
                for court in ([0, 0], [-5, -6.95], [5, 6.95]):
                    if math.hypot(*(a - b for a, b in zip(court_from_px(cal, px_from_court(cal, court)), court))) > 0.05:
                        err("calibration.distortion matrices are not inverses of each other")
                        break
        if cal.get("camera") and not d:
            err("calibration.camera needs calibration.distortion (for K)")

    # rallies
    rallies = {}
    prev, prev_end = -math.inf, -math.inf
    for r in m.get("rallies", []):
        rid = r.get("id")
        w = f"rally {rid}"
        if rid in rallies:
            err(f"duplicate rally id {rid}")
        rallies[rid] = r
        in_time(r.get("start_t"), w); in_time(r.get("end_t"), w); in_time(r.get("serve_t"), w)
        st, et = r.get("start_t"), r.get("end_t")
        if not isinstance(st, (int, float)) or not isinstance(et, (int, float)):
            err(f"{w}: start_t and end_t are required numbers")
        else:
            if st > et:
                err(f"{w}: start_t > end_t")
            if st < prev:
                warn(f"{w}: rallies not ordered by start_t")
            elif st < prev_end - 1e-6:
                warn(f"{w}: overlaps the previous rally (starts {st}, previous ends {prev_end})")
            prev, prev_end = st, max(prev_end, et)
        sb = r.get("score_before")
        if sb:
            for pt in sb.get("points") or []:
                if not (pt in POINT_LABELS or (isinstance(pt, int) and not isinstance(pt, bool) and pt >= 0)):
                    err(f"{w}.score_before.points: {pt!r} is not one of {POINT_LABELS} or a tie-break integer")
        enum(r.get("winner_team"), TEAMS, f"{w}.winner_team")
        enum(r.get("serving_team"), TEAMS, f"{w}.serving_team")
        enum(r.get("end_reason"), END_REASONS, f"{w}.end_reason", nullable=False)
        enum(r.get("error_type"), ERROR_TYPES, f"{w}.error_type")
        enum(r.get("phase"), PHASE_KINDS, f"{w}.phase")
        if not is_scored(r) and (r.get("winner_team") is not None or r.get("score_before") is not None):
            warn(f"{w}: phase {r['phase']!r} (not scored) but it has a winner_team or score_before")
        for flag in ("not_a_point", "verified"):
            if flag in r and not isinstance(r[flag], bool):
                err(f"{w}.{flag}: {r[flag]!r} is not true / false")
        if r.get("not_a_point") is True and r.get("winner_team") is not None:
            warn(f"{w}: not_a_point but winner_team is {r['winner_team']!r}")
        if r.get("server") is not None and r["server"] not in players:
            err(f"{w}: unknown server {r['server']}")
        lineup = r.get("teams")
        if lineup is not None:
            members = sorted(p for ps in lineup.values() for p in (ps or []))
            if set(lineup) != {"A", "B"} or members != ["P1", "P2", "P3", "P4"] \
                    or any(len(ps or []) != 2 for ps in lineup.values()):
                err(f"{w}: teams must map A and B to 2 players each, P1..P4 once, got {lineup}")
        sides = r.get("sides")
        if sides is None:
            warn(f"{w}: sides unknown (loaders fall back to the court half of the serve)")
        elif sorted(sides.values()) != ["far", "near"] or set(sides) != {"A", "B"}:
            err(f"{w}: sides must map A and B to near/far, got {sides}")
        check_prov(r, w)

    # shots
    shots = {}
    for s in m.get("shots", []):
        sid = s.get("id")
        w = f"shot {sid}"
        if sid in shots:
            err(f"duplicate shot id {sid}")
        shots[sid] = s
        if s.get("rally_id") not in rallies:
            err(f"{w}: unknown rally_id {s.get('rally_id')}")
        enum(s.get("type"), SHOT_TYPES, f"{w}.type", nullable=False)
        enum(s.get("outcome"), SHOT_OUTCOMES, f"{w}.outcome", nullable=False)
        enum(s.get("fault_reason"), FAULT_REASONS, f"{w}.fault_reason")
        if s.get("type") == "serve":
            if s.get("attempt") not in (None, 1, 2):
                err(f"{w}.attempt must be 1, 2 or null")
            if s.get("outcome") in ERROR_OUTCOMES:
                warn(f"{w}: serve outcome {s['outcome']!r}: write outcome 'fault' with a fault_reason")
        else:
            if s.get("outcome") in ("fault", "let"):
                err(f"{w}: outcome {s['outcome']!r} is for serves only")
            if s.get("attempt") is not None:
                err(f"{w}: attempt is for serves only")
        if s.get("fault_reason") is not None and s.get("outcome") != "fault":
            warn(f"{w}: fault_reason set but outcome is {s.get('outcome')!r}")
        check_prov(s, w)

    # events
    ids = set()
    hits_per_shot = {}
    for e in m.get("events", []):
        eid = e.get("id")
        w = f"event {eid}"
        if eid in ids:
            err(f"duplicate event id {eid}")
        ids.add(eid)
        in_time(e.get("t"), w)
        if e.get("type") not in EVENT_TYPES:
            warn(f"{w}: non-standard type {e.get('type')!r}")
        if e.get("rally_id") is not None and e["rally_id"] not in rallies:
            err(f"{w}: unknown rally_id {e['rally_id']}")
        if e.get("shot_id") is not None:
            if e["shot_id"] not in shots:
                err(f"{w}: unknown shot_id {e['shot_id']}")
            elif e.get("rally_id") is not None and shots[e["shot_id"]].get("rally_id") != e["rally_id"]:
                warn(f"{w}: stored rally_id differs from its shot's rally (the shot's wins)")
        if e.get("type") == "hit":
            if e.get("player") not in players:
                err(f"{w}: hit without valid player")
            if e.get("shot_id"):
                hits_per_shot[e["shot_id"]] = hits_per_shot.get(e["shot_id"], 0) + 1
        if e.get("type") == "wall":
            enum(e.get("wall"), WALLS, f"{w}.wall")
        if e.get("pre_serve") and (e.get("type") != "bounce" or e.get("shot_id") is not None):
            warn(f"{w}: pre_serve is for bounces with shot_id null")
        for k in ("px", "court"):
            v = e.get(k)
            if v is not None and (not isinstance(v, list) or len(v) != 2):
                err(f"{w}.{k} must be [x, y] or null")
        r = rallies.get(e.get("rally_id"))
        if (r and e.get("t") is not None and isinstance(r.get("start_t"), (int, float))
                and isinstance(r.get("end_t"), (int, float))
                and not (r["start_t"] - 0.5 <= e["t"] <= r["end_t"] + 0.5)):
            warn(f"{w}: t={e['t']} outside its rally window")
        check_prov(e, w)
    for sid in shots:
        n = hits_per_shot.get(sid, 0)
        if n > 1:
            err(f"shot {sid}: has {n} hit events, at most one allowed")
        elif n == 0:
            warn(f"shot {sid}: no hit event (hitter and time unknown)")

    # summary consistency: stored summaries vs what normalise() derives from the shots
    sub = copy.deepcopy({k: m.get(k, []) for k in ("players", "rallies", "shots", "events")})
    derived = {r.get("id"): r for r in normalise(sub)["rallies"]}
    for rid, r in rallies.items():
        dr = derived.get(rid) or {}
        for f in SUMMARY_FIELDS:
            if r.get(f) is not None and dr.get(f) != r.get(f):
                warn(f"rally {rid}: stored {f} {r.get(f)!r} != {dr.get(f)!r} derived from its shots "
                     f"(the loaders use the derived value)")

    # segments
    segs = m.get("segments", [])
    t = 0.0
    for s in segs:
        enum(s.get("kind"), SEGMENT_KINDS, f"segment@{s.get('t0')}.kind", nullable=False)
        if abs(s.get("t0", 0) - t) > 1e-3:
            warn(f"segment gap/overlap at t={t} (next t0={s.get('t0')})")
        if s.get("kind") == "play" and s.get("rally_id") not in rallies:
            warn(f"play segment at {s.get('t0')} has unknown rally_id {s.get('rally_id')}")
        elif s.get("kind") == "play":
            r = rallies[s["rally_id"]]
            if (isinstance(r.get("start_t"), (int, float)) and isinstance(r.get("end_t"), (int, float))
                    and (abs(s.get("t0", 0) - r["start_t"]) > 0.5 or abs(s.get("t1", 0) - r["end_t"]) > 0.5)):
                warn(f"play segment {s.get('t0')}..{s.get('t1')} does not match rally {r['id']} "
                     f"({r['start_t']}..{r['end_t']})")
        t = s.get("t1", t)
    if segs and dur != math.inf and abs(t - dur) > 0.5:
        warn(f"segments end at {t}, duration is {dur}")

    # tracks
    for gname, g in (m.get("tracks") or {}).items():
        cols = g.get("columns") or {}
        last_end = -math.inf
        for i, sp in enumerate(g.get("spans", [])):
            if sp["t0"] < last_end - 1e-6:
                err(f"tracks.{gname}: span {i} overlaps previous")
            last_end = sp["t0"] + sp["n"] / g["rate_hz"]
            for ent, cd in sp["data"].items():
                for c, arr in cd.items():
                    if c not in cols:
                        err(f"tracks.{gname}: undeclared column {c}")
                    if len(arr) != sp["n"]:
                        err(f"tracks.{gname} span {i} {ent}.{c}: {len(arr)} != n={sp['n']}")
    return issues


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _main(argv):
    if len(argv) < 3 or argv[1] != "validate":
        print(__doc__)
        return 2
    ov_warnings = []
    m = load_match_dict(argv[2], overrides="--overrides" in argv, derive=False, warnings=ov_warnings)
    issues = [("warning", w) for w in ov_warnings] + validate(m)
    for level, msg in issues:
        print(f"{level.upper():8} {msg}")
    n_err = sum(1 for lv, _ in issues if lv == "error")
    print(f"{len(m.get('rallies', []))} rallies, {len(m.get('shots', []))} shots, "
          f"{len(m.get('events', []))} events; {n_err} errors, {len(issues) - n_err} warnings")
    return 1 if n_err else 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
