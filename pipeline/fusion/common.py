"""Small helpers and the constants several fusion steps share."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

VERSION = "0.2.0"

BALL_MIN_CONF = 0.5     # ball events / flights below this confidence are not used (docs/BALL.md accuracy)
HIT_TRACK_TOL = 0.3     # s: nearest player sample to a hit must be this close
POINT_ENDING_OUTCOMES = ("net", "out_back", "out_left", "out_right")
ERROR_REASONS = {"net", "out_left", "out_right", "out_back", "forced_error", "unforced_error", "error"}
# "The ball flight of this Astra hit" (work/<m>/ball.json flights[].t_astra = the Astra hit time it
# starts from). Each call site keeps its own historical matching rule:
FLIGHT_NEAR_TOL = 0.3   # s: a flight this close to a hit time belongs to it (trimming, endings, evidence)
FLIGHT_SAME_TOL = 0.01  # s: the refined hit time needs the flight of exactly this hit
FLIGHT_KEY_DIGITS = 2   # phantom scoring and shots.json join flights to hits on round(t, 2)


def other(t):
    return {"A": "B", "B": "A"}.get(t)


def r3(x):
    return None if x is None else round(float(x), 3)


def read_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def mtime_iso(paths):
    ts = [p.stat().st_mtime for p in paths if p.exists()]
    return dt.datetime.fromtimestamp(max(ts), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def median(v):
    """statistics.median, but None for an empty list."""
    v = sorted(v)
    n = len(v)
    return None if not n else (v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2]))
