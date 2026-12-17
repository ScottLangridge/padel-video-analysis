"""Fusion inputs: the cached stage outputs, read once (`load_inputs`), and the samplers over them."""
from __future__ import annotations

import bisect
import math
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import config as C
import model

from .common import BALL_MIN_CONF, FLIGHT_KEY_DIGITS, HIT_TRACK_TOL, median, read_json

# Video facts come from data/<m>/match_config.json (`run.py new` writes them from ffprobe);
# these are only the shape and the proxy defaults.
SOURCE = {"path": None, "width": None, "height": None, "fps": None, "duration": None}
PROXY_FILE = "match_720p25.mp4"
PROXY = {"width": 1280, "height": 720, "fps": 25}
SHOTS_MIN_CONF = 0.3    # default: shots.py types at/above this confidence replace Astra's (shots.json config.accept_conf wins)

# The cached stage outputs fuse reads (config.ARTEFACTS names), in provenance order.
INPUT_ARTEFACTS = ("annotations", "overview", "calibration", "players", "ball", "endings", "chunks",
                   "adjudication", "rallies_local", "shots")


class Tracks:
    """Player tracks from work/<m>/players.json (padel-players/1), sampled by time."""

    def __init__(self, doc):
        self.doc = doc
        self.ok = bool(doc)
        if not self.ok:
            return
        self.rate, self.t0, self.n = doc["rate_hz"], doc.get("t0", 0.0), doc["n"]
        self.p = doc["players"]
        # The last sample where any player has a value: coverage may be partial while the
        # players stage is still running.
        last = -1
        for pl in self.p.values():
            for i in range(self.n - 1, -1, -1):
                if pl["x"][i] is not None:
                    last = max(last, i)
                    break
        self.t_end = self.t0 + last / self.rate if last >= 0 else None

    def at(self, pid, t, tol=HIT_TRACK_TOL):
        """(x, y, i) of player pid at time t (nearest sample within tol), or None."""
        if not self.ok or pid not in self.p:
            return None
        i0 = int(round((t - self.t0) * self.rate))
        k = int(math.ceil(tol * self.rate))
        best = None
        for i in range(max(0, i0 - k), min(self.n, i0 + k + 1)):
            if self.p[pid]["x"][i] is not None and abs(self.t0 + i / self.rate - t) <= tol + 1e-9:
                if best is None or abs(i - i0) < abs(best - i0):
                    best = i
        return None if best is None else (self.p[pid]["x"][best], self.p[pid]["y"][best], best)

    def median_xy(self, pid, t0, t1):
        """Median (x, y) of player pid over [t0, t1], or None if no sample."""
        if not self.ok or pid not in self.p:
            return None
        a, b = max(0, int(math.floor((t0 - self.t0) * self.rate))), min(self.n, int((t1 - self.t0) * self.rate) + 1)
        pl = self.p[pid]
        xs = [pl["x"][i] for i in range(a, b) if pl["x"][i] is not None]
        ys = [pl["y"][i] for i in range(a, b) if pl["y"][i] is not None]
        return (median(xs), median(ys)) if xs and ys else None

    def ys(self, pid, t0, t1):
        if not self.ok or pid not in self.p:
            return []
        a, b = max(0, int((t0 - self.t0) * self.rate)), min(self.n, int((t1 - self.t0) * self.rate) + 1)
        return [y for y in self.p[pid]["y"][a:b] if y is not None]

    def lineup_at(self, t):
        """The partner pairs the player tracker found at time t (players.json `lineups`), or None."""
        for x in ((self.doc or {}).get("lineups") or []) if self.ok else []:
            if x["t0"] <= t < x["t1"]:
                return x["teams"]
        return None


class Ball:
    """Ball positions (work/<m>/ball.json group, docs/BALL.md), contact events and flights."""

    def __init__(self, doc):
        self.doc = doc or {}
        self.group = self.doc.get("group")
        self.hits = sorted((e for e in self.doc.get("events", []) if e["type"] == "hit" and e.get("court")
                            and (e.get("conf") or 0) >= BALL_MIN_CONF), key=lambda e: e["t"])
        self.flights = {}            # (astra rally id) -> flights in order
        for f in self.doc.get("flights", []):
            self.flights.setdefault(f["rally_id"], []).append(f)
        self._ht = [e["t"] for e in self.hits]

    def hit_near(self, t, tol=0.3):
        """The ball-track hit event nearest to t within tol, or None."""
        i = bisect.bisect_left(self._ht, t)
        c = [self.hits[j] for j in (i - 1, i) if 0 <= j < len(self.hits) and abs(self.hits[j]["t"] - t) <= tol]
        return min(c, key=lambda e: abs(e["t"] - t)) if c else None

    def position(self, t):
        """Ball (x, y) at time t from the track (nearest sample), or None."""
        if not self.group:
            return None
        s = model.track_sample(self.group, "ball", t)
        if not s or s.get("x") is None or s.get("y") is None or (s.get("conf") or 0) < BALL_MIN_CONF:
            return None
        return s["x"], s["y"]

    def flights_by_hit_key(self, aid):
        """The rally's flights keyed by their Astra hit time rounded to FLIGHT_KEY_DIGITS."""
        return {round(float(f["t_astra"]), FLIGHT_KEY_DIGITS): f for f in self.flights.get(aid, [])}


# endings.json end types -> the annotation end reasons the winner rule understands
ENDING_HOW = {"winner_bounce_in_then_unreturned": "winner", "double_bounce_missed": "winner",
              "out_before_bounce_back": "out_back", "out_side_left": "out_left", "out_side_right": "out_right",
              "net": "net", "double_fault": "double_fault", "forced_error": "forced_error",
              "unforced_error": "unforced_error"}


def load_endings(doc):
    """data/<m>/astra/endings.json (pipeline/astra_endings.py merge): a targeted Astra pass on each
    rally's ending. `rallies` is a dict keyed by the Astra rally id (a list with `rally_id` is also
    read); per rally `status` ("ok" counts), `winner_team`, `last_hitter`, `end_type`,
    `confidence`, `evidence`, `consistent` (end type, last hitter and winner agree),
    `ended_in_clip`, `t_end`. Returns normalised dicts (empty if the file is missing)."""
    if doc is None:
        return []
    items = doc if isinstance(doc, list) else (doc.get("rallies") or doc.get("endings") or [])
    if isinstance(items, dict):
        items = [{"rally_id": k, **v} for k, v in sorted(items.items())]
    out = []
    for it in items:
        if not isinstance(it, dict) or it.get("status", "ok") != "ok":
            continue
        w = it.get("winner_team", it.get("winner"))
        how = it.get("end_type", it.get("end_reason", it.get("how")))
        conf = it.get("confidence")
        out.append({"id": it.get("rally_id") or it.get("astra_id") or it.get("id"),
                    "t": it.get("t_end", it.get("end_s")),
                    "winner": w if w in ("A", "B") else None,
                    "last_hitter": it.get("last_hitter") if it.get("last_hitter") not in (None, "unclear") else None,
                    "how": how if isinstance(how, str) else None,
                    "rule_how": ENDING_HOW.get(how, how) if isinstance(how, str) else None,
                    "confidence": float(conf) if isinstance(conf, (int, float)) else None,
                    "consistent": it.get("consistent"), "ended_in_clip": it.get("ended_in_clip"),
                    "already_over": it.get("already_over_at_start"),
                    "t_last_hit": it.get("t_last_hit"), "last_hitter_team": it.get("last_hitter_team"),
                    "window_s": it.get("window_s"),
                    "evidence": it.get("evidence")})
    return out


@dataclass
class FuseInputs:
    """Everything fuse reads, loaded once. The documents are as cached (None when missing)."""
    match_id: str
    cfg: dict                   # match_config (config.load)
    paths: dict                 # INPUT_ARTEFACTS name -> Path
    source: dict                # match_config video.source over SOURCE
    proxy: dict                 # match_config video.proxy (without its path) over PROXY
    proxy_file: str             # the 720p proxy's file name
    title: str
    recorded: tuple             # (recorded_at, recorded_end)
    phases: list | None         # match_config phases (config.phases)
    ann: dict | None            # annotations.json
    ov: dict | None             # overview.json
    cal: dict | None            # calibration.json
    tr: Tracks                  # players.json
    ball: dict | None           # ball.json
    bt: Ball
    shot_cv: dict               # shots.json records by (Astra rally id, round(Astra hit time, 2))
    shots_min_conf: float
    endings: list               # load_endings(endings.json), [] with use_endings=False
    adj: dict                   # adjudication.json ({} when missing)
    chunk_spans: list           # sorted (start, end) of the planned Astra chunks

    def __post_init__(self):
        self.endings_by_id = {e["id"]: e for e in self.endings}

    def ending_for(self, aid):
        """The endings record of an Astra rally id, or None."""
        return self.endings_by_id.get(aid)

    def uncovered_s(self, a, b):
        """Seconds of [a, b] that no answered Astra chunk covered."""
        if b <= a:
            return 0.0
        cov, t = 0.0, a
        for s, e in self.chunk_spans:
            lo, hi = max(s, t), min(e, b)
            if hi > lo:
                cov += hi - lo
                t = hi
        return max(0.0, (b - a) - cov)


def load_inputs(match_id: str, use_endings: bool = True, read: Callable[[Path], object] = read_json) -> FuseInputs:
    """Read every fuse input of a match. `read(path)` returns a JSON document or None (missing);
    tests pass their own to hide files."""
    cfg = C.load(match_id) or {}
    video = cfg.get("video") or {}
    paths = {k: C.artefact(match_id, k) for k in INPUT_ARTEFACTS}
    # shot types from the ball + player tracks (pipeline/shots.py), keyed by (Astra rally, Astra hit time)
    sdoc = read(paths["shots"]) or {}
    chunks = read(paths["chunks"]) or {}
    ball = read(paths["ball"])
    return FuseInputs(
        match_id=match_id, cfg=cfg, paths=paths,
        source={**SOURCE, **(video.get("source") or {})},
        proxy={**PROXY, **{k: v for k, v in (video.get("proxy") or {}).items() if k != "path"}},
        proxy_file=os.path.basename((video.get("proxy") or {}).get("path") or PROXY_FILE),
        title=cfg.get("title") or match_id,
        recorded=(cfg.get("recorded_at"), cfg.get("recorded_end")),
        # session phases (match_config `phases`, from the players): only match-phase rallies are scored
        phases=C.phases(match_id),
        ann=read(paths["annotations"]), ov=read(paths["overview"]), cal=read(paths["calibration"]),
        tr=Tracks(read(paths["players"])), ball=ball, bt=Ball(ball),
        shot_cv={(x["rally_id"], round(float(x["t_astra"]), FLIGHT_KEY_DIGITS)): x for x in sdoc.get("shots", [])},
        shots_min_conf=(sdoc.get("config") or {}).get("accept_conf", SHOTS_MIN_CONF),
        endings=load_endings(read(paths["endings"])) if use_endings else [],
        adj=read(paths["adjudication"]) or {},
        chunk_spans=sorted((c["start_s"], c["start_s"] + c["dur_s"]) for c in chunks.get("chunks", [])))
