#!/usr/bin/env python3
"""Canonical match data model (padel-match/3). The spec is docs/SCHEMA.md.

Stdlib only, so it runs with any python3 (venv or system).

The facade every stage imports: it re-exports the parts, so `model.<name>` keeps working.
  * schema.py      constants: format versions, COURT geometry, ZONES, enums
  * geometry.py    the canonical lens-aware projection (court_from_px, px_from_court,
                   px_from_court3d, court_from_px_at_height); web/js/geometry.js is its port
  * overrides.py   apply_overrides (overrides.json merge) and normalise (derived fields both
                   loaders agree on: event.rally_id, serve attempts, rally summaries); identical
                   rules to web/js/model.js
  * validation.py  validate (lightweight structural + consistency checks)
  * here: dataclasses mirroring the schema (Match, Player, Rally, Shot, Event, Segment, ...;
    unknown JSON keys are preserved in each record's `ext_unknown` and written back on save),
    the track-group helpers, upgrade, load_match_dict / load_match / save_match (match.json +
    tracks.json sidecar)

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
from typing import Optional

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jsonio  # noqa: E402  (atomic writes; standard library only)
import score  # noqa: E402  (the score tally that follows corrected winners; standard library only)
from geometry import (UNDISTORT_ITERS, mat3_inv, apply_h, homography_from_points, lens_fold_radius,
                      distort_normalised, undistort_normalised, distort_px, undistort_px,
                      rodrigues, court_from_px, px_from_court, px_from_court3d,
                      court_from_px_at_height, depth_zone, court_half, hitter_left_right, out_side)  # noqa: E402
from overrides import (REQUIRED_TO_CREATE, num_key, segment_key, apply_overrides, is_serve_fault,
                       normalise, rally_team_of)  # noqa: E402
from schema import (SCHEMA, OLD_SCHEMAS, TRACKS_SCHEMA, OVERRIDES_SCHEMA, COURT, ZONES, TEAMS,
                    SOURCES, END_REASONS, SHOT_TYPES, SHOT_OUTCOMES, ERROR_OUTCOMES, FAULT_REASONS,
                    SUMMARY_FIELDS, ERROR_TYPES, POINT_LABELS, EVENT_TYPES, WALLS, SEGMENT_KINDS,
                    PHASE_KINDS)  # noqa: E402
from validation import validate  # noqa: E402

# The public API: this module's own names and the re-exported parts (stages use model.<name>).
__all__ = ["UNDISTORT_ITERS", "mat3_inv", "apply_h", "homography_from_points", "lens_fold_radius",
           "distort_normalised", "undistort_normalised", "distort_px", "undistort_px", "rodrigues",
           "court_from_px", "px_from_court", "px_from_court3d", "court_from_px_at_height",
           "depth_zone", "court_half", "hitter_left_right", "out_side", "REQUIRED_TO_CREATE",
           "num_key", "segment_key", "apply_overrides", "is_serve_fault", "normalise",
           "rally_team_of", "SCHEMA", "OLD_SCHEMAS", "TRACKS_SCHEMA", "OVERRIDES_SCHEMA", "COURT",
           "ZONES", "TEAMS", "SOURCES", "END_REASONS", "SHOT_TYPES", "SHOT_OUTCOMES",
           "ERROR_OUTCOMES", "FAULT_REASONS", "SUMMARY_FIELDS", "ERROR_TYPES", "POINT_LABELS",
           "EVENT_TYPES", "WALLS", "SEGMENT_KINDS", "PHASE_KINDS", "validate", "VideoFile",
           "Video", "Calibration", "Player", "Rally", "Shot", "Event", "Segment", "Match",
           "default_players", "make_track_group", "add_track_span", "track_sample", "is_scored",
           "upgrade", "load_match_dict", "load_match", "save_match"]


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
    """Atomic (readers never see a half-written file): compact without an indent, UTF-8, no NaN."""
    jsonio.write_json(path, obj, indent=indent, separators=(",", ":") if indent is None else None,
                      ensure_ascii=False, allow_nan=False, encoding="utf-8")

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
