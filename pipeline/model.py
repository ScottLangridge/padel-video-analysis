#!/usr/bin/env python3
"""Canonical match data model (padel-match/1). The spec is docs/SCHEMA.md.

Stdlib only, so it runs with any python3 (venv or system).

Contents
  * Constants: COURT geometry, ZONES, enums
  * Dataclasses mirroring the schema: Match, Player, Rally, Shot, Event, Segment, ...
    Unknown JSON keys are preserved in each record's `ext_unknown` and written back on save.
  * load_match / save_match   (match.json + tracks.json sidecar)
  * apply_overrides           (overrides.json merge, identical rules to web/js/model.js)
  * validate                  (lightweight structural + consistency checks)
  * Geometry: homography helpers, court_from_px, px_from_court, depth_zone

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

SCHEMA = "padel-match/1"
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
ZONES = [("net", 3.0), ("mid", 7.0), ("back", math.inf)]

TEAMS = ("A", "B")
SIDES = ("near", "far")
SOURCES = ("astra", "cv", "audio", "fused", "manual", "synthetic")
END_REASONS = ("winner", "error", "out_left", "out_right", "out_back", "net",
               "double_fault", "let", "unknown")
SHOT_TYPES = ("serve", "forehand", "backhand", "volley", "smash", "bandeja",
              "vibora", "lob", "other", "unknown")
SHOT_OUTCOMES = ("in", "out_left", "out_right", "out_back", "net", "winner", "unknown")
EVENT_TYPES = ("hit", "bounce", "wall", "net", "out")       # stored types
WALLS = ("back_glass", "side_glass", "side_mesh", "unknown")
SEGMENT_KINDS = ("warmup", "play", "dead", "changeover", "break", "unknown")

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
    distortion: Optional[dict] = None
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
    start_t: float = 0.0
    end_t: float = 0.0
    serve_t: Optional[float] = None          # summary (derivable from shots)
    server: Optional[str] = None             # summary
    serving_team: Optional[str] = None       # summary
    sides: dict = field(default_factory=lambda: {"A": "near", "B": "far"})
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
# Geometry
# ---------------------------------------------------------------------------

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


def apply_h(H: list, x: float, y: float) -> tuple:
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


def _scale_px(px, from_size, to_size):
    if not from_size or list(from_size) == list(to_size):
        return px
    return (px[0] * to_size[0] / from_size[0], px[1] * to_size[1] / from_size[1])


def court_from_px(cal: Calibration | dict, px, image_size=None) -> tuple:
    """Image pixel [u, v] -> court [x, y] metres on the ground plane.

    image_size: size of the image `px` refers to, if not the calibration's.
    """
    c = cal if isinstance(cal, dict) else cal.to_dict()
    p = _scale_px(px, image_size, c["image_size"])
    return apply_h(c["H_px_to_court"], p[0], p[1])


def px_from_court(cal: Calibration | dict, court, image_size=None) -> tuple:
    """Court [x, y] metres (ground plane) -> image pixel [u, v]."""
    c = cal if isinstance(cal, dict) else cal.to_dict()
    u, v = apply_h(c["H_court_to_px"], court[0], court[1])
    return _scale_px((u, v), c["image_size"], image_size) if image_size else (u, v)


def depth_zone(y: float, zones=ZONES) -> str:
    """'net' | 'mid' | 'back' from distance to the net |y|."""
    d = abs(y)
    for name, upper in zones:
        if d < upper:
            return name
    return zones[-1][0]


def court_half(y: float) -> str:
    return "near" if y < 0 else "far"


def out_side(x_exit: float, hitter_side: str) -> str:
    """Hitter-perspective out direction for a ball leaving the court sideways."""
    left_is_negative = hitter_side == "near"
    return "out_left" if (x_exit < 0) == left_is_negative else "out_right"


# ---------------------------------------------------------------------------
# Overrides (SCHEMA.md §12). Works on plain dicts, before dataclass conversion.
# ---------------------------------------------------------------------------

_COLLECTIONS = ("players", "rallies", "shots", "events", "segments")


def _seg_key(seg: dict) -> str:
    """Segments have no id; they are keyed by t0 rendered as a string (e.g. "1234.2")."""
    return f"{float(seg['t0']):g}"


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


def apply_overrides(match: dict, overrides: dict) -> dict:
    """Return a new match dict with an overrides layer applied (input untouched)."""
    m = copy.deepcopy(match)
    if not overrides:
        return m
    manual = {"source": "manual", "confidence": 1.0}

    def keyed(coll):
        key = _seg_key if coll == "segments" else (lambda r: r["id"])
        return {key(r): r for r in m.get(coll, [])}

    # Shot sugar: shots.<id>.player -> the shot's hit event.
    shot_patches = dict(overrides.get("shots") or {})
    event_patches = dict(overrides.get("events") or {})
    for sid, patch in list(shot_patches.items()):
        if isinstance(patch, dict) and "player" in patch:
            patch = dict(patch)
            pid = patch.pop("player")
            shot_patches[sid] = patch
            hit = next((e for e in m.get("events", [])
                        if e.get("shot_id") == sid and e.get("type") == "hit"), None)
            if hit:
                ep = dict(event_patches.get(hit["id"]) or {})
                ep["player"] = pid
                event_patches[hit["id"]] = ep
    layers = {**{c: overrides.get(c) or {} for c in _COLLECTIONS},
              "shots": shot_patches, "events": event_patches}

    deleted = {"rallies": set(), "shots": set()}
    for coll in _COLLECTIONS:
        recs = keyed(coll)
        for rid, patch in layers[coll].items():
            if patch is None:
                if rid in recs:
                    del recs[rid]
                    if coll in deleted:
                        deleted[coll].add(rid)
                continue
            if rid in recs:
                rec = _merge_patch(recs[rid], patch)
            else:
                rec = _merge_patch({} if coll == "segments" else {"id": rid}, patch)
            if coll != "segments":
                prov = rec.setdefault("prov", {}) or {}
                for k in patch:
                    if not k.startswith("_") and k not in ("prov", "id"):
                        prov[k] = dict(manual)
                rec["prov"] = prov
            recs[rid] = rec
        m[coll] = list(recs.values())

    # Cascading deletes.
    if deleted["rallies"]:
        m["shots"] = [s for s in m["shots"] if s.get("rally_id") not in deleted["rallies"]]
        m["events"] = [e for e in m["events"] if e.get("rally_id") not in deleted["rallies"]]
        for seg in m["segments"]:          # its play window becomes dead time
            if seg.get("rally_id") in deleted["rallies"]:
                seg["kind"] = "dead"
                seg.pop("rally_id", None)
    if deleted["shots"]:
        m["events"] = [e for e in m["events"] if e.get("shot_id") not in deleted["shots"]]

    # Keep chronological order.
    m["rallies"].sort(key=lambda r: r.get("start_t", 0))
    m["events"].sort(key=lambda e: e.get("t", 0))
    m["segments"].sort(key=lambda s: s.get("t0", 0))

    if overrides.get("match"):
        _merge_patch(m, overrides["match"])
    return m


# ---------------------------------------------------------------------------
# Load / save
# ---------------------------------------------------------------------------

def load_match_dict(path: str, overrides: bool | str = True, tracks: bool = True) -> dict:
    """Load match.json as a dict, plus the tracks sidecar and overrides.json.

    overrides: True = use <dir>/overrides.json if present; a path = that file; False = none.
    """
    base = os.path.dirname(os.path.abspath(path))
    with open(path, encoding="utf-8") as fh:
        m = json.load(fh)
    if tracks and not m.get("tracks") and (m.get("sidecars") or {}).get("tracks"):
        tp = os.path.join(base, m["sidecars"]["tracks"])
        if os.path.exists(tp):
            with open(tp, encoding="utf-8") as fh:
                m["tracks"] = json.load(fh).get("groups")
    if overrides:
        op = overrides if isinstance(overrides, str) else os.path.join(base, "overrides.json")
        if os.path.exists(op):
            with open(op, encoding="utf-8") as fh:
                m = apply_overrides(m, json.load(fh))
    return m


def load_match(path: str, overrides: bool | str = True, tracks: bool = True) -> Match:
    """Load match.json (+ sidecars + overrides) into a Match dataclass."""
    return Match.from_dict(load_match_dict(path, overrides, tracks))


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

    # rallies
    rallies = {}
    prev = -1.0
    for r in m.get("rallies", []):
        rid = r.get("id")
        w = f"rally {rid}"
        if rid in rallies:
            err(f"duplicate rally id {rid}")
        rallies[rid] = r
        in_time(r.get("start_t"), w); in_time(r.get("end_t"), w); in_time(r.get("serve_t"), w)
        if r.get("start_t", 0) > r.get("end_t", 0):
            err(f"{w}: start_t > end_t")
        if r.get("start_t", 0) < prev:
            warn(f"{w}: rallies not ordered by start_t")
        prev = r.get("start_t", 0)
        enum(r.get("winner_team"), TEAMS, f"{w}.winner_team")
        enum(r.get("serving_team"), TEAMS, f"{w}.serving_team")
        enum(r.get("end_reason"), END_REASONS, f"{w}.end_reason", nullable=False)
        if r.get("server") is not None and r["server"] not in players:
            err(f"{w}: unknown server {r['server']}")
        sides = r.get("sides") or {}
        if sorted(sides.values()) != ["far", "near"] or set(sides) != {"A", "B"}:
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
            elif shots[e["shot_id"]].get("rally_id") != e.get("rally_id"):
                err(f"{w}: rally_id differs from its shot's rally")
        if e.get("type") == "hit":
            if e.get("player") not in players:
                err(f"{w}: hit without valid player")
            if e.get("shot_id"):
                hits_per_shot[e["shot_id"]] = hits_per_shot.get(e["shot_id"], 0) + 1
        if e.get("type") == "wall":
            enum(e.get("wall"), WALLS, f"{w}.wall")
        for k in ("px", "court"):
            v = e.get(k)
            if v is not None and (not isinstance(v, list) or len(v) != 2):
                err(f"{w}.{k} must be [x, y] or null")
        r = rallies.get(e.get("rally_id"))
        if r and e.get("t") is not None and not (r["start_t"] - 0.5 <= e["t"] <= r["end_t"] + 0.5):
            warn(f"{w}: t={e['t']} outside its rally window")
        check_prov(e, w)
    for sid in shots:
        if hits_per_shot.get(sid, 0) != 1:
            err(f"shot {sid}: needs exactly one hit event, has {hits_per_shot.get(sid, 0)}")

    # summary consistency
    hit_by_shot = {e["shot_id"]: e for e in m.get("events", [])
                   if e.get("type") == "hit" and e.get("shot_id")}
    by_rally = {}
    for s in shots.values():
        by_rally.setdefault(s.get("rally_id"), []).append(s)
    for rid, ss in by_rally.items():
        ss.sort(key=lambda s: s.get("index", 0))
        r = rallies.get(rid)
        if not r:
            continue
        first, last = hit_by_shot.get(ss[0]["id"]), hit_by_shot.get(ss[-1]["id"])
        if ss[0].get("type") == "serve" and first and r.get("server") and first.get("player") != r["server"]:
            warn(f"rally {rid}: server {r['server']} != serve hitter {first.get('player')}")
        if last and r.get("last_hitter") and last.get("player") != r["last_hitter"]:
            warn(f"rally {rid}: last_hitter {r['last_hitter']} != last shot hitter {last.get('player')}")

    # segments
    segs = m.get("segments", [])
    t = 0.0
    for s in segs:
        enum(s.get("kind"), SEGMENT_KINDS, f"segment@{s.get('t0')}.kind", nullable=False)
        if abs(s.get("t0", 0) - t) > 1e-3:
            warn(f"segment gap/overlap at t={t} (next t0={s.get('t0')})")
        if s.get("kind") == "play" and s.get("rally_id") not in rallies:
            warn(f"play segment at {s.get('t0')} has unknown rally_id {s.get('rally_id')}")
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
    m = load_match_dict(argv[2], overrides="--overrides" in argv)
    issues = validate(m)
    for level, msg in issues:
        print(f"{level.upper():8} {msg}")
    n_err = sum(1 for lv, _ in issues if lv == "error")
    print(f"{len(m.get('rallies', []))} rallies, {len(m.get('shots', []))} shots, "
          f"{len(m.get('events', []))} events; {n_err} errors, {len(issues) - n_err} warnings")
    return 1 if n_err else 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
