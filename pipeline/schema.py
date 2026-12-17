"""The match.json schema's constants (padel-match/3; the spec is docs/SCHEMA.md): format versions,
court geometry, depth zones and the enums. Keep in sync with web/js/config.js. Stdlib only."""

from __future__ import annotations

import math

SCHEMA = "padel-match/3"
OLD_SCHEMAS = ("padel-match/1", "padel-match/2")     # upgrade() converts these
TRACKS_SCHEMA = "padel-tracks/1"
OVERRIDES_SCHEMA = "padel-overrides/1"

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
PLAYER_IDS = ("P1", "P2", "P3", "P4")                     # the four players, in this order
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
