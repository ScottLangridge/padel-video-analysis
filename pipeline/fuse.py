#!/usr/bin/env python3
"""Fusion stage: cached stage outputs -> data/<match>/match.json + tracks.json (padel-match/3).

Deterministic and re-runnable. Reads only cached outputs, never calls Astra or a detector:

  data/<m>/astra/annotations.json   rallies, hits (hitter, type, serve result), end reasons, line-ups
  data/<m>/astra/overview.json      player appearance, warm-up end, changeovers, breaks
  data/<m>/astra/endings.json       targeted ending pass per rally (optional, may be partial)
  data/<m>/calibration.json         camera calibration (copied into match.calibration)
  work/<m>/players.json             player tracks, 5 Hz, court metres (optional, may be partial)
  work/<m>/ball.json                ball track group + contact events (optional, may be partial)

Steps (docs/PIPELINE.md "fuse" has the reasoning)
  1. players P1..P4: appearance from the overview (+ tracker colours in ext)
  2. rallies from Astra, with the line-up per rally (`rally.teams`: partners rotate in set 3) and
     the ends per rally (`rally.sides`: player tracks where they agree, else the overview)
  3. shots + hit events; the hitter's team from Astra (or, where two calls disagree, the ball and
     alternation), the player within the team from geometry; contact_court = the hitter's feet
  4. serve geometry: the server (deeper teammate) and the serve side (deuce/ad) per rally
  5. winner evidence per rally (chunk answer, endings pass, ball track), then the padel score
     model (score_model.py): an HMM per set over score states x service order, with missed points
     and non-points; source reliabilities calibrated by EM; scoring format chosen per set ->
     winner_team = posterior argmax, confidence = posterior, score_before from the Viterbi path
  6. ball: tracks group + bounce/wall/net events with `in` where the geometry decides it
  7. segments: warm-up, play (rally windows), dead, changeover/break (overview)
  8. validate, save, write work/<m>/fuse_report.md

Without Astra (no data/<m>/astra/annotations.json): the rallies are the windows of
work/<m>/rallies_local.json (pipeline/rallies_local.py), players and line-ups come from
players.json and match_config, and nothing is said about shots, servers or winners (`no_astra`
in ext.fuse; every rally flagged `no_astra`). The score model is not run.

Usage: python3 pipeline/fuse.py [--match M] [--no-endings] [--quiet]
"""
from __future__ import annotations

import argparse
import bisect
import itertools
import datetime as dt
import json
import math
import os
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C  # noqa: E402  (pipeline/config.py, stdlib only)
import model  # noqa: E402
import score_model as SM  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.2.0"

# Video facts come from data/<m>/match_config.json (`run.py new` writes them from ffprobe);
# these are only the shape and the proxy defaults.
SOURCE = {"path": None, "width": None, "height": None, "fps": None, "duration": None}
PROXY_FILE = "match_720p25.mp4"
PROXY = {"width": 1280, "height": 720, "fps": 25}

POST_POINT_S = 1.5      # s kept after the contact that ended a point (rally end trimming)
TRIM_ENDINGS_CONF = 0.7 # endings confidence needed to cut hits on the endings evidence alone
TRIM_PHANTOM_S = 1.5    # a hit counts as post-point if it is this long after endings' last hit
POINT_ENDING_OUTCOMES = ("net", "out_back", "out_left", "out_right")
PLAY_PAD = 0.4          # s added to each side of a rally window for its play segment (validate allows 0.5)
HIT_TRACK_TOL = 0.3     # s: nearest player sample to a hit must be this close
SIDE_MARGIN = 0.5       # m: a hitter this far past the net on the wrong half is a contradiction
SHOT_TYPES = {"serve": "serve", "forehand": "forehand", "backhand": "backhand", "volley": "volley",
              "smash": "smash", "bandeja": "bandeja", "vibora": "vibora", "lob": "lob", "other": "other"}
# Astra's "return" and "off_the_glass" describe the situation, not the stroke: type unknown, kept in ext.
ERROR_REASONS = {"net", "out_left", "out_right", "out_back", "forced_error", "unforced_error", "error"}
# score model (docs/PIPELINE.md "fuse" step 5)
SERVE_DEPTH_GAP = 1.0   # m: the serving teammate this much deeper (|y|) than the partner is the server
ASTRA_SIDE_REL = 0.85   # P(Astra's serve_side_camera is right) before combining with the tracks
SIDE_REL_CAP = 0.98     # the two side observations are not fully independent (same serve time)
P_UNFINISHED = 0.02     # a set before a set break ends unfinished in the score model
P_UNFINISHED_LAST = 0.3 # the last set may stop at the end of the court booking
P_UNFINISHED_COMPLETE = 1e-6  # match_config set_breaks_complete: a set that closes at a set break is complete
EM_ITERS = 2            # source-reliability calibration rounds
REL_PRIOR_N = 8.0       # pseudo-counts towards the stated confidence
REL_MIN, REL_MAX = 0.52, 0.95
SERVER_REL = 0.85       # prior P(observed server = the real one)
SERVER_PARTNER = 0.12   # prior P(observed server = the real server's partner)
OBS_PRIOR_N = 20.0      # pseudo-counts for the server / side accuracies
P_FORMAT_SWITCH = 0.1   # prior that the scoring format (advantage / golden point) changes between sets
BALL_MIN_CONF = 0.5     # ball events below this confidence are not used (docs/BALL.md accuracy)
# adjudication round 2 (whole-rally re-checks at 2.5 fps): an ordinary winner source, calibrated by EM
# like astra/endings/ball (round 1 keeps its stated confidence). A lob / glass ending stated below
# 0.75 is shrunk towards 0.5: at 2.5 fps a bounce-then-glass and a glass-first ending look the same.
ADJ_R2_WEAK_CONF = 0.75
ADJ_R2_WEAK_HOW = re.compile(r"\blob|glass", re.I)
ADJ_R2_WEAK_SHRINK = 0.5
SHOTS_MIN_CONF = 0.3
# phantom hits (filter_phantoms; fitted on data/<m>/labels/hits_audit.json by pipeline/hits_audit.py fit)
PHANTOM_MODEL = {"mu": {"astra_conf": -2.315, "ball_quality": 0.734, "to_end_s": 4.797, "post_endings": 0.317},
                 "sd": {"astra_conf": 0.813, "ball_quality": 0.272, "to_end_s": 3.499, "post_endings": 0.465},
                 "w": {"astra_conf": 0.682, "ball_quality": -0.599, "to_end_s": -0.534, "post_endings": 0.314},
                 "bias": -2.446}   # hits_audit.py fit: 82 labels, 28 phantoms, leave-one-out AUC 0.82
PHANTOM_DROP_SCORE = 1.01  # the score alone never drops a hit (no threshold beats 50 % precision on the audit)
PHANTOM_POST_S = 1.3       # a hit this long after the endings pass's last hit is dropped...
PHANTOM_POST_CONF = 0.6    # ...when endings is at least this sure
HIT_TIME_MIN_Q = 0.3       # ball flight quality needed to use its refined hit time    # default: shots.py types at/above this confidence replace Astra's (shots.json config.accept_conf wins)


def other(t):
    return {"A": "B", "B": "A"}.get(t)


def r3(x):
    return None if x is None else round(float(x), 3)


def read_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def mtime_iso(paths):
    ts = [p.stat().st_mtime for p in paths if p.exists()]
    return dt.datetime.fromtimestamp(max(ts), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


# ============================================================================ inputs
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


class Ball:
    """Ball positions (work/<m>/ball.json group, docs/BALL.md) and contact events by time."""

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


# endings.json end types -> the annotation end reasons the winner rule understands
ENDING_HOW = {"winner_bounce_in_then_unreturned": "winner", "double_bounce_missed": "winner",
              "out_before_bounce_back": "out_back", "out_side_left": "out_left", "out_side_right": "out_right",
              "net": "net", "double_fault": "double_fault", "forced_error": "forced_error",
              "unforced_error": "unforced_error"}


def load_endings(path: Path):
    """data/<m>/astra/endings.json (pipeline/astra_endings.py merge): a targeted Astra pass on each
    rally's ending. `rallies` is a dict keyed by the Astra rally id (a list with `rally_id` is also
    read); per rally `status` ("ok" counts), `winner_team`, `last_hitter`, `end_type`,
    `confidence`, `evidence`, `consistent` (end type, last hitter and winner agree),
    `ended_in_clip`, `t_end`. Returns normalised dicts (empty if the file is missing)."""
    doc = read_json(path)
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


def median(v):
    v = sorted(v)
    n = len(v)
    return None if not n else (v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2]))


# ============================================================================ sides
def sides_from_tracks(tr: Tracks, lineup: dict, t0: float, t1: float):
    """{"A": side, "B": side} when every player's median half agrees with the line-up, else None.
    Returns (sides, reason)."""
    if not tr.ok:
        return None, "no tracks"
    half = {}
    for team, ps in lineup.items():
        for pid in ps:
            ys = tr.ys(pid, t0, t1)
            if len(ys) < 5:
                return None, f"{pid} not tracked"
            m = median(ys)
            if abs(m) < 1.0:
                return None, f"{pid} at the net"
            half[pid] = "near" if m < 0 else "far"
    tside = {}
    for team, ps in lineup.items():
        hs = {half[p] for p in ps}
        if len(hs) != 1:
            return None, f"team {team} split across the net in the tracks"
        tside[team] = hs.pop()
    if tside["A"] == tside["B"]:
        return None, "both teams on one half in the tracks"
    return tside, "tracks"


# ============================================================================ main fusion
def load_config(data_dir: Path) -> dict:
    """data/<m>/match_config.json (match constants; read through pipeline/config.py when it exists).
    Recognised keys: video.source, video.proxy, title, recorded_at, recorded_end. Missing -> defaults."""
    try:
        import config  # noqa: F401  pipeline/config.py
        if hasattr(config, "load"):
            return config.load(data_dir.name) or {}
    except ImportError:
        pass
    return read_json(data_dir / "match_config.json") or {}


class Fuser:
    def __init__(self, match_id: str, use_endings: bool = True):
        self.id = match_id
        self.data = ROOT / "data" / match_id
        cfg = load_config(self.data)
        video = cfg.get("video") or {}
        self.source = {**SOURCE, **(video.get("source") or {})}
        self.proxy = {**PROXY, **{k: v for k, v in (video.get("proxy") or {}).items() if k != "path"}}
        self.proxy_file = os.path.basename((video.get("proxy") or {}).get("path") or PROXY_FILE)
        self.title = cfg.get("title") or match_id
        self.recorded = (cfg.get("recorded_at"), cfg.get("recorded_end"))
        self.work = ROOT / "work" / match_id
        self.paths = {
            "annotations": self.data / "astra" / "annotations.json",
            "overview": self.data / "astra" / "overview.json",
            "calibration": self.data / "calibration.json",
            "players": self.work / "players.json",
            "ball": self.work / "ball.json",
            "endings": self.data / "astra" / "endings.json",
            "chunks": self.data / "astra" / "chunks.json",
            "adjudication": self.data / "astra" / "adjudication.json",
            "rallies_local": self.work / "rallies_local.json",
            "shots": self.work / "shots.json",
        }
        self.cfg = cfg
        # session phases (match_config `phases`, from the players): only match-phase rallies are scored
        self.phases = C.phases(match_id) if (self.data / "match_config.json").exists() else None
        self.ann = read_json(self.paths["annotations"])
        self.ov = read_json(self.paths["overview"])
        self.cal = read_json(self.paths["calibration"])
        self.tr = Tracks(read_json(self.paths["players"]))
        self.ball = read_json(self.paths["ball"])
        self.bt = Ball(self.ball)
        # shot types from the ball + player tracks (pipeline/shots.py), keyed by (Astra rally, Astra hit time)
        sdoc = read_json(self.paths["shots"]) or {}
        self.shot_cv = {(x["rally_id"], round(float(x["t_astra"]), 2)): x for x in sdoc.get("shots", [])}
        self.shots_min_conf = (sdoc.get("config") or {}).get("accept_conf", SHOTS_MIN_CONF)
        self.shot_type_stats = Counter()
        self.endings = load_endings(self.paths["endings"]) if use_endings else []
        self.endings_by_id = {e["id"]: e for e in self.endings}
        self.trim_stats = Counter()
        self.adj = read_json(self.paths["adjudication"]) or {}
        chunks = read_json(self.paths["chunks"]) or {}
        self.chunk_spans = sorted((c["start_s"], c["start_s"] + c["dur_s"]) for c in chunks.get("chunks", []))
        self.astra = self.ann is not None
        if not self.astra:
            self.ann, ov = self.local_inputs()
            self.ov = self.ov or ov
        if not self.ov:
            raise SystemExit("fuse: annotations.json without overview.json (run astra_merge)")
        self.lineups = self.ann.get("lineups") or self.ov.get("lineups")
        self.report = {"flags": Counter(), "notes": [], "contradictions": []}
        self.check_stats_pre = Counter()

    def local_inputs(self):
        """No Astra: annotations- and overview-shaped stand-ins from the local stages.
        Rallies = work/<m>/rallies_local.json windows (no hits, servers or winners); line-ups,
        ends and changeovers from players.json via config.lineups; players from players.json."""
        loc = read_json(self.paths["rallies_local"])
        if not loc or not self.tr.ok:
            raise SystemExit("fuse: no Astra annotations, and no local fallback: needs work/<m>/players.json "
                             "and work/<m>/rallies_local.json (run.py all --no-astra runs both)")
        import config as C       # pipeline/config.py (stdlib only)
        lus = C.lineups(self.id)
        breaks = sorted(c["t_to"] for c in C.changeovers(self.id) if c.get("set_break"))
        rallies = []
        for r in loc["rallies"]:
            lu = C.lineup_at(lus, r["start_s"])
            rallies.append({"id": r["id"], "start_s": r["start_s"], "end_s": r["end_s"], "serve_t": None,
                            "set": 1 + sum(r["start_s"] >= b for b in breaks), "near_team": lu["near"],
                            "server": None, "serving_team": None, "serve_side_camera": None,
                            "last_hitter": None, "end_reason": "unknown", "winner_team": None,
                            "end_confidence": None, "score": None,
                            "notes": f"local in-play score: mean {r['p_mean']}, max {r['p_max']}",
                            "chunks": None, "flags": ["no_astra"], "hits": []})
        ann = {"source": loc.get("source"), "lineups": lus, "rallies": rallies}
        pj = self.tr.doc
        first = lus[0]
        players = [{"id": pid, "team": C.team_of(lus, pid, 0.0),
                    "descriptor": (pj["players"][pid].get("appearance") or pid) + ". (player tracker colours)",
                    "start_end": "near" if first["near"] == C.team_of(lus, pid, 0.0) else "far" if first["near"] else None,
                    "start_position": None} for pid in sorted(pj["players"])]
        changeovers = [{"t_s": x["from_s"], "near_team_after": x["near"]} for x in lus[1:] if x.get("near")]
        ov = {"source": "local (players.json, match_config)", "players": players, "teams": first["teams"],
              "warmup_end_s": C.warmup_end_s(self.id), "match_end_s": None,
              "periods": [{"start_s": c["t_from"], "end_s": c["t_to"], "kind": "changeover"}
                          for c in C.changeovers(self.id)],
              "changeovers": changeovers}
        return ann, ov

    def no_astra_rallies(self):
        """Honest provenance for rallies built without Astra: times from the local in-play score,
        nothing else known."""
        for r in self.rallies:
            r["source"] = "cv"
            r["confidence"] = None
            r["prov"]["end_reason"] = {"source": "fused", "confidence": 0.0, "note": "no Astra: not known"}
            r["prov"]["teams"] = {"source": "cv", "note": "line-up from players.json (config.lineups)"}
            r["prov"]["start_t"] = {"source": "cv", "note": "rallies_local.py in-play score (players + activity)"}
            r["prov"]["winner_team"] = {"source": "fused", "confidence": 0.0, "rule": "no_astra",
                                        "note": "no Astra: winners not known"}
            for k in ("astra_id", "astra_server", "astra_last_hitter", "astra_end_reason", "astra_winner_team"):
                r["ext"].pop(k, None)
            r["ext"]["local_id"] = r["_ann"]["id"]
        self.score_info = {"golden_point": None, "golden_point_by_set": {}, "sets": [], "games": [],
                           "reliability": {}, "format_log_evidence": [],
                           "note": "no Astra: score model not run (no hits, servers or winners)"}

    # --- helpers
    def lineup_at(self, t):
        return [x for x in self.lineups if t >= x["from_s"]][-1]["teams"]

    @staticmethod
    def team_in(lineup, pid):
        return next((t for t, ps in lineup.items() if pid in ps), None)

    def overview_sides(self, t, astra_near):
        """Ends from the overview: the chunk's near team (Astra) or the changeovers."""
        near = astra_near if astra_near in ("A", "B") else None
        if near is None:
            near = "A"
            for c in self.ov.get("changeovers", []):
                if t >= c["t_s"]:
                    near = c["near_team_after"]
        return {near: "near", other(near): "far"}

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

    def tracker_lineup(self, t):
        """The partner pairs the player tracker found at time t (players.json `lineups`), or None."""
        for x in ((self.tr.doc or {}).get("lineups") or []) if self.tr.ok else []:
            if x["t0"] <= t < x["t1"]:
                return x["teams"]
        return None

    # --- 1. players
    def players(self):
        out = []
        trp = (self.tr.doc or {}).get("players", {}) if self.tr.ok else {}
        defaults = {p.id: p for p in model.default_players()}
        first = self.lineups[0]["teams"]
        for d in self.ov["players"]:
            pid = d["id"]
            tp = trp.get(pid, {})
            out.append({
                "id": pid, "team": self.team_in(first, pid), "name": f"Player {pid[1:]}",
                "colour": defaults[pid].colour, "appearance": d["descriptor"].split(".")[0],
                "handedness": None,
                "ext": {"appearance_full": d["descriptor"], "start_end": d.get("start_end"),
                        "start_position": d.get("start_position"),
                        "tracker_appearance": tp.get("appearance"), "tracker_colours": tp.get("colours"),
                        "track_coverage": tp.get("coverage")},
            })
        return sorted(out, key=lambda p: p["id"])

    # --- 2/3. rallies, shots, hit events
    def build(self):
        A = self.ann["rallies"]
        rallies, shots, events = [], [], []
        prev_end = -1.0
        for idx, ar in enumerate(sorted(A, key=lambda r: r["start_s"]), start=1):
            rid = f"R{idx:03d}"
            flags = list(ar.get("flags", []))
            st, et = float(ar["start_s"]), float(ar["end_s"])
            if st < prev_end:
                flags.append("overlapped_previous_rally")
                st = prev_end + 0.01
                et = max(et, st)
            prev_end = et
            lineup = self.lineup_at(st)
            tl = self.tracker_lineup(st)
            if tl is not None:
                self.check_stats_pre["lineup_checked"] += 1
                if {frozenset(v) for v in tl.values()} != {frozenset(v) for v in lineup.values()}:
                    flags.append("lineup_tracks_contradict_astra")
                    self.report["contradictions"].append(f"{rid} ({st:.0f} s): tracker pairs {tl}, Astra line-up {lineup}")
                else:
                    self.check_stats_pre["lineup_agrees_with_tracks"] += 1
            # sides
            ov_sides = self.overview_sides(st, ar.get("near_team"))
            tr_sides, why = sides_from_tracks(self.tr, lineup, st, et)
            if tr_sides is not None:
                sides, side_src = tr_sides, "cv"
                if tr_sides != ov_sides:
                    flags.append("sides_tracks_contradict_overview")
                    self.report["contradictions"].append(
                        f"{rid} ({st:.0f} s): tracks put team A {tr_sides['A']}, overview {ov_sides['A']}")
            else:
                sides, side_src = ov_sides, "astra"
            # hits -> shots; clean up the serve sequence
            hits = sorted(ar["hits"], key=lambda h: h["t"])
            dead_hits = []
            serve_idx = [i for i, h in enumerate(hits) if h["shot_type"] == "serve"]
            for a, b in zip(serve_idx, serve_idx[1:]):
                if hits[a]["serve_result"] == "in":
                    # a serve followed by another serve was not the deciding one: a fault Astra missed
                    hits[a] = {**hits[a], "serve_result": "fault", "_fixed": True}
                    flags.append("serve_in_then_reserved_fixed_to_fault")
            keep = []
            for i, h in enumerate(hits):
                later_serve = any(j > i for j in serve_idx)
                if h["shot_type"] != "serve" and later_serve:
                    dead_hits.append(h)       # e.g. the receiver playing back a faulted serve
                    continue
                keep.append(h)
            if dead_hits:
                flags.append("dead_ball_hits_dropped")
            keep, et, trimmed, trim_note = self.trim_tail(ar, keep, st, et, lineup)
            keep, phantoms = self.filter_phantoms(ar, keep)
            if phantoms:
                flags.append("phantom_hits_dropped")
            # phantoms after the last kept hit: Astra's last hitter and end reason described them
            tail_ph = bool(keep) and any(h["t"] > keep[-1]["t"] for h in phantoms)
            if tail_ph:
                flags.append("phantom_tail_dropped")
            er_astra = ar["end_reason"]
            er_src = None
            if trimmed or tail_ph:
                if trimmed:
                    flags.append("post_point_hits_trimmed")
                # Astra's end reason described the post-point hits: take the endings pass's, else
                # the ball's outcome of the new last flight, else unknown
                E = self.endings_by_id.get(ar["id"])
                how = E.get("rule_how") if E and not E.get("already_over") else None
                fl = [f for f in self.bt.flights.get(ar["id"], []) if abs(f["t_astra"] - keep[-1]["t"]) <= 0.3]
                if how in model.END_REASONS or how in ("forced_error", "unforced_error"):
                    er_astra, er_src = how, "endings"
                elif fl and fl[0]["outcome"] in ("net", "out_back"):
                    er_astra, er_src = fl[0]["outcome"], "ball"
                else:
                    er_astra, er_src = "unknown", "fused"
            if keep and keep[0]["shot_type"] != "serve":
                flags.append("starts_without_serve")
            rshots, revents = [], []
            for k, h in enumerate(keep, start=1):
                sid = f"{rid}-S{k:02d}"
                is_serve = h["shot_type"] == "serve"
                last = k == len(keep)
                if is_serve:
                    sr = h["serve_result"]
                    outcome = {"fault": "fault", "let": "let"}.get(sr, "in")
                    if last and outcome == "in":
                        outcome = "winner" if er_astra in ("winner",) else outcome
                else:
                    outcome = "in"
                if last and not (is_serve and outcome in ("fault", "let")):
                    er = er_astra
                    outcome = ("winner" if er == "winner" else er if er in model.ERROR_OUTCOMES
                               else "unknown" if er in ERROR_REASONS or er == "unknown" else outcome)
                    if is_serve and outcome in model.ERROR_OUTCOMES:
                        outcome = "fault"
                stype = SHOT_TYPES.get(h["shot_type"], "unknown")
                prov_type = {"source": "astra", "confidence": 0.5,
                             "note": "Astra shot types are weak (fps 1, res 240)"}
                cv = None if is_serve else self.shot_cv.get((ar["id"], round(float(h["t"]), 2)))
                if cv and cv["type"] not in ("unknown", "serve") and cv["confidence"] >= self.shots_min_conf:
                    self.shot_type_stats["cv" if cv["type"] != stype else "cv_agrees"] += 1
                    prov_type = {"source": "cv", "confidence": cv["confidence"],
                                 "note": f"shots.py ({cv['reason']}); Astra said {h['shot_type']}"}
                    stype = cv["type"]
                elif not is_serve:
                    self.shot_type_stats["astra" if cv else "astra_no_cv"] += 1
                    if cv:
                        prov_type["candidates"] = {"cv": {"type": cv["type"], "confidence": cv["confidence"]}}
                ph = h.get("_phantom")
                shot = {"id": sid, "rally_id": rid, "index": k, "type": stype, "outcome": outcome,
                        "attempt": None, "fault_reason": "unknown" if outcome == "fault" else None,
                        "confidence": r3(h["confidence"]), "source": "astra",
                        "prov": {"type": prov_type, **({"phantom_score": ph["score"]} if ph else {})},
                        "ext": {"astra_type": h["shot_type"]} if stype != h["shot_type"] else {}}
                if ph:
                    shot["ext"]["phantom"] = ph
                if h.get("_fixed"):
                    shot["ext"]["serve_result_astra"] = "in"
                    shot["prov"]["outcome"] = {"source": "fused", "confidence": 0.6,
                                               "note": "Astra said in, but the server served again"}
                rshots.append(shot)
                t_hit, prov_time = self.hit_time(ar["id"], h)
                revents.append({"type": "hit", "t": t_hit, "px": None, "court": None, "z": None,
                                "rally_id": rid, "shot_id": sid, "player": h["player"], "in": None,
                                "pre_serve": None, "wall": None, "confidence": r3(h["confidence"]),
                                "source": "astra", "prov": {"time": prov_time}, "ext": {}})
            er = er_astra
            end_reason = ("error" if er in ("forced_error", "unforced_error") else er
                          if er in model.END_REASONS else "unknown")
            if et < float(ar["end_s"]) - 1e-6:
                prov_end = {"source": "fused", "confidence": 0.8, "note": trim_note}
            else:
                prov_end = None
            rally = {
                "id": rid, "index": idx, "start_t": r3(st), "end_t": r3(et), "serve_t": None,
                "server": None, "serving_team": None, "sides": sides, "teams": lineup,
                "winner_team": None, "end_reason": end_reason, "last_hitter": None,
                "score_before": None, "confidence": None, "source": "fused",
                "prov": {"end_reason": {"source": "astra", "confidence": r3(ar.get("end_confidence"))} if not er_src else
                         {"source": "cv" if er_src == "ball" else "astra" if er_src == "endings" else "fused",
                          "confidence": 0.6, "note": f"post-point or phantom hits cut; from {er_src} (Astra said {ar['end_reason']})"},
                         "sides": {"source": side_src, "confidence": 0.9 if side_src == "cv" else 0.8,
                                   "note": "player tracks" if side_src == "cv" else f"overview ({why})"},
                         "teams": {"source": "astra", "note": "line-up from the overview + stills (astra_merge)"},
                         **({"end_t": prov_end} if prov_end else {})},
                "ext": {"astra_id": ar["id"], "set": ar.get("set"), "astra_server": ar.get("server"),
                        "astra_last_hitter": ar.get("last_hitter"), "astra_end_reason": ar["end_reason"],
                        "astra_winner_team": ar.get("winner_team"),
                        "winner_team_game_fit": ar.get("winner_team_game_fit"),
                        "end_confidence": ar.get("end_confidence"), "notes": ar.get("notes"),
                        "chunks": ar.get("chunks"), "flags": flags,
                        "dead_ball_hits": [{"t": h["t"], "player": h["player"]} for h in dead_hits],
                        "dropped_hits": [{"t": h["t"], "player": h["player"], "type": h["shot_type"],
                                          "astra_confidence": h["confidence"], **h["_phantom"]}
                                         for h in phantoms],
                        "end_trim": {"astra_end_t": r3(float(ar["end_s"])), "note": trim_note,
                                     "hits": [{"t": h["t"], "player": h["player"], "type": h["shot_type"]}
                                              for h in trimmed]} if trim_note else None},
                "_hits": keep, "_shots": rshots, "_events": revents, "_ann": ar,
                "_trimmed_end": et < float(ar["end_s"]) - 1e-6,
            }
            rallies.append(rally)
        self.rallies = rallies

    # --- 1c. phantom hits (docs/PIPELINE.md "Phantom hits"; audit: data/<m>/labels/hits_audit.json)
    def filter_phantoms(self, ar, keep):
        """Score every non-serve hit for being a phantom (no racket contact at all near Astra's
        time) and drop the ones the evidence condemns. Returns (kept hits, dropped hits); every
        scored hit gets h["_phantom"] = {score, terms, reason}.

        score: a logistic over four features, fitted on the hand audit (PHANTOM_MODEL; leave-one-out
        AUC ~0.85) and shifted to the audit's uniform phantom rate:
          astra_conf   log(1.02 - Astra's confidence): Astra is less sure of phantoms
          ball_quality the ball flight that starts at the hit (docs/BALL.md quality; 0.5 without one)
          to_end_s     seconds to Astra's rally end (capped at 10): phantoms crowd the end
          post_endings 1 when the hit is > 0.4 s after the endings pass's last hit
        The score is a weight for analyses, not a verdict: on the audit no threshold drops more
        phantoms than real hits, so the score alone drops nothing (PHANTOM_DROP_SCORE = 1).
        Drop rule (the one the audit supports): a hit at least PHANTOM_POST_S after the endings
        pass's last hit (endings confidence >= PHANTOM_POST_CONF, the point ended inside its clip).
        trim_tail already cuts such hits when they are > 1.5 s after it at confidence >= 0.7 and on
        the right team; this catches the rest (lower confidence, a team mismatch, 1.3-1.5 s)."""
        ts = self.trim_stats
        aid = ar["id"]
        E = self.endings_by_id.get(aid)
        ok = bool(E) and not E.get("already_over") and E.get("ended_in_clip") is not False
        e_last = E.get("t_last_hit") if ok and isinstance(E.get("t_last_hit"), (int, float)) else None
        e_conf = (E.get("confidence") or 0) if e_last is not None else 0
        fl = {round(float(f["t_astra"]), 2): f for f in self.bt.flights.get(aid, [])}
        M = PHANTOM_MODEL
        out, dropped = [], []
        for h in keep:
            if h["shot_type"] == "serve":
                out.append(h)
                continue
            f = fl.get(round(float(h["t"]), 2))
            after = h["t"] - e_last if e_last is not None else None
            x = {"astra_conf": math.log(max(1e-3, 1.02 - float(h.get("confidence") or 0.5))),
                 "ball_quality": float(f["quality"]) if f and f.get("quality") is not None else 0.5,
                 "to_end_s": min(10.0, float(ar["end_s"]) - h["t"]),
                 "post_endings": 1.0 if after is not None and after > 0.4 else 0.0}
            z = M["bias"] + sum(M["w"][k] * (x[k] - M["mu"][k]) / M["sd"][k] for k in x)
            score = 1 / (1 + math.exp(-z))
            reason = None
            if after is not None and after >= PHANTOM_POST_S and e_conf >= PHANTOM_POST_CONF:
                reason = f"{after:.2f} s after the endings pass's last hit ({e_last} s, confidence {e_conf})"
            elif score >= PHANTOM_DROP_SCORE:
                reason = f"phantom score {score:.2f}"
            h["_phantom"] = {"score": r3(score), "terms": {k: r3(v) for k, v in x.items()}, "reason": reason}
            ts["phantom_scored"] += 1
            ts["phantom_score_ge_0.5"] += score >= 0.5
            if reason:
                dropped.append(h)
                ts["phantom_dropped"] += 1
            else:
                out.append(h)
        return out, dropped

    def hit_time(self, aid, h):
        """The best hit time: the ball tracker's refined time (the start of the flight from this
        hit, docs/BALL.md) when that flight's quality is >= HIT_TIME_MIN_Q, else Astra's. On the
        audit the ball time is within 0.1 s of the visible contact for 59 % of real hits (Astra 35 %),
        median error 0.06 s (Astra 0.2 s). Returns (t, prov.time)."""
        f = next((f for f in self.bt.flights.get(aid, []) if abs(float(f["t_astra"]) - h["t"]) <= 0.01), None)
        if f and (f.get("quality") or 0) >= HIT_TIME_MIN_Q and abs(f["t0"] - h["t"]) <= 0.55:
            self.trim_stats["hit_time_ball"] += 1
            return r3(f["t0"]), {"source": "cv", "confidence": r3(f["quality"]), "astra_t": r3(h["t"]),
                                 "note": f"ball flight {f['id']} start ({f['t0'] - h['t']:+.2f} s from Astra)"}
        self.trim_stats["hit_time_astra"] += 1
        return r3(h["t"]), {"source": "astra", "confidence": 0.5, "astra_t": r3(h["t"]),
                            "note": "Astra's time (no ball flight of quality >= %.1f)" % HIT_TIME_MIN_Q}

    # --- 1b. post-point hits and the rally end
    def trim_tail(self, ar, keep, st, et, lineup):
        """The full-match Astra pass often runs on past the end of the point (players knocking the
        ball back). Find where the point ended and cut the hits after it. The ball tracker's
        net/out outcomes mid-rally are often wrong (glass play read as out), so the ball alone
        only marks candidates; the endings pass decides:
          * endings has a last hit (confidence >= 0.7, ended in its clip): hits more than 1.5 s
            after it are post-point (the kept last hit must be on endings' last-hitter team). A
            ball net/out flight whose hit is within 1.5 s of endings' last hit pins the cut.
          * endings says the point was already over when its clip started (window_s[0]): hits
            from window_s[0] on are post-point; the cut is at the last ball net/out flight before
            it if there is one, else just before window_s[0].
        The rally end becomes the point-ending contact + 1.5 s (the ball's net/out contact, the
        terminal flight's fitted span, or endings' end time + 0.5 s), never later than Astra's end
        and never earlier than the last kept hit + 1.5 s. Returns (keep, end_t, trimmed hits, note)."""
        ts = self.trim_stats
        aid = ar["id"]
        E = self.endings_by_id.get(aid)
        over = bool(E and E.get("already_over") and E.get("window_s"))
        win0 = E["window_s"][0] if over else None
        e_last = E.get("t_last_hit") if E and not over and E.get("ended_in_clip") is not False else None
        e_ok = isinstance(e_last, (int, float)) and (E.get("confidence") or 0) >= TRIM_ENDINGS_CONF
        flights = [f for f in self.bt.flights.get(aid, []) if (f.get("quality") or 0) >= BALL_MIN_CONF]
        hit_t = [h["t"] for h in keep]
        cand = []                         # (hit index, flight): ball net/out flights with hits after
        for f in flights:
            if f["outcome"] not in POINT_ENDING_OUTCOMES or f.get("terminal") or f.get("shot_type") == "serve":
                continue
            j = next((i for i, t in enumerate(hit_t) if abs(t - f["t_astra"]) <= 0.3), None)
            if j is not None and j < len(keep) - 1:
                cand.append((j, f))
        cut, how, end_contact = None, None, None
        chain_t1 = lambda f: ((f.get("chain") or {}).get("T") or [f["t0"], f["t1"]])[1]
        if e_ok:
            later = [i for i, t in enumerate(hit_t) if t > e_last + TRIM_PHANTOM_S]
            nearest = min(range(len(hit_t)), key=lambda i: abs(hit_t[i] - e_last)) if hit_t else None
            pin = [(j, f) for j, f in cand if j == nearest and abs(e_last - hit_t[j]) <= TRIM_PHANTOM_S
                   and E.get("last_hitter_team") in (None, self.team_in(lineup, keep[j]["player"]))]
            ts["ball_net_out_mid_rally_disputed_by_endings"] += len(cand) - len(pin)
            if pin:
                cut, f = pin[-1]
                how, end_contact = f"ball flight {f['id']} {f['outcome']}, endings' last hit at {e_last} s", chain_t1(f)
                ts["cut_by_ball_and_endings"] += 1
            elif later and later[0] > 0:
                j = later[0] - 1
                if E.get("last_hitter_team") in (None, self.team_in(lineup, keep[j]["player"])):
                    cut, how = j, f"endings' last hit at {e_last} s"
                    ts["cut_by_endings"] += 1
                else:
                    ts["endings_cut_team_mismatch"] += 1
        elif over:
            before = [(j, f) for j, f in cand if hit_t[j] < win0]
            ts["ball_net_out_mid_rally_disputed_by_endings"] += len(cand) - len(before)
            if before:
                cut, f = before[-1]
                how, end_contact = f"ball flight {f['id']} {f['outcome']}; endings: over before {win0} s", chain_t1(f)
                ts["cut_by_ball_and_endings"] += 1
            else:
                prior = [i for i, t in enumerate(hit_t) if t < win0]
                if prior and prior[-1] < len(keep) - 1:
                    cut, how = prior[-1], f"endings: point over before its clip at {win0} s"
                    end_contact = win0 - POST_POINT_S + 0.5
                    ts["cut_by_endings_already_over"] += 1
        elif cand:
            ts["ball_net_out_mid_rally_no_endings"] += 1
        trimmed = keep[cut + 1:] if cut is not None else []
        keep = keep[:cut + 1] if cut is not None else keep
        last_hit = keep[-1]["t"] if keep else st
        if end_contact is None:
            term = flights[-1] if flights and flights[-1].get("terminal") \
                and abs(flights[-1]["t_astra"] - last_hit) <= 0.3 else None
            if term is not None:
                end_contact = term["t1"]
                how = how or f"ball: terminal flight {term['id']} ({term['outcome']})"
            elif e_ok and isinstance(E.get("t"), (int, float)):
                end_contact = E["t"] - 1.0      # endings' t_end, at 4 fps: keep 0.5 s after it
                how = how or "endings: end time"
        new_et = et
        if end_contact is not None:
            new_et = min(et, max(end_contact + POST_POINT_S, last_hit + POST_POINT_S))
        if trimmed:
            ts["rallies_hits_trimmed"] += 1
            ts["hits_trimmed"] += len(trimmed)
        note = None
        if new_et < et - 0.05:
            ts["rallies_end_trimmed"] += 1
            ts["seconds_trimmed"] += et - new_et
            note = f"end {et:.2f} -> {new_et:.2f} s; {how}"
        if trimmed:
            note = f"{len(trimmed)} post-point hits cut; " + (note or how)
        return keep, (r3(new_et) if note else et), trimmed, note

    # --- summaries (what normalise derives) + the hitter sanity checks
    def summaries_and_checks(self):
        stats = Counter(self.check_stats_pre)
        for r in self.rallies:
            lineup, sides, flags = r["teams"], r["sides"], r["ext"]["flags"]
            serves = [(s, e) for s, e in zip(r["_shots"], r["_events"]) if s["type"] == "serve"]
            if serves:
                r["serve_t"], r["server"] = serves[-1][1]["t"], serves[-1][1]["player"]
            else:
                st = r["ext"]["astra_server"]
                r["server"] = st if st in ("P1", "P2", "P3", "P4") else None
            r["serving_team"] = self.team_in(lineup, r["server"]) if r["server"] else None
            r["last_hitter"] = r["_events"][-1]["player"] if r["_events"] else None
            # alternation: consecutive live-ball hits must change team
            live = [(s, e) for s, e in zip(r["_shots"], r["_events"]) if s["outcome"] not in ("fault", "let")]
            for (s0, e0), (s1, e1) in zip(live, live[1:]):
                if self.team_in(lineup, e0["player"]) == self.team_in(lineup, e1["player"]):
                    flags.append("same_team_consecutive_hits")
                    e1["confidence"] = r3((e1["confidence"] or 0.5) * 0.6)
                    e1["prov"].setdefault("player", {}).update(
                        confidence=e1["confidence"], warning="same team as the previous hit (alternation broken)")
                    stats["alternation_breaks"] += 1
            # contact position + side-of-net check
            for s, e in zip(r["_shots"], r["_events"]):
                stats["hits"] += 1
                pos = self.tr.at(e["player"], e["t"])
                if pos is None:
                    continue
                x, y, i = pos
                stats["hits_with_position"] += 1
                pl = self.tr.p[e["player"]]
                e["court"] = [round(x, 2), round(y, 2)]
                bx, by, bw, bh = (pl[k][i] for k in ("bx", "by", "bw", "bh"))
                if None not in (bx, by, bw, bh):
                    e["px"] = [round(bx + bw / 2, 1), round(by + bh, 1)]
                e["prov"]["court"] = {"source": "cv", "confidence": r3(pl["conf"][i]),
                                      "note": "hitter's feet from the player tracks at the hit time"}
                e["source"] = "fused"
                exp = sides.get(self.team_in(lineup, e["player"]))
                wrong = (exp == "near" and y > SIDE_MARGIN) or (exp == "far" and y < -SIDE_MARGIN)
                if wrong:
                    stats["hitter_wrong_side"] += 1
                    flags.append("hitter_on_wrong_side_of_net")
                    e["confidence"] = r3((e["confidence"] or 0.5) * 0.5)
                    e["prov"].setdefault("player", {}).update(
                        confidence=e["confidence"],
                        warning=f"tracks put {e['player']} at y={y:.1f} m, but the team is on the {exp} half")
                    self.report["contradictions"].append(
                        f"{r['id']} {s['id']} t={e['t']:.1f}: {e['player']} tracked at y={y:+.1f} m, "
                        f"team on the {exp} half")
                if s["type"] == "serve" and abs(y) < 5.0:
                    flags.append("server_not_behind_service_line")
                    stats["server_not_back"] += 1
        self.check_stats = stats

    # --- 4. serve geometry: who served from which side (players.json at the serve)
    def serve_geometry(self):
        """Per rally the serve observations for the score model (r["_serve"]):
        server_obs   the deeper player of the serving team (Astra's team is reliable; the server
                     stands behind the baseline, the partner at the net) when one teammate is >= 1 m
                     deeper, else Astra's server;
        side         'deuce' (the server's right) or 'ad', from the server's x relative to the
                     partner's, oriented per end (near: right = +x; far: right = -x), combined with
                     Astra's serve_side_camera (camera left/right, flipped for the far end);
        side_rel     P(side is right): Bayes combination of the two observations' reliabilities."""
        stats = Counter()
        for r in self.rallies:
            ar, lineup = r["_ann"], r["teams"]
            t = r["serve_t"] or ar.get("serve_t") or (r["start_t"] + 1.0)
            team = r["serving_team"]
            g = {"t": r3(t), "server_obs": r["server"], "side": None, "side_rel": None, "side_cat": None,
                 "geo_side": None, "astra_side": None, "depth_gap_m": None, "d_m": None}
            geo_rel = None
            if team in lineup and self.tr.ok:
                a, b = lineup[team]
                pa, pb = self.tr.median_xy(a, t - 0.8, t), self.tr.median_xy(b, t - 0.8, t)
                if pa and pb:
                    gap = abs(pa[1]) - abs(pb[1])
                    g["depth_gap_m"] = r3(abs(gap))
                    if abs(gap) >= SERVE_DEPTH_GAP:
                        srv, strong = (a if gap > 0 else b), True
                        g["server_obs"] = srv
                        stats["server_by_depth"] += 1
                        if srv != r["server"]:
                            stats["server_depth_differs_from_hit"] += 1
                    else:
                        srv, strong = (r["server"] if r["server"] in (a, b) else None), False
                    if srv:
                        ps, pm = (pa, pb) if srv == a else (pb, pa)
                        o = 1.0 if ps[1] < 0 else -1.0
                        d = o * (ps[0] - pm[0])
                        g["d_m"] = r3(d)
                        g["geo_side"] = "deuce" if d > 0 else "ad"
                        geo_rel = 0.95 if strong and abs(d) >= 1.5 else 0.75
            cam = ar.get("serve_side_camera")
            end = r["sides"].get(team) if team else None
            if cam in ("left", "right") and end in ("near", "far"):
                g["astra_side"] = "deuce" if (cam == "right") == (end == "near") else "ad"
            gs, asd = g["geo_side"], g["astra_side"]
            if gs and asd:
                ra = ASTRA_SIDE_REL
                if gs == asd:
                    p = geo_rel * ra / (geo_rel * ra + (1 - geo_rel) * (1 - ra))
                    g["side"], g["side_rel"] = gs, min(SIDE_REL_CAP, p)
                    g["side_cat"] = "agree" if geo_rel >= 0.9 else "agree_weak"
                    stats["side_agree"] += 1
                else:
                    pg = geo_rel * (1 - ra) / (geo_rel * (1 - ra) + (1 - geo_rel) * ra)
                    g["side"], g["side_rel"] = (gs, pg) if pg >= 0.5 else (asd, 1 - pg)
                    g["side_cat"] = "disagree"
                    stats["side_disagree"] += 1
            elif gs:
                g["side"], g["side_rel"] = gs, geo_rel
                g["side_cat"] = "tracks_only"
                stats["side_geo_only"] += 1
            elif asd:
                g["side"], g["side_rel"] = asd, ASTRA_SIDE_REL
                g["side_cat"] = "astra_only"
                stats["side_astra_only"] += 1
            else:
                stats["side_none"] += 1
            g["side_rel"] = r3(g["side_rel"])
            r["_serve"] = g
        self.serve_stats = stats

    # --- 5. winner evidence
    def match_ending(self, r):
        """The endings.json record for a rally: by Astra rally id, else by time near the rally end."""
        if not self.endings:
            return None
        aid = r["ext"]["astra_id"]
        for e in self.endings:
            if e["id"] == aid:
                return e
        c = [e for e in self.endings if isinstance(e["t"], (int, float))
             and r["start_t"] - 1.0 <= e["t"] <= r["end_t"] + 3.0]
        return min(c, key=lambda e: abs(e["t"] - r["end_t"])) if c else None

    def rule_winner(self, lineup, last_hitter, end_reason, serving_team):
        """The winner implied by (last hitter, end reason): winner -> the hitter's team; net, out,
        forced or unforced error -> the other team; double fault -> the receivers."""
        lt = self.team_in(lineup, last_hitter) if last_hitter else None
        if end_reason == "winner":
            return lt
        if end_reason in ERROR_REASONS or (end_reason or "").startswith("out"):
            return other(lt)
        if end_reason == "double_fault":
            return other(serving_team)
        return None

    # outcome of the rally's last flight -> does the last hitter win? (docs/BALL.md flights[].outcome)
    FLIGHT_HITTER_WINS = {"in": True, "net": False, "out_back": False, "out_left": False,
                          "out_right": False, "fault_long": False, "fault_box": False}

    def ball_ending(self, r):
        """Winner evidence from the ball tracker's last flight of the rally: `in` on a terminal
        flight (first bounce in, not returned) -> the hitter's team won; net, out or a serve fault
        -> the other team. Only when the flight starts at the rally's last hit (within 0.5 s) and
        its quality is >= 0.5. Returns (team, stated confidence, note) or None."""
        fl = self.bt.flights.get(r["ext"]["astra_id"])
        if not fl or not r["_events"]:
            return None
        last = r["_events"][-1]
        f = min(fl, key=lambda f: abs(f["t_astra"] - last["t"]))
        wins = self.FLIGHT_HITTER_WINS.get(f["outcome"])
        # the flight from the last kept hit: terminal, or a net/out flight whose later hits were cut
        ends = f.get("terminal") or (r.get("_trimmed_end") and f["outcome"] in POINT_ENDING_OUTCOMES)
        if wins is None or not ends or (f.get("quality") or 0) < BALL_MIN_CONF \
                or abs(f["t_astra"] - last["t"]) > 0.3:
            return None
        team = self.team_in(r["teams"], last["prov"].get("player", {}).get("astra_player") or last["player"])
        if team is None:
            return None
        # stated confidence from the fit: quality, and the margin over the next contact sequence
        c = min(0.85, 0.5 + 0.35 * f["quality"] * min(1.0, (f.get("margin") or 0) / 50.0))
        return (team if wins else other(team)), c, f"last flight {f['id']}: {f['outcome']} (quality {f['quality']:.2f})"

    def evidence(self):
        """Per rally the winner evidence sources r["_src"] = [(source, pick, stated confidence)]:
          astra    the chunk answer: the (last hitter, end reason) rule, else its winner_team; when
                   the two disagree the source is dropped (it contradicts itself)
          endings  the targeted endings pass (endings.json): its winner, else its own rule
          ball     the ball tracker's outcome of the rally's last flight (ball_ending)
        and the prior that the rally is not a point (q_skip). Source reliabilities are calibrated
        against the score model (score())."""
        stats = Counter()
        for r in self.rallies:
            lineup, flags = r["teams"], r["ext"]["flags"]
            # the chunk answer's own last hitter (the endings pass may have changed the player)
            astra_last = r["_events"][-1]["prov"].get("player", {}).get("astra_player") if r["_events"] else None
            post_point = "post_point_hits_trimmed" in flags or "phantom_tail_dropped" in flags
            # after cutting post-point hits Astra's last hitter and end reason describe those hits:
            # only its winner_team is kept, with less weight
            rule = None if post_point else self.rule_winner(
                lineup, astra_last or r["last_hitter"], r["ext"]["astra_end_reason"], r["serving_team"])
            astra = r["ext"]["astra_winner_team"] if r["ext"]["astra_winner_team"] in ("A", "B") else None
            conf = r["ext"]["end_confidence"] or 0.5
            if "last_hitter_differs_from_last_hit" in flags or post_point:
                conf *= 0.85
            src = []
            if rule is not None and astra is not None and rule != astra:
                flags.append("astra_winner_contradicts_end_reason")
            elif rule or astra:
                src.append(("astra", rule or astra, conf))
            astra_pick = src[0][1] if src else None
            be = self.ball_ending(r)
            if be is not None:
                src.append(("ball", be[0], be[1]))
                r["ext"]["ball_ending"] = {"winner": be[0], "confidence": r3(be[1]), "note": be[2]}
                stats["ball_endings"] += 1
                if astra_pick and astra_pick != be[0]:
                    stats["ball_disagree_astra"] += 1
            end = self.match_ending(r)
            e_pick = None
            if end is not None:
                stats["endings_matched"] += 1
                e_pick = end["winner"]
                if e_pick is None and end["last_hitter"]:
                    e_pick = self.rule_winner(lineup, end["last_hitter"], end["rule_how"], r["serving_team"])
                usable = end["ended_in_clip"] is not False and end["already_over"] is not True
                if e_pick and usable:
                    c = end["confidence"] if end["confidence"] is not None else 0.6
                    if end["consistent"] is False:      # its end type, last hitter and winner disagree
                        c *= 0.6
                        stats["endings_self_inconsistent"] += 1
                    src.append(("endings", e_pick, c))
                    stats["endings_with_winner"] += 1
                    if astra_pick and astra_pick != e_pick:
                        stats["endings_disagree_astra"] += 1
                r["ext"]["ending"] = {k: end[k] for k in ("winner", "last_hitter", "how", "confidence",
                                                          "consistent", "evidence")}
            q = 0.03
            n_live = sum(1 for sh in r["_shots"] if sh["outcome"] not in ("fault", "let"))
            end_ok = end is not None and end["ended_in_clip"] is not False and end["already_over"] is not True
            if r["end_reason"] == "let" or (end_ok and (end["how"] or "").lower() in ("let", "not_a_point", "no_point")):
                q, src = 0.9, []
            elif n_live <= 1 and r["end_reason"] not in ("winner", "double_fault"):
                q = 0.25
            elif not src:
                q = 0.1
            if "cut_by_chunk_edge" in flags or "starts_without_serve" in flags:
                q = max(q, 0.12)
            r["_src"] = src
            r["_q_skip"] = q
            r["prov"]["winner_team"] = {"source": "fused", "candidates": {
                "rule": rule, "astra": astra, "endings": e_pick, "game_fit": r["ext"]["winner_team_game_fit"]}}
        self.evidence_stats = stats

    # --- adjudication: targeted Astra answers to the score model's open questions
    ADJ_MAX_REL = 0.97      # cap on an adjudicated winner's reliability (its own confidence)

    def adjudication(self):
        """data/<m>/astra/adjudication.json (pipeline/astra_adjudicate.py). Keys are fuse rally
        ids; each answer is matched to the rally its window overlaps most (ids can shift between
        runs), and the id is the tie-break. Returns {rally id: {"winner": (team, conf) | None,
        "real": (bool, conf) | None, "no_missed_before": conf | None, "note": str}}."""
        out = {}
        if not self.adj:
            return out
        def match(key, win):
            best, ov = None, 0.0
            if win:
                for r in self.rallies:
                    o = min(win[1], r["end_t"]) - max(win[0], r["start_t"])
                    if o > ov or (o == ov and o > 0 and r["id"] == key):
                        best, ov = r, o
            return best or next((r for r in self.rallies if r["id"] == key), None)
        def answer(key, a, src):
            r = match(key, a.get("window_s"))
            if r is None:
                return
            d = out.setdefault(r["id"], {"winner": None, "real": None, "no_missed_before": None, "note": []})
            real = a.get("is_real_point")
            if real in ("yes", "no"):
                d["real"] = (real == "yes", float(a.get("confidence") or 0.5))
            pts = a.get("points") or []
            if real == "yes" and len(pts) == 1 and pts[0].get("winner_team") in ("A", "B"):
                d["winner"] = (pts[0]["winner_team"], float(pts[0].get("confidence") or a.get("confidence") or 0.5))
            d["note"].append(f"{src} {key}")
        for k, a in sorted((self.adj.get("q1_set1_game2_winners") or {}).items()):
            answer(k, a, "q1")
        for k, a in sorted((self.adj.get("q3_real_points") or {}).items()):
            answer(k, a, "q3")
        r2 = (self.adj.get("round2") or {}).get("rallies") or {}
        for k, a in sorted(r2.items()):
            r = match(k, a.get("window_s"))
            if r is None or a.get("is_real_point") != "yes" or a.get("winner_team") not in ("A", "B"):
                continue
            c = float(a.get("confidence") or 0.5)
            weak = c < ADJ_R2_WEAK_CONF and bool(ADJ_R2_WEAK_HOW.search(a.get("how") or ""))
            if weak:                           # bounce-then-glass and glass-first look alike at 2.5 fps
                c = 0.5 + (c - 0.5) * ADJ_R2_WEAK_SHRINK
            d = out.setdefault(r["id"], {"winner": None, "real": None, "no_missed_before": None, "note": []})
            d["round2"] = {"winner": a["winner_team"], "confidence": r3(c), "stated": a.get("confidence"),
                           "weak_glass_or_lob": weak, "flipped": bool(a.get("flipped")),
                           "winner_before": a.get("winner_before"), "how": a.get("how")}
            d["note"].append(f"round2 {k}")
        for k, a in sorted((self.adj.get("q2_missing_points") or {}).items()):
            r = match(k, None)
            if r is None or a.get("missing_point_played") is not False:
                continue
            c = min(float(s.get("confidence") or 0.5) for s in a.get("segments") or [{}])
            out.setdefault(r["id"], {"winner": None, "real": None, "no_missed_before": None, "note": []})
            out[r["id"]]["no_missed_before"] = c
            out[r["id"]]["note"].append(f"q2 {k}")
        return out

    def apply_adjudication(self):
        """Adjudicated answers are the highest-weight evidence: a winner enters as the source
        `adjudication` with its own confidence as reliability (not re-calibrated); a non-point sets
        q_skip = 1 - 0.01 (1 - conf) and drops the winner sources; a real point sets q_skip =
        0.01 (1 - conf); 'no point was missed' scales the gap's missed-point prior by 1 - conf."""
        st = Counter()
        for rid, d in sorted(self.adjudication().items()):
            r = self._rally(rid)
            r["ext"]["adjudication"] = {"winner": d["winner"][0] if d["winner"] else None,
                                        "winner_confidence": d["winner"][1] if d["winner"] else None,
                                        "is_real_point": d["real"][0] if d["real"] else None,
                                        "real_confidence": d["real"][1] if d["real"] else None,
                                        "no_missed_point_before": d["no_missed_before"],
                                        "answers": d["note"]}
            if d["real"] is not None:
                real, c = d["real"]
                if real:
                    r["_q_skip"] = min(r["_q_skip"], 0.01 * (1 - c))
                    st["adjudicated_real_points"] += 1
                else:
                    r["_q_skip"] = 1 - 0.01 * (1 - c)
                    r["_src"] = []
                    st["adjudicated_not_points"] += 1
            if d["winner"] is not None and (d["real"] is None or d["real"][0]):
                team, c = d["winner"]
                r["_src"] = [x for x in r["_src"] if x[0] != "adjudication"] + [("adjudication", team, c)]
                r["prov"]["winner_team"]["candidates"]["adjudication"] = team
                st["adjudicated_winners"] += 1
                others = {x[1] for x in r["_src"] if x[0] != "adjudication"}
                if others and team not in others:
                    st["adjudicated_winner_against_all_sources"] += 1
                elif len(others) > 1:
                    st["adjudicated_winner_settles_conflict"] += 1
            if d.get("round2") and (d["real"] is None or d["real"][0]):
                a2 = d["round2"]
                r["ext"]["adjudication"]["round2"] = a2
                r["_src"] = [x for x in r["_src"] if x[0] != "adj_r2"] + [("adj_r2", a2["winner"], a2["confidence"])]
                r["prov"]["winner_team"]["candidates"]["adj_r2"] = a2["winner"]
                st["round2_winners"] += 1
                st["round2_weak_glass_or_lob"] += a2["weak_glass_or_lob"]
            if d["no_missed_before"] is not None:
                r["_missed_scale"] = 1 - d["no_missed_before"]
                st["adjudicated_no_missed_gaps"] += 1
        self.adj_stats = st

    @staticmethod
    def conf_bin(c):
        return "lo" if c < 0.6 else "mid" if c < 0.75 else "hi"

    def p_a(self, r, rel):
        """P(winner = A | evidence): independent sources combined as log-odds."""
        llr = 0.0
        for name, pick, c in r["_src"]:
            a = min(self.ADJ_MAX_REL, c) if name == "adjudication" else rel[(name, self.conf_bin(c))]
            llr += (1 if pick == "A" else -1) * math.log(a / (1 - a))
        return 1 / (1 + math.exp(-llr))

    # --- 6. score model
    def set_windows(self):
        """Rallies per set and the dead time that opens/closes each set (set breaks are the
        changeovers marked set_break; the first set opens at the warm-up end). With phases, only
        match-phase rallies, and a set also closes at the end of its match phase."""
        if self.phases:
            return self.phase_set_windows()
        cos = [c for c in (self.cfg.get("changeovers") or []) if c.get("set_break") is not False]
        sets = {}
        for r in self.rallies:
            sets.setdefault(r["ext"]["set"] or 1, []).append(r)
        ids = sorted(sets)
        t_first = self.ov.get("warmup_end_s") or 0.0
        t_last = self.ov.get("match_end_s") or self.source["duration"]
        out = []
        for i, sid in enumerate(ids):
            rs = sets[sid]
            t_open = t_first if i == 0 else (cos[i - 1]["t_to"] if i - 1 < len(cos) else rs[0]["start_t"])
            t_close = cos[i]["t_from"] if i < len(cos) else t_last
            t_open, t_close = min(t_open, rs[0]["start_t"]), max(t_close, rs[-1]["end_t"])
            out.append({"set": sid, "rallies": rs, "lineup": rs[0]["teams"],
                        "open": (rs[0]["start_t"] - t_open, self.uncovered_s(t_open, rs[0]["start_t"])),
                        "close": (t_close - rs[-1]["end_t"], self.uncovered_s(rs[-1]["end_t"], t_close)),
                        "last": i == len(ids) - 1, "at_break": i < len(cos), "ends_match": False,
                        "phase": None, "t0": t_open, "t1": t_close})
        return out

    def set_breaks_in(self, ph):
        """The set-break changeovers inside a match phase, in time order."""
        cos = [c for c in (self.cfg.get("changeovers") or []) if c.get("set_break") is not False]
        return sorted((c for c in cos if ph["t0"] < c["t_from"] and c["t_to"] < ph["t1"]), key=lambda c: c["t_to"])

    def assign_phases(self):
        """rally.phase from match_config phases (the phase the rally starts in) and ext.set = the
        set within the match phases (set-break changeovers inside a match phase; sets count on
        across match phases). Without phases nothing changes (every rally is the match)."""
        if not self.phases:
            return
        n_before = 0
        spans = []          # (t0, t1, first set number, set breaks) per match phase
        for ph in self.phases:
            if ph["kind"] == "match":
                brk = self.set_breaks_in(ph)
                spans.append((ph, n_before + 1, brk))
                n_before += len(brk) + 1
        stats = Counter()
        for r in self.rallies:
            ph = C.phase_at(self.phases, r["start_t"])
            r["phase"] = ph["kind"]
            stats[ph["kind"]] += 1
            r["ext"]["astra_set"] = r["ext"].get("set")
            r["ext"]["set"] = None
            for mph, first, brk in spans:
                if mph is ph:
                    r["ext"]["set"] = first + sum(r["start_t"] >= c["t_to"] for c in brk)
        self.phase_stats = stats

    def phase_set_windows(self):
        out = []
        match_phases = [ph for ph in self.phases if ph["kind"] == "match"]
        for pi, ph in enumerate(match_phases):
            brk = self.set_breaks_in(ph)
            sets = {}
            for r in self.scored:
                if ph["t0"] <= r["start_t"] < ph["t1"] or C.phase_at(self.phases, r["start_t"]) is ph:
                    sets.setdefault(r["ext"]["set"], []).append(r)
            ids = sorted(sets)
            first = ids[0] if ids else 1
            for sid in ids:
                rs = sets[sid]
                i = sid - first                     # sets before it in this phase
                t_open = ph["t0"] if i == 0 else brk[i - 1]["t_to"]
                t_close = brk[i]["t_from"] if i < len(brk) else ph["t1"]
                t_open, t_close = min(t_open, rs[0]["start_t"]), max(t_close, rs[-1]["end_t"])
                ends = i >= len(brk)
                out.append({"set": sid, "rallies": rs, "lineup": rs[0]["teams"],
                            "open": (rs[0]["start_t"] - t_open, self.uncovered_s(t_open, rs[0]["start_t"])),
                            "close": (t_close - rs[-1]["end_t"], self.uncovered_s(rs[-1]["end_t"], t_close)),
                            "last": ends and pi == len(match_phases) - 1, "at_break": not ends,
                            "ends_match": ends and bool(ph.get("complete")), "phase": ph,
                            "t0": t_open, "t1": t_close})
        return out

    def set_end_prior(self, w):
        """(P(set ends unfinished), closing gap informative) for one set window. With match_config
        `set_breaks_complete: true` the players changed ends at a set break because the set was over:
        a set that closes at a set break must be complete, and its closing dead time (last rally ->
        changeover) is evidence about missed points like any other gap."""
        if w["at_break"] and self.cfg.get("set_breaks_complete"):
            return P_UNFINISHED_COMPLETE, True
        if w.get("ends_match"):
            # the match phase is `complete`: the match was played to its end, so its last set is finished
            return P_UNFINISHED_COMPLETE, bool(self.cfg.get("set_breaks_complete"))
        return (P_UNFINISHED_LAST if w["last"] else P_UNFINISHED), False

    def observations(self, rs, rel):
        obs = []
        for j, r in enumerate(rs):
            g = r["_serve"]
            prev_end = rs[j - 1]["end_t"] if j else r["start_t"]
            obs.append(SM.Obs(p_a=self.p_a(r, rel), server=g["server_obs"],
                              server_rel=rel["server:right"], server_mate=rel["server:partner"],
                              side=g["side"], side_rel=rel["side:" + g["side_cat"]] if g["side"] else 0.5,
                              q_skip=r["_q_skip"], missed_scale=r.get("_missed_scale", 1.0),
                              gap_s=r["start_t"] - prev_end, uncovered_s=self.uncovered_s(prev_end, r["start_t"])))
        return obs

    def fit_match(self, windows, goldens, rel, orders=None):
        """The score model over every set (goldens: the scoring format per set); `orders` (one list
        per set) restricts the service orders. A match phase that is `complete` (match_config
        phases) constrains who won its sets: each set is fitted conditioned on either winner and
        only the set-winner sequences of a finished best-of-N match are combined
        (score_model.match_outcomes); the most probable one is used, the others are reported."""
        def fit(i, w, ew=None):
            p_unf, close_inf = self.set_end_prior(w)
            return SM.fit_set(self.observations(w["rallies"], rel), w["lineup"], goldens[i], w["open"], w["close"],
                              p_unf, orders[i] if orders else None, close_informative=close_inf, end_weights=ew)

        groups = {}         # id(match phase) -> window indices, for complete match phases
        for i, w in enumerate(windows):
            if w.get("phase") is not None and w["phase"].get("complete"):
                groups.setdefault(id(w["phase"]), []).append(i)
        if not groups:
            return self.assemble(windows, [fit(i, w) for i, w in enumerate(windows)])
        cond = {}           # window index -> {"A": fits, "B": fits}
        fits = [None] * len(windows)
        for i, w in enumerate(windows):
            if any(i in g for g in groups.values()):
                cond[i] = {"A": fit(i, w, (1.0, 0.0)), "B": fit(i, w, (0.0, 1.0))}
            else:
                fits[i] = fit(i, w)
        options = []        # per group: [(window indices, outcome)]
        for idx in groups.values():
            ph = windows[idx[0]]["phase"]
            best_of = int(((ph.get("format") or {}).get("best_of")) or 3)
            outs = SM.match_outcomes(len(idx), best_of)
            known = ph.get("result")
            if known and outs:
                # the players' own result (match_config phases[].result) is a hard constraint
                outs = [o for o in outs if SM.outcome_matches(o, known)]
                if not outs:
                    raise SystemExit(f"fuse: match_config result {known} is not possible for {len(idx)} sets "
                                     f"of a finished best-of-{best_of} match")
            if not outs:    # the phase holds more or fewer sets than a finished match can: no constraint
                note = (f"match phase at {ph['t0']} s: {len(idx)} sets cannot be a finished "
                        f"best-of-{best_of} match; set winners left unconstrained")
                if note not in self.report["notes"]:
                    self.report["notes"].append(note)
                outs = [tuple(x) for x in itertools.product("AB", repeat=len(idx))]
            options.append([(idx, o) for o in outs])
        results = []
        for combo in itertools.product(*options):
            fl = list(fits)
            for idx, o in combo:
                for i, team in zip(idx, o):
                    fl[i] = cond[i][team]
            results.append((combo, self.assemble(windows, fl)))
        z = SM.lse([r["log_evidence"] for _, r in results])
        best_combo, res = max(results, key=lambda cr: cr[1]["log_evidence"])
        res["log_evidence"] = z         # the evidence of the match, summed over its possible outcomes
        res["outcomes"] = sorted(({"sets": [t for _, o in combo for t in o],
                                   "p": math.exp(r["log_evidence"] - z)} for combo, r in results),
                                 key=lambda d: -d["p"])

        def lz(f):
            return SM.lse([x.log_z for x in f.values()])
        # each set on its own (no match constraint): P(A won it | that set's evidence, finished)
        res["independent_p_won_a"] = {windows[i]["set"]: 1 / (1 + math.exp(min(700, lz(c["B"]) - lz(c["A"]))))
                                      for i, c in cond.items()}
        return res

    @staticmethod
    def assemble(windows, fits):
        chosen, weights, total = SM.combine_sets(fits, [w["lineup"] for w in windows])
        post = [SM.mixed_posterior(f, wt) for f, wt in zip(fits, weights)]
        return {"fits": fits, "chosen": chosen, "weights": weights, "log_evidence": total, "post": post}

    def calibrate(self, windows, res, goldens, rel):
        """One EM step (Dawid-Skene style): every observation type's accuracy = its expected
        agreement with the model's posterior, shrunk towards its prior (self.rel_prior with
        self.rel_n pseudo-counts). This is the maximum-likelihood M-step: the posterior includes
        the observation itself. (A leave-one-out variant was tried: where the score structure
        cannot predict a rally it pulls every accuracy towards 0.5, e.g. Astra's winners 0.66 ->
        0.52, whatever their true accuracy, and it flattened every posterior.) Winner sources per
        stated-confidence bin; server: P(observed = the state's server), P(= its partner); serve
        side per category. `rel` is unused (kept for the call signature)."""
        num, den = Counter(), Counter()
        for si, (w, post) in enumerate(zip(windows, res["post"])):
            sc, fits, wts = SM.Scoring(goldens[si]), res["fits"][si], res["weights"][si]
            ss = SM.StateSpace.get(goldens[si])
            orders = [o for o in sorted(fits) if fits[o].post is not None]
            wsum = sum(wts[o] for o in orders)
            team_of = {p: t for t, ps in w["lineup"].items() for p in ps}
            for i, (r, p) in enumerate(zip(w["rallies"], post)):
                pp = p["A"] + p["B"]
                for name, pick, c in r["_src"]:
                    if name == "adjudication":          # stated reliability, not calibrated
                        continue
                    key = (name, self.conf_bin(c))
                    num[key] += p[pick]                 # P(point and pick won)
                    den[key] += pp
                g = r["_serve"]
                srv, side = g["server_obs"], g["side"]
                acc = Counter()
                for o in orders:
                    wo = wts[o] / wsum
                    for st, q in fits[o].post[i]["state_p"].items():
                        if st == SM.DONE:
                            continue
                        e = o[sc.server_index(st)]
                        if srv:
                            acc["right"] += wo * q * (e == srv)
                            acc["mate"] += wo * q * (e != srv and team_of.get(e) == team_of.get(srv))
                        sd = ss.side[ss.idx[st]]
                        if side and sd is not None:
                            acc["side_z"] += wo * q
                            acc["side_ok"] += wo * q * (sd == side)
                if srv:
                    num["server:right"] += acc["right"]
                    num["server:partner"] += acc["mate"]
                    den["server:right"] += 1
                    den["server:partner"] += 1
                if side and acc["side_z"] > 0:
                    num["side:" + g["side_cat"]] += acc["side_ok"] / acc["side_z"]
                    den["side:" + g["side_cat"]] += 1
        new = {}
        for key, pr in self.rel_prior.items():
            n0 = self.rel_n[key]
            new[key] = (num[key] + n0 * pr) / (den[key] + n0)
        for key in new:
            if isinstance(key, tuple):
                new[key] = min(REL_MAX, max(REL_MIN, new[key]))
        new["server:right"] = min(0.95, max(0.5, new["server:right"]))
        new["server:partner"] = min(1 - new["server:right"] - 0.005, max(0.02, new["server:partner"]))
        for key in [k for k in new if isinstance(k, str) and k.startswith("side:")]:
            new[key] = min(0.99, max(0.55, new[key]))
        return new

    def score(self):
        windows = self.set_windows()
        # reliability per (source, bin): prior = the mean stated confidence in the bin
        stated = {}
        for r in self.scored:
            for name, _, c in r["_src"]:
                if name == "adjudication":
                    continue
                stated.setdefault((name, self.conf_bin(c)), []).append(c)
        self.rel_prior = {k: min(REL_MAX, max(REL_MIN, sum(v) / len(v))) for k, v in stated.items()}
        self.rel_n = {k: REL_PRIOR_N for k in self.rel_prior}
        # server and serve-side observation accuracies (priors; calibrated below like the sources)
        self.rel_prior.update({"server:right": SERVER_REL, "server:partner": SERVER_PARTNER})
        self.rel_n.update({"server:right": OBS_PRIOR_N, "server:partner": OBS_PRIOR_N})
        side_prior = {}
        for r in self.scored:
            if r["_serve"]["side"]:
                side_prior.setdefault("side:" + r["_serve"]["side_cat"], []).append(r["_serve"]["side_rel"])
                stated.setdefault("side:" + r["_serve"]["side_cat"], []).append(1)
            if r["_serve"]["server_obs"]:
                stated.setdefault("server:right", []).append(1)
                stated.setdefault("server:partner", []).append(1)
        for k, v in side_prior.items():
            self.rel_prior[k], self.rel_n[k] = sum(v) / len(v), OBS_PRIOR_N
        rel = dict(self.rel_prior)
        n = len(windows)
        first = {g: self.fit_match(windows, [g] * n, rel) for g in (False, True)}
        # scoring format per set (advantage / golden point), switching between sets is a priori rare
        set_ev = {g: [SM.lse([x.log_z for x in f.values()]) - math.log(len(f)) for f in first[g]["fits"]]
                  for g in (False, True)}
        goldens = SM.choose_formats(set_ev[False], set_ev[True], P_FORMAT_SWITCH)
        res = self.assemble(windows, [first[g]["fits"][i] for i, g in enumerate(goldens)])
        if EM_ITERS:
            # calibrate with the service orders that carry weight, then refit every order
            keep = [[o for o, wt in sorted(ws.items()) if wt > 1e-3] for ws in res["weights"]]
            for _ in range(EM_ITERS):
                rel = self.calibrate(windows, res, goldens, rel)
                res = self.fit_match(windows, goldens, rel, keep)
            res = self.fit_match(windows, goldens, rel)
        # the other format per set, refitted with the final reliabilities (for comparison only)
        alt = self.fit_match(windows, [not g for g in goldens], rel)
        self.rel = rel
        n_golden = sum(goldens)
        self.goldens = goldens
        self.score_info = {
            "golden_point": n_golden * 2 > n, "golden_point_by_set": {str(w["set"]): g for w, g in zip(windows, goldens)},
            "log_evidence": round(res["log_evidence"], 3),
            "format_log_evidence": [{"set": w["set"], "advantage": round(set_ev[False][i], 3),
                                     "golden": round(set_ev[True][i], 3)} for i, w in enumerate(windows)],
            "format_note": "formats chosen with the prior (uncalibrated) reliabilities and a uniform order prior",
            "reliability": {(k if isinstance(k, str) else f"{k[0]}:{k[1]}"): {
                "prior": r3(self.rel_prior[k]), "fitted": r3(v), "n": len(stated[k])}
                for k, v in sorted(rel.items(), key=lambda kv: str(kv[0]))}}
        completed, sets_summary, games = [], [], []
        for si, w in enumerate(windows):
            golden = goldens[si]
            sc = SM.Scoring(golden)
            order = res["chosen"][si]
            best = res["fits"][si][order]
            alt_best = alt["fits"][si][alt["chosen"][si]]
            wts = res["weights"][si]
            post = res["post"][si]
            obs = self.observations(w["rallies"], rel)
            cur = None
            for i, (r, step, astep, p, o) in enumerate(zip(w["rallies"], best.path, alt_best.path, post, obs)):
                ext, flags = r["ext"], r["ext"]["flags"]
                s = step["state"]
                pp = p["A"] + p["B"]
                pa = p["A"] / pp if pp > 1e-12 else 0.5
                # winner = the winner on the jointly most likely score path (so winner_team, the
                # path's score_before and score.py's tally all agree); confidence = its posterior
                # P(this rally is a point won by that team). The per-rally argmax stays in prov.
                map_w = step["act"] if step["act"] in ("A", "B") else None
                post_w = ("A" if pa >= 0.5 else "B") if pp >= 0.5 else None
                win = map_w
                conf = p[win] if win else 0.0
                if post_w != map_w:
                    flags.append("map_winner_differs_from_posterior")
                if r["end_reason"] == "let":
                    win, conf = None, 0.0
                if p["missed"] >= 0.5:
                    flags.append("suspected_missing_point_before")
                if p["skip"] >= 0.5 or step["act"] == "skip":
                    flags.append("suspected_not_a_point")
                adj_real = (ext.get("adjudication") or {}).get("is_real_point")
                if adj_real is True and step["act"] == "skip":
                    flags.append("adjudicated_real_point_not_placed")   # no score path fits it as a point
                elif adj_real is False:
                    flags.append("adjudicated_not_a_point")
                raw = next((pk for nm, pk, _ in r["_src"] if nm == "astra"), None)
                if win and raw and raw != win:
                    flags.append("winner_changed_by_score_model")
                r["winner_team"] = win
                r["confidence"] = r3(conf)
                pw = r["prov"]["winner_team"]
                pw.update(confidence=r3(conf), rule="score_model", p_point=r3(pp),
                          note="posterior of the padel score model over every evidence source")
                pw["candidates"].update(score_model=win, map=map_w, posterior_argmax=post_w, evidence_p_a=r3(o.p_a), posterior_p_a=r3(pa),
                                        alt_format_map=astep["act"] if astep["act"] in ("A", "B") else None)
                exp_server = step["server"]
                exp_side = None if s == SM.DONE else SM.Scoring.side(s)
                ext["score"] = {"p_a": r3(pa), "p_point": r3(pp), "p_not_a_point": r3(p["skip"]),
                                "missed_before": r3(p["missed"]), "map_winner": map_w,
                                "map_missed_before": step["missed"], "map_not_a_point": step["act"] == "skip",
                                "expected_server": exp_server, "observed_server": r["_serve"]["server_obs"],
                                "expected_side": exp_side, "observed_side": r["_serve"]["side"],
                                "side_rel": r3(o.side_rel) if o.side else None, "serve_geometry": {
                                    k: r["_serve"][k] for k in ("geo_side", "astra_side", "depth_gap_m", "d_m")}}
                if s == SM.DONE:
                    r["score_before"] = None
                    flags.append("after_reconstructed_set_end")
                    r["prov"]["score_before"] = {"source": "fused", "confidence": 0.0,
                                                 "note": "the score model ends the set before this rally"}
                else:
                    sp = SM.state_confidence(res["fits"][si], wts, i, s)
                    r["score_before"] = {"sets": [list(x) for x in completed], "games": [s[0], s[1]],
                                         "points": sc.label(s), "serving_team": self.team_in(r["teams"], exp_server)}
                    r["prov"]["score_before"] = {"source": "fused", "confidence": r3(sp),
                                                 "note": f"most likely path of the padel score model "
                                                         f"({'golden point' if golden else 'advantage'}); "
                                                         f"confidence = posterior of this exact score"}
                    key = (w["set"], s[0], s[1])
                    if key != (cur or {}).get("key"):
                        cur = {"key": key, "set": w["set"], "games_before": [s[0], s[1]], "server": exp_server,
                               "rallies": [], "missed": 0, "skips": 0, "raw_ok": True, "obs_ok": True, "conf": []}
                        games.append(cur)
                    # missed points that end the previous game belong to it
                    if step["missed"] and s[2] + s[3] == 0 and len(games) > 1 and games[-2]["set"] == w["set"]:
                        games[-2]["missed"] += step["missed"]
                    else:
                        cur["missed"] += step["missed"]
                    cur["rallies"].append(r["id"])
                    cur["skips"] += step["act"] == "skip"
                    if win:
                        cur["conf"].append(conf)
                    # raw fit (the fuse v1 measure): the chunk answer's winner and server unchanged
                    if map_w is None or raw != map_w or r["_ann"].get("server") != exp_server:
                        cur["raw_ok"] = False
                    if (o.server and o.server != exp_server) or (o.side and o.side != exp_side):
                        cur["obs_ok"] = False
            if games and games[-1]["set"] == w["set"]:
                games[-1]["missed"] += best.missed_at_end
            final = best.final_games
            completed.append(final)
            sg = [g for g in games if g["set"] == w["set"]]
            p_set = {"A": sum(p["set_won_A"] for p in post), "B": sum(p["set_won_B"] for p in post)}
            p_ind = (res.get("independent_p_won_a") or {}).get(w["set"])
            sets_summary.append({
                "set": w["set"], "games": final, "finished": best.end_state == SM.DONE,
                "t0": r3(w["t0"]), "t1": r3(w["t1"]),
                "p_won": {k: r3(v) for k, v in p_set.items()},
                **({"p_won_independent": {"A": r3(p_ind), "B": r3(1 - p_ind)}} if p_ind is not None else {}),
                "order": list(order), "order_weight": r3(wts[order]), "games_played": len(sg),
                "games_raw_fit": sum(g["raw_ok"] and not g["missed"] and not g["skips"] for g in sg),
                "games_complete": sum(not g["missed"] and not g["skips"] for g in sg),
                "games_obs_consistent": sum(g["obs_ok"] for g in sg),
                "missed_points": sum(st["missed"] for st in best.path) + best.missed_at_end,
                "not_points": sum(st["act"] == "skip" for st in best.path),
                "winner_changes": sum(1 for r, st in zip(w["rallies"], best.path) if st["act"] in ("A", "B")
                                      and any(nm == "astra" and pk != st["act"] for nm, pk, _ in r["_src"])),
                "alt_format_games": alt_best.final_games})
        for g in games:
            g["min_conf"] = r3(min(g["conf"])) if g["conf"] else None
            g["mean_conf"] = r3(sum(g["conf"]) / len(g["conf"])) if g["conf"] else None
            del g["conf"], g["key"]
        self.score_info["sets"] = sets_summary
        self.score_info["games"] = games
        if res.get("outcomes"):
            # the set winners each set's evidence alone prefers, against the finished-match constraint
            alone = [("A" if s["p_won_independent"]["A"] >= 0.5 else "B") for s in sets_summary if "p_won_independent" in s]
            best_o = res["outcomes"][0]
            self.score_info["match"] = {
                "outcomes": [{"sets": o["sets"], "p": r3(o["p"])} for o in res["outcomes"]],
                "set_winners": best_o["sets"], "winner": best_o["sets"][-1], "p": r3(best_o["p"]),
                "independent_set_winners": alone,
                "independent_consistent": alone in [o["sets"] for o in res["outcomes"]],
                "note": "the match phase is complete (match_config phases): only set-winner sequences of a "
                        "finished match are possible; each set's score is conditioned on the most probable one"}
            if not self.score_info["match"]["independent_consistent"]:
                msg = (f"set winners from each set's evidence alone ({''.join(alone)}) are not a finished match; "
                       f"the match constraint chose {''.join(best_o['sets'])} (p {best_o['p']:.3f})")
                self.report["notes"].append("MATCH CONSTRAINT OVERRODE THE SET EVIDENCE: " + msg)
                print("fuse: WARNING:", msg, file=sys.stderr)

    def unscored_rallies(self):
        """Rallies outside the match phases (practice, warm-up; match_config phases) are kept and
        viewable but are not points: no winner, no score. Their winner evidence stays in
        prov.winner_team (candidates, sources) and ext (ending, ball_ending)."""
        for r in self.rallies:
            if model.is_scored(r):
                continue
            r["winner_team"], r["confidence"], r["score_before"] = None, None, None
            pw = r["prov"].setdefault("winner_team", {"source": "fused", "candidates": {}})
            pw.update(confidence=None, rule="not_scored",
                      note=f"{r['phase']} phase (match_config phases): not a point, no score was kept; "
                           "the winner evidence is kept in candidates / sources")
            pw["sources"] = [{"source": n, "winner": w, "confidence": r3(c)} for n, w, c in r.get("_src") or []]
            r["prov"]["score_before"] = {"source": "fused", "confidence": None,
                                         "note": f"{r['phase']} phase: not scored"}
            r["ext"].pop("score", None)
            r["ext"]["flags"] = [f for f in r["ext"]["flags"] if f not in (
                "suspected_not_a_point", "suspected_missing_point_before", "map_winner_differs_from_posterior",
                "winner_changed_by_score_model", "after_reconstructed_set_end")]

    def phases_out(self):
        """match.json `phases`: match_config phases, the match phases with their sets (times and
        games from the score model) and result."""
        if not self.phases:
            return None
        sets = (self.score_info or {}).get("sets") or []
        out = []
        for ph in self.phases:
            d = {k: ph[k] for k in ("kind", "t0", "t1", "format", "complete", "note") if k in ph}
            if ph.get("result"):
                d["result_given"] = ph["result"]       # the players' result (a hard constraint on the score model)
            d["t0"], d["t1"] = r3(ph["t0"]), r3(ph["t1"])
            if ph["kind"] == "match":
                mine = [x for x in sets if ph["t0"] <= x["t0"] < ph["t1"]]
                d["sets"] = [{"set": x["set"], "t0": x["t0"], "t1": x["t1"], "games": x["games"],
                              "finished": x["finished"]} for x in mine]
                mt = (self.score_info or {}).get("match")
                if mt and ph.get("complete"):
                    d["result"] = {"winner": mt["winner"], "sets": [x["games"] for x in mine], "p": mt["p"]}
            out.append(d)
        return out

    # --- 6. ball
    def ball_events(self):
        out, stats = [], Counter()
        if not self.ball:
            return out, stats
        win = [(w["t0"], w["t1"]) for w in self.ball.get("windows", [])]
        stats["windows"] = len(win)
        stats["seconds"] = round(sum(b - a for a, b in win), 1)
        by_astra = {r["ext"].get("astra_id"): r for r in self.rallies}
        rally_time = lambda t: next((r for r in self.rallies if r["start_t"] - 0.5 <= t <= r["end_t"] + 0.5), None)
        rally_at = lambda e: by_astra.get((e.get("ext") or {}).get("rally_id")) or rally_time(e["t"])
        astra_hits = [(e["t"], r) for r in self.rallies for e in r["_events"]]
        ball_hits = [e for e in self.ball["events"] if e["type"] == "hit"]
        in_win = [t for t, _ in astra_hits if any(a <= t <= b for a, b in win)]
        stats["astra_hits_in_windows"] = len(in_win)
        stats["astra_hits_matched_by_ball_hit_0.3s"] = sum(
            1 for t in in_win if any(abs(t - e["t"]) <= 0.3 for e in ball_hits))
        stats["ball_hits"] = len(ball_hits)
        for e in sorted(self.ball["events"], key=lambda e: e["t"]):
            if e["type"] not in ("bounce", "wall", "net"):
                continue
            if (e.get("conf") or 0) < BALL_MIN_CONF:       # docs/BALL.md: decisions only above 0.5
                stats[f"{e['type']}_low_conf_dropped"] += 1
                continue
            r = rally_at(e)
            if r is not None and r.get("_trimmed_end") and e["t"] > r["end_t"] + 0.4:
                stats["after_trimmed_rally_end_dropped"] += 1
                continue
            stats[e["type"]] += 1
            ev = {"type": e["type"], "t": r3(e["t"]), "px": e.get("px"), "court": e.get("court"),
                  "z": e.get("z"), "rally_id": r["id"] if r else None, "shot_id": None, "player": None,
                  "in": None, "pre_serve": None,
                  "wall": e.get("wall") if e["type"] == "wall" else None,
                  "confidence": r3(e.get("conf")), "source": "cv", "prov": {},
                  "ext": {k: e[k] for k in ("v_in", "v_out", "rms_px") if e.get(k) is not None}
                         | dict(e.get("ext") or {})}
            if ev["wall"] is not None and ev["wall"] not in model.WALLS:
                ev["wall"] = "unknown"
            if r is not None:
                pairs = [(s, h) for s, h in zip(r["_shots"], r["_events"])]
                prior = [(s, h) for s, h in pairs if h["t"] <= e["t"]]
                if not prior:
                    if e["type"] == "bounce" and pairs and pairs[0][0]["type"] == "serve" \
                            and pairs[0][1]["t"] - e["t"] <= 2.0:
                        ev["pre_serve"] = True
                        stats["pre_serve_bounces"] += 1
                else:
                    before_hit = bool((e.get("ext") or {}).get("before_hit"))
                    if before_hit and len(prior) >= 2:
                        # the incoming ball bounced before the hit; Astra's hit time was early, so
                        # the bounce belongs to the previous shot
                        prior = prior[:-1]
                        stats["bounce_before_hit_moved_to_previous_shot"] += 1
                    s, h = prior[-1]
                    ev["shot_id"] = s["id"]
                    if e["type"] == "bounce" and ev["court"]:
                        first = not any(x["type"] == "bounce" and x["shot_id"] == s["id"] for x in out)
                        if first:
                            ev["in"] = self.bounce_in(r, s, h, ev["court"])
                            stats[f"bounce_in_{ev['in']}"] += 1
            out.append(ev)
        return out, stats

    def ball_at(self, t):
        """Where the ball was at a hit time: a ball-track hit event within 0.3 s, else the track
        position within one sample. Returns ((x, y), source) or (None, None)."""
        e = self.bt.hit_near(t)
        if e is not None:
            return (e["court"][0], e["court"][1]), "ball_hit"
        pos = self.bt.position(t)
        return (pos, "ball_track") if pos else (None, None)

    def nearest_to_ball(self, ball, pos):
        """The one player in pos {pid: (x, y, i)} within 2.5 m of the ball and >= 1.5 m nearer than
        every other, or None. Returns (pid, note)."""
        d = sorted((math.hypot(v[0] - ball[0], v[1] - ball[1]), p) for p, v in pos.items())
        if len(d) >= 2 and d[0][0] <= 2.5 and d[1][0] - d[0][0] >= 1.5:
            return d[0][1], f"ball {d[0][0]:.1f} m from {d[0][1]}, {d[1][0]:.1f} m from {d[1][1]}"
        return None, None

    def choose_hitters(self):
        """Astra's hitter is reliable at TEAM level (it agrees with the tracks' ends 1339/1339) but
        not within the team (two calls on the same frames name the same player 71 % of the time).
        Where two calls disagreed, `hits[].alternatives` holds the other call's player; for the last
        hit, the endings pass's `last_hitter` is one more candidate when it differs.

        Team: Astra's, unless the candidates (Astra's player + alternatives) span both teams; then
        the ball decides (nearest candidate to the ball), else alternation with the neighbouring
        hits, else Astra's first call.
        Player within the team, first rule that decides:
          1. serve_depth: a serve; one teammate at least 2.5 m deeper (|y|) than the partner;
          2. ball_contact: the ball position at the hit (ball-track hit within 0.3 s, else the track
             sample); one teammate within 2.5 m of it and the other at least 1.5 m further away;
          3. return_diagonal: the shot after the deciding serve; exactly one receiver on the other
             side of the centre line (x) from the server, both |x| > 0.3 m;
          4. astra_agree / astra: Astra's player (reduced confidence; lower again when the two
             calls disagreed and the higher-confidence call is kept).
        The method, Astra's original player and the alternatives are kept in event.prov.player."""
        stats = Counter()
        endings_by_id = {e["id"]: e for e in self.endings}
        for r in self.rallies:
            lineup = r["teams"]
            pairs = list(zip(r["_shots"], r["_events"], r["_hits"]))
            serve_k = max((k for k, (s, _, _) in enumerate(pairs) if s["type"] == "serve"), default=None)
            astra_team = [self.team_in(lineup, e["player"]) for _, e, _ in pairs]
            for k, (s, e, h) in enumerate(pairs):
                astra_p = e["player"]
                alts = [a for a in (h.get("alternatives") or []) if self.team_in(lineup, a.get("player"))]
                if k == len(pairs) - 1 and endings_by_id.get(r["ext"]["astra_id"]):
                    end = endings_by_id[r["ext"]["astra_id"]]
                    if end["last_hitter"] and end["last_hitter"] != astra_p and self.team_in(lineup, end["last_hitter"]):
                        alts.append({"player": end["last_hitter"], "confidence": end["confidence"], "chunk": "endings"})
                cands = list(dict.fromkeys([astra_p] + [a["player"] for a in alts]))
                ball, ball_src = self.ball_at(e["t"])
                team = astra_team[k]
                team_note = None
                cand_teams = {self.team_in(lineup, p) for p in cands}
                if len(cand_teams) > 1:
                    stats["team_disagreements"] += 1
                    pos = {p: v for p in cands if (v := self.tr.at(p, e["t"]))}
                    pick = self.nearest_to_ball(ball, pos)[0] if ball and len(pos) == len(cands) else None
                    if pick:
                        team, team_note = self.team_in(lineup, pick), f"candidates on both teams; ball ({ball_src}) nearest {pick}"
                    else:
                        nb = {astra_team[j] for j in (k - 1, k + 1) if 0 <= j < len(pairs)
                              and pairs[j][0]["outcome"] not in ("fault", "let")}
                        ok = [t for t in cand_teams if t not in nb]
                        if len(nb) == 1 and len(ok) == 1:
                            team, team_note = ok[0], "candidates on both teams; alternation with the neighbouring hits"
                    if team != astra_team[k]:
                        stats["team_changed"] += 1
                mates = lineup.get(team, [])
                pos = {p: v for p in mates if (v := self.tr.at(p, e["t"]))}
                pick, method, conf, note = None, None, None, None
                if s["type"] == "serve" and len(pos) == 2:
                    (pa, va), (pb, vb) = sorted(pos.items(), key=lambda kv: -abs(kv[1][1]))
                    if abs(va[1]) - abs(vb[1]) >= 2.5:
                        pick, method, conf = pa, "serve_depth", 0.85
                        note = f"{pa} at |y|={abs(va[1]):.1f} m, partner at {abs(vb[1]):.1f} m"
                if pick is None and ball and len(pos) == 2:
                    pick, note = self.nearest_to_ball(ball, pos)
                    if pick:
                        method, conf = "ball_contact", 0.8 if ball_src == "ball_hit" else 0.7
                        note = f"{note} ({ball_src})"
                if pick is None and serve_k is not None and k == serve_k + 1 and len(pos) == 2:
                    srv = self.tr.at(pairs[serve_k][1]["player"], pairs[serve_k][1]["t"])
                    if srv and abs(srv[0]) > 0.3 and all(abs(v[0]) > 0.3 for v in pos.values()):
                        diag = [p for p, v in pos.items() if (v[0] < 0) != (srv[0] < 0)]
                        if len(diag) == 1:
                            pick, method, conf = diag[0], "return_diagonal", 0.85
                            note = f"receiver diagonal to the server (server x={srv[0]:+.1f} m)"
                if pick is None:
                    in_team = [a for a in [{"player": astra_p, "confidence": e["confidence"]}] + alts
                               if self.team_in(lineup, a["player"]) == team]
                    if not in_team:     # the team changed and only the other call named someone in it
                        in_team = [{"player": next(p for p in mates), "confidence": 0.3}]
                    best = max(in_team, key=lambda a: (a.get("confidence") or 0, a["player"] == astra_p))
                    split = len({a["player"] for a in in_team}) > 1
                    pick = best["player"]
                    method = "astra" if not split else "astra_higher_confidence"
                    conf = r3((best.get("confidence") or 0.5) * (0.5 if split else 0.7))
                    note = "Astra's player; only its team is reliable" + (
                        "; the two Astra calls named different players" if split else "")
                stats[f"hitter_{method}"] += 1
                if alts:
                    stats["hits_with_alternatives"] += 1
                if pick != astra_p:
                    stats[f"hitter_{method}_changed"] += 1
                    r["ext"]["flags"].append("hitter_changed_from_astra")
                e["player"] = pick
                e["confidence"] = conf
                e["prov"]["player"] = {"source": "astra" if method.startswith("astra") else "fused",
                                       "confidence": conf, "method": method, "astra_player": astra_p,
                                       "astra_confidence": s["confidence"], "note": note}
                if alts:
                    e["prov"]["player"]["alternatives"] = [{"player": a["player"], "confidence": a.get("confidence"),
                                                            "chunk": a.get("chunk")} for a in alts]
                if team_note:
                    e["prov"]["player"]["team_note"] = team_note
        self.hitter_stats = stats

    def bounce_in(self, r, shot, hit, court):
        """First bounce after a hit: in the opponents' half (a serve: the diagonal service box)?"""
        x, y = court
        team = self.team_in(r["teams"], hit["player"])
        side = r["sides"].get(team)
        if side not in ("near", "far") or not (-5 <= x <= 5 and -10 <= y <= 10):
            return None if side not in ("near", "far") else False
        opp_half = y > 0 if side == "near" else y < 0
        if shot["type"] != "serve":
            return bool(opp_half)
        if not opp_half or abs(y) > model.COURT["service_line"]:
            return False
        if hit.get("court"):
            return bool((x < 0) != (hit["court"][0] < 0)) or abs(x) < 0.05
        return True

    # --- 7. segments
    def segments(self, dur):
        plays = []
        for r in self.rallies:
            plays.append([max(0.0, r["start_t"] - PLAY_PAD), min(dur, r["end_t"] + PLAY_PAD), r["id"]])
        for a, b in zip(plays, plays[1:]):
            if a[1] > b[0]:
                mid = round((self._rally(a[2])["end_t"] + self._rally(b[2])["start_t"]) / 2, 3)
                a[1], b[0] = mid, mid
        special = [(p["start_s"], p["end_s"], p["kind"]) for p in self.ov.get("periods", [])
                   if p["kind"] in ("changeover", "break")]
        segs = []

        def fill(t0, t1, default):
            """Cover [t0, t1] with `default`, carving out overview changeovers/breaks."""
            cuts = sorted((max(t0, a), min(t1, b), k) for a, b, k in special if min(t1, b) - max(t0, a) > 1.0)
            t = t0
            for a, b, k in cuts:
                if a > t:
                    segs.append({"t0": r3(t), "t1": r3(a), "kind": default})
                segs.append({"t0": r3(max(a, t)), "t1": r3(b), "kind": k})
                t = b
            if t1 > t:
                segs.append({"t0": r3(t), "t1": r3(t1), "kind": default})

        if not plays:
            return [{"t0": 0.0, "t1": r3(dur), "kind": "dead"}]
        segs.append({"t0": 0.0, "t1": r3(plays[0][0]), "kind": "warmup"})
        for i, (a, b, rid) in enumerate(plays):
            segs.append({"t0": r3(a), "t1": r3(b), "kind": "play", "rally_id": rid})
            nxt = plays[i + 1][0] if i + 1 < len(plays) else dur
            if nxt > b:
                fill(b, nxt, "dead")
        return [s for s in segs if s["t1"] > s["t0"]]

    def _rally(self, rid):
        return next(r for r in self.rallies if r["id"] == rid)

    # --- tracks
    def tracks(self):
        groups = {}
        if self.tr.ok:
            cols = {"x": {"unit": "m", "scale": 0.01}, "y": {"unit": "m", "scale": 0.01},
                    "bx": {"unit": "px", "scale": 1}, "by": {"unit": "px", "scale": 1},
                    "bw": {"unit": "px", "scale": 1}, "bh": {"unit": "px", "scale": 1},
                    "conf": {"unit": "", "scale": 0.01}}
            g = model.make_track_group(self.tr.rate, cols, source="cv")
            P = self.tr.p
            pids = sorted(P)
            any_v = [any(P[p]["x"][i] is not None for p in pids) for i in range(self.tr.n)]
            gap_n = int(10 * self.tr.rate)          # split spans at >= 10 s with nobody tracked
            i = 0
            n = self.tr.n
            while i < n:
                while i < n and not any_v[i]:
                    i += 1
                if i >= n:
                    break
                j, empty = i, 0
                while j < n and empty < gap_n:
                    empty = 0 if any_v[j] else empty + 1
                    j += 1
                end = j - empty
                data = {p: {c: P[p][c][i:end] for c in cols} for p in pids}
                model.add_track_span(g, self.tr.t0 + i / self.tr.rate, data)
                i = j
            groups["players"] = g
        if self.ball and self.ball.get("group"):
            bg = self.ball["group"]
            groups["ball"] = {"rate_hz": bg["rate_hz"], "columns": bg["columns"],
                              "spans": sorted(bg["spans"], key=lambda s: s["t0"]), "source": bg.get("source", "cv")}
        return groups

    # --- assemble
    def run(self, quiet=False):
        dur = self.source["duration"]
        self.build()
        self.assign_phases()
        self.scored = [r for r in self.rallies if model.is_scored(r)]
        self.choose_hitters()
        self.summaries_and_checks()
        self.serve_geometry()
        self.evidence()
        self.apply_adjudication()
        if self.astra:
            self.score()
        else:
            self.no_astra_rallies()
        self.unscored_rallies()
        ball_events, ball_stats = self.ball_events()
        # the ball sees the real end of a point; Astra's end time is approximate: extend the rally
        # window to cover its ball events (validate allows 0.5 s of slack)
        for r in self.rallies:
            ts = [e["t"] for e in ball_events if e["rally_id"] == r["id"]]
            if ts and max(ts) > r["end_t"] + 0.5 and not r.get("_trimmed_end"):
                r["prov"]["end_t"] = {"source": "fused", "note": f"extended from {r['end_t']} s to the last ball event"}
                r["end_t"] = r3(max(ts) + 0.1)
                ball_stats["rally_end_extended_to_ball"] += 1
        shots, events = [], []
        for r in self.rallies:
            shots += r["_shots"]
            evs = sorted(r["_events"] + [e for e in ball_events if e["rally_id"] == r["id"]],
                         key=lambda e: (e["t"], e["type"] != "hit"))
            for k, e in enumerate(evs, start=1):
                e["id"] = f"{r['id']}-E{k:03d}"
            events += evs
        loose = [e for e in ball_events if e["rally_id"] is None]
        for k, e in enumerate(loose, start=1):
            e["id"] = f"X-E{k:05d}"
        events += loose
        events.sort(key=lambda e: (e["t"], e["id"]))
        for r in self.rallies:
            r["ext"]["flags"] = sorted(set(r["ext"]["flags"]))
            for f in r["ext"]["flags"]:
                self.report["flags"][f] += 1
        rallies = [{k: v for k, v in r.items() if not k.startswith("_")} for r in self.rallies]
        segments = self.segments(dur)
        warmup_end = segments[0]["t1"]
        proxy_rel = f"work/{self.id}/proxy/{self.proxy_file}"
        self.ensure_proxy_link(proxy_rel)
        inputs = [p for k, p in self.paths.items() if p.exists() and (k != "endings" or self.endings)
                  and (k != "rallies_local" or not self.astra)]
        cal = dict(self.cal) if self.cal else None
        match = {
            "schema": model.SCHEMA, "id": self.id, "title": self.title,
            "recorded_at": self.recorded[0], "recorded_end": self.recorded[1],
            "format": {"golden_point": self.score_info["golden_point"], "sets": self.best_of(),
                       "final_set": self.final_set(),
                       "golden_point_by_set": self.score_info["golden_point_by_set"],
                       "ext": {"note": "golden_point_by_set: the scoring format that fits each set (fuse score model)"}},
            "video": {"source": dict(self.source), "proxy": {"path": proxy_rel, **self.proxy}, "warmup_end": warmup_end},
            **({"phases": self.phases_out()} if self.phases else {}),
            "calibration": cal,
            "teams": {"A": {"name": "Team A"}, "B": {"name": "Team B"}},
            "players": self.players(),
            "rallies": rallies, "shots": shots, "events": events, "segments": segments,
            "tracks": self.tracks() or None,
            "sidecars": {"tracks": "tracks.json"},
            "provenance": {
                "pipeline_version": VERSION,
                "generated_at": mtime_iso(inputs + [Path(__file__), Path(SM.__file__)]),
                "stages": [
                    {"name": "calibrate", "outputs": [f"data/{self.id}/calibration.json"], "produced": ["calibration"]},
                    {"name": "players", "outputs": [f"work/{self.id}/players.json"],
                     "produced": ["tracks.players", "events[hit].court", "rallies.sides"],
                     "ran_at": ((self.tr.doc or {}).get("provenance") or {}).get("ran_at"),
                     "notes": f"tracked to {self.tr.t_end:.0f} s" if self.tr.ok and self.tr.t_end else "missing"},
                    {"name": "ball", "outputs": [f"work/{self.id}/ball.json"],
                     "produced": ["tracks.ball", "events[bounce|wall|net]"],
                     "notes": f"{ball_stats.get('windows', 0)} windows, {ball_stats.get('seconds', 0)} s"},
                    {"name": "astra_annotate", "outputs": [f"data/{self.id}/astra/annotations.json"],
                     "produced": ["rallies.*", "shots.type", "events[hit].player", "events[hit].t"],
                     "notes": self.ann.get("source")} if self.astra else
                    {"name": "rallies_local", "outputs": [f"work/{self.id}/rallies_local.json"],
                     "produced": ["rallies.start_t", "rallies.end_t"], "notes": self.ann.get("source")},
                    {"name": "astra_endings", "outputs": [f"data/{self.id}/astra/endings.json"],
                     "produced": ["rallies.winner_team (evidence)"],
                     "notes": f"{len(self.endings)} rallies answered" if self.endings else "not used"},
                    {"name": "fuse", "version": VERSION, "outputs": [f"data/{self.id}/match.json", f"data/{self.id}/tracks.json"],
                     "produced": ["rallies.winner_team", "rallies.score_before", "rallies.sides", "rallies.teams",
                                  "segments", "format.golden_point"],
                     "params": {"play_pad_s": PLAY_PAD, "hit_track_tol_s": HIT_TRACK_TOL, "side_margin_m": SIDE_MARGIN,
                                "score_model": {"max_missed": SM.MAX_MISSED, "p_missed": SM.P_MISSED,
                                                "pause_s": SM.PAUSE_S, "game_break_s": SM.GAME_BREAK_S,
                                                "point_s": SM.POINT_S, "em_iters": EM_ITERS,
                                                "p_format_switch": P_FORMAT_SWITCH}}},
                ],
            },
            "ext": {"fuse": {"score": {k: v for k, v in self.score_info.items()},
                             "hitters": dict(self.hitter_stats),
                             "checks": dict(self.check_stats), "ball": dict(ball_stats),
                             "lineups": self.lineups}},
        }
        out = self.data / "match.json"
        issues = model.validate(match)
        errors = [m for lv, m in issues if lv == "error"]
        if errors:
            for e in errors[:30]:
                print("ERROR", e)
            raise SystemExit(f"fuse: {len(errors)} validation errors; nothing written")
        model.save_match(match, str(out))
        sizes = {p: (self.data / p).stat().st_size for p in ("match.json", "tracks.json") if (self.data / p).exists()}
        rep = self.write_report(match, issues, ball_stats, sizes)
        if not quiet:
            print(rep)
        return match

    def _match_format(self):
        ph = next((p for p in self.phases or [] if p["kind"] == "match"), None)
        return (ph or {}).get("format") or {}

    def best_of(self):
        return int(self._match_format().get("best_of") or 3)

    def final_set(self):
        return self._match_format().get("final_set") or "set"

    def ensure_proxy_link(self, rel):
        link = ROOT / rel
        target = ROOT / "work" / "proxy" / self.proxy_file
        if link.exists() or not target.exists():
            return
        import config as C      # pipeline/config.py
        if C.media(self.id)["p360"].parent != target.parent:
            return      # only the shared work/proxy/ layout (court7); a new match has its own proxy
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            link.unlink()
        link.symlink_to(os.path.relpath(target, link.parent))

    @staticmethod
    def round2_report(R):
        """Adjudication round 2 lines: agreement with the final winners, and per answer that flipped
        the winner it was asked about, whether the posterior took the flip."""
        a2s = [(r, r["ext"]["adjudication"]["round2"]) for r in R
               if (r["ext"].get("adjudication") or {}).get("round2")]
        if not a2s:
            return []
        agree = sum(r["winner_team"] == a["winner"] for r, a in a2s)
        flips = [(r, a) for r, a in a2s if a["flipped"]]
        acc = [r["id"] for r, a in flips if r["winner_team"] == a["winner"]]
        out = [f"- adjudication round 2 (source `adj_r2`, EM-calibrated): {len(a2s)} winners, final winner agrees "
               f"with {agree}; {sum(a['weak_glass_or_lob'] for _, a in a2s)} lob/glass answers stated < "
               f"{ADJ_R2_WEAK_CONF} shrunk towards 0.5; flips of the winner asked about: {len(flips)}, accepted "
               f"by the posterior {len(acc)} ({', '.join(acc) or 'none'})"]
        for r, a in flips:
            pa = r["prov"]["winner_team"]["candidates"].get("posterior_p_a")
            out.append(f"  - {r['id']}: round 2 says {a['winner']} (stated {a['stated']}, used {a['confidence']}"
                       f"{', weak lob/glass' if a['weak_glass_or_lob'] else ''}), before {a['winner_before']}; "
                       f"final {r['winner_team']} (confidence {r['confidence']}, P(A) {pa}) -> "
                       f"{'ACCEPTED' if r['winner_team'] == a['winner'] else 'rejected'}; {a['how']}")
        return out

    def phase_report(self, R):
        """The phases section of fuse_report.md (match_config phases), with the match outcome."""
        if not self.phases:
            return ["", "## Phases", "", "- no `phases` in match_config: every rally is part of the match"]
        n = Counter(r.get("phase") for r in R)
        lines = ["", "## Phases", "", "From match_config `phases` (the players' account; never inferred). "
                 "Only match-phase rallies are points and enter the score model.", ""]
        for ph in self.phases:
            k = sum(1 for r in R if r.get("phase") == ph["kind"] and ph["t0"] <= r["start_t"] < ph["t1"])
            lines.append(f"- {ph['kind']} {ph['t0']:.1f}-{ph['t1']:.1f} s: {k} rallies"
                         + (f"; format {ph.get('format')}, complete {bool(ph.get('complete'))}" if ph["kind"] == "match" else ""))
        lines.append(f"- rallies per phase: {dict(n)}")
        mt = self.score_info.get("match")
        if mt:
            lines += [f"- match outcome (set winners): " + "; ".join(f"{''.join(o['sets'])} {o['p']}" for o in mt["outcomes"]),
                      f"- **winner: team {mt['winner']}** (sets {' '.join(mt['set_winners'])}, p {mt['p']}); each set's "
                      f"evidence alone prefers {' '.join(mt['independent_set_winners'])}"
                      f" ({'consistent' if mt['independent_consistent'] else '**NOT a finished match: the constraint decided**'})"]
        lines += [f"- {x}" for x in self.report["notes"]]
        return lines

    def score_report(self, R):
        """The winner and score-model sections of fuse_report.md."""
        si, ss, es = self.score_info, self.serve_stats, self.evidence_stats
        sets, games = si["sets"], si["games"]
        n_g = len(games)
        confs = [r["confidence"] for r in R if r["winner_team"]]
        bins = [(0.9, 1.01), (0.8, 0.9), (0.7, 0.8), (0.6, 0.7), (0.5, 0.6)]
        hist = ", ".join(f"{lo:.1f}-{min(hi, 1.0):.1f}: {sum(lo <= c < hi for c in confs)}" for lo, hi in bins)
        sbc = [r["prov"]["score_before"]["confidence"] for r in R if model.is_scored(r)]
        lines = ["## Winner evidence", "",
                 "Sources per rally (docs/PIPELINE.md fuse step 5): `astra` = the chunk answer's (last hitter, "
                 "end reason) rule, else its winner_team (dropped when the two disagree); `endings` = the "
                 "targeted endings pass (`data/<m>/astra/endings.json`). Each source's accuracy per "
                 "stated-confidence bin is calibrated against the score model (EM, shrunk to the stated value).", "",
                 f"- endings.json: {'present, ' + str(es.get('endings_matched', 0)) + ' rallies matched, ' + str(es.get('endings_with_winner', 0)) + ' with a winner, ' + str(es.get('endings_disagree_astra', 0)) + ' disagree with the chunk answer' if self.endings else 'not present'}",
                 f"- adjudication.json: {dict(getattr(self, 'adj_stats', {})) or 'not present'}",
                 *self.round2_report(R),
                 f"- ball tracker last-flight outcome: {es.get('ball_endings', 0)} rallies, "
                 f"{es.get('ball_disagree_astra', 0)} disagree with the chunk answer",
                 "- reliability (prior -> fitted, n): " + "; ".join(
                     f"{k} {v['prior']} -> {v['fitted']} ({v['n']})" for k, v in si["reliability"].items()),
                 f"- rule vs Astra winner_team disagreements (source dropped): "
                 f"{self.report['flags'].get('astra_winner_contradicts_end_reason', 0)}",
                 f"- serve side observations: tracks and Astra agree {ss.get('side_agree', 0)}, disagree "
                 f"{ss.get('side_disagree', 0)}, tracks only {ss.get('side_geo_only', 0)}, Astra only "
                 f"{ss.get('side_astra_only', 0)}, none {ss.get('side_none', 0)}; server = deeper teammate in "
                 f"{ss.get('server_by_depth', 0)} rallies ({ss.get('server_depth_differs_from_hit', 0)} differ from the serve hit's player)",
                 *self.phase_report(R),
                 "", "## Score model", "",
                 "HMM over padel score states per set (score_model.py): 8 service orders per set (prior: the "
                 "rotation continues across sets with unchanged partners), up to 2 missed points per gap "
                 "(Poisson in the dead time), rallies that are not points, emissions = winner evidence, "
                 "observed server, observed serve side (deuce/ad parity). Forward-backward marginals give "
                 "`winner_team` (argmax) and `confidence`; the Viterbi path gives `score_before` (its "
                 "confidence = posterior of that exact score).", "",
                 "- format per set (log evidence advantage / golden point; switching between sets has prior "
                 f"{P_FORMAT_SWITCH}): " + "; ".join(
                     f"set {x['set']} **{'golden point' if si['golden_point_by_set'][str(x['set'])] else 'advantage'}** "
                     f"({x['advantage']} / {x['golden']})" for x in si["format_log_evidence"]) +
                 f"; `format.golden_point` = {si['golden_point']} (majority of sets)",
                 "",
                 "| set | games (A-B) | P(won A / B) | finished | games | raw fit | complete | servers+sides agree | winner changes | missed points | not points | service order (weight) |",
                 "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for s in sets:
            lines.append(f"| {s['set']} | {s['games'][0]}-{s['games'][1]} | {s['p_won']['A']} / {s['p_won']['B']} | "
                         f"{s['finished']} | {s['games_played']} | "
                         f"{s['games_raw_fit']} | {s['games_complete']} | {s['games_obs_consistent']} | "
                         f"{s['winner_changes']} | {s['missed_points']} | {s['not_points']} | "
                         f"{' '.join(s['order'])} ({s['order_weight']}) |")
        tot = lambda k: sum(s[k] for s in sets)
        miss = [r for r in R if "suspected_missing_point_before" in r["ext"]["flags"]]
        extra = [r for r in R if "suspected_not_a_point" in r["ext"]["flags"]]
        lines += ["",
                  f"- games: **{tot('games_raw_fit')}/{n_g}** fit padel scoring with the chunk answers' winners "
                  f"and servers unchanged and no missed point or non-point (raw fit, the fuse v1 measure); **{tot('games_complete')}/{n_g}** are fully "
                  f"accounted for by the observed rallies (no missed point, no non-point); servers and serve sides "
                  f"agree with the path in {tot('games_obs_consistent')}/{n_g}. The final winners fit by construction.",
                  "- the set score is the Viterbi path's; P(won) is the posterior that each team won the set "
                  "(from the rally that ends it; the remainder: ended by a missed point or unfinished). Sets "
                  "below 0.8 are not settled by the evidence.",
                  f"- winner confidence = P(point won by that team) over {len(confs)} rallies with a winner: {hist}; median "
                  f"{median(confs):.2f}; winners changed from the chunk answer: "
                  f"{self.report['flags'].get('winner_changed_by_score_model', 0)}",
                  f"- score_before confidence: median {median(sbc):.2f}, >= 0.5 in {sum(c >= 0.5 for c in sbc)}/{len(sbc)}",
                  f"- suspected missing points (expected missed >= 0.5) before {len(miss)} rallies: " +
                  ", ".join(f"{r['id']} ({r['start_t']:.0f} s, {r['ext']['score']['missed_before']:.2f})" for r in miss),
                  f"- suspected non-points (P >= 0.5) {len(extra)}: " +
                  ", ".join(f"{r['id']} ({r['start_t']:.0f} s, {r['ext']['score']['p_not_a_point']:.2f})" for r in extra),
                  "", "Per game (Viterbi path):", "",
                  "| set | games before | server | rallies | missed | not points | raw fit | min / mean confidence |",
                  "|---|---|---|---|---|---|---|---|"]
        for g in games:
            lines.append(f"| {g['set']} | {g['games_before'][0]}-{g['games_before'][1]} | {g['server']} | "
                         f"{g['rallies'][0]}..{g['rallies'][-1]} ({len(g['rallies'])}) | {g['missed']} | {g['skips']} | "
                         f"{'yes' if g['raw_ok'] and not g['missed'] and not g['skips'] else 'no'} | "
                         f"{g['min_conf']} / {g['mean_conf']} |")
        return lines + [""]

    # --- report
    def write_report(self, m, issues, ball_stats, sizes):
        R = m["rallies"]
        S = m["shots"]
        E = m["events"]
        si = self.score_info
        cs = self.check_stats
        lines = [f"# Fuse report: {self.id}", "",
                 f"Generated by `pipeline/fuse.py` {VERSION} from cached stage outputs (inputs up to "
                 f"{m['provenance']['generated_at']}).", "",
                 "## Counts", "",
                 f"- rallies {len(R)}, shots {len(S)} (serves {sum(s['type'] == 'serve' for s in S)}, "
                 f"faults {sum(s['outcome'] == 'fault' for s in S)}, lets {sum(s['outcome'] == 'let' for s in S)}), "
                 f"events {len(E)} ({dict(Counter(e['type'] for e in E))})",
                 f"- end reasons: {dict(Counter(r['end_reason'] for r in R))}",
                 f"- winners: {dict(Counter(str(r['winner_team']) for r in R))}; "
                 f"rule source: {dict(Counter(str(r['prov']['winner_team']['rule']) for r in R))}",
                 f"- segments: {dict(Counter(s['kind'] for s in m['segments']))}; warm-up ends {m['video']['warmup_end']} s; "
                 f"play time {sum(s['t1'] - s['t0'] for s in m['segments'] if s['kind'] == 'play'):.0f} s",
                 f"- files: " + ", ".join(f"{k} {v / 1e6:.2f} MB" for k, v in sizes.items()),
                 "", "## Coverage", ""]
        if self.tr.ok:
            n_cov = sum(1 for r in R if r["prov"]["sides"]["source"] == "cv")
            lines += [f"- player tracks: to {self.tr.t_end:.0f} s of {self.source['duration']:.0f} s; "
                      f"sides from tracks in {n_cov}/{len(R)} rallies (rest from the overview)",
                      f"- hits with a tracked hitter position: {cs.get('hits_with_position', 0)}/{cs.get('hits', 0)}"]
        else:
            lines.append("- player tracks: none (sides from the overview, no contact positions)")
        tsx = self.trim_stats
        lines += [f"- rally ends (post-point trimming): {tsx.get('hits_trimmed', 0)} post-point hits cut in "
                  f"{tsx.get('rallies_hits_trimmed', 0)} rallies (ball net/out flight + endings "
                  f"{tsx.get('cut_by_ball_and_endings', 0)}, endings' last hit {tsx.get('cut_by_endings', 0)}, endings "
                  f"'already over' {tsx.get('cut_by_endings_already_over', 0)}); {tsx.get('rallies_end_trimmed', 0)} "
                  f"rally ends moved earlier, {tsx.get('seconds_trimmed', 0):.1f} s in all. Not cut: ball net/out "
                  f"mid-rally flights disputed by endings {tsx.get('ball_net_out_mid_rally_disputed_by_endings', 0)}, "
                  f"without endings {tsx.get('ball_net_out_mid_rally_no_endings', 0)}; endings team mismatch "
                  f"{tsx.get('endings_cut_team_mismatch', 0)}"]
        lines += [f"- phantom hits (docs/PIPELINE.md 'Phantom hits'): {tsx.get('phantom_scored', 0)} non-serve hits "
                  f"scored, {tsx.get('phantom_score_ge_0.5', 0)} with phantom_score >= 0.5; dropped "
                  f"{tsx.get('phantom_dropped', 0)} (>= {PHANTOM_POST_S} s after the endings pass's last hit, endings "
                  f"confidence >= {PHANTOM_POST_CONF}; listed in rally.ext.dropped_hits)",
                  f"- hit times: ball-refined {tsx.get('hit_time_ball', 0)} (flight quality >= {HIT_TIME_MIN_Q}), "
                  f"Astra {tsx.get('hit_time_astra', 0)}"]
        sts = self.shot_type_stats
        lines += [f"- shot types (non-serve): shots.py {sts.get('cv', 0) + sts.get('cv_agrees', 0)} "
                  f"(conf >= {self.shots_min_conf}; {sts.get('cv', 0)} changed from Astra), Astra {sts.get('astra', 0)} "
                  f"(shots.py less sure), Astra without a shots.py record {sts.get('astra_no_cv', 0)}"]
        lines += [f"- ball: {ball_stats.get('windows', 0)} windows ({ball_stats.get('seconds', 0)} s); "
                  f"bounces {ball_stats.get('bounce', 0)}, walls {ball_stats.get('wall', 0)}, net {ball_stats.get('net', 0)}; "
                  f"first-bounce in/out: in {ball_stats.get('bounce_in_True', 0)}, out {ball_stats.get('bounce_in_False', 0)}, "
                  f"unknown {ball_stats.get('bounce_in_None', 0)}; pre-serve {ball_stats.get('pre_serve_bounces', 0)}",
                  f"- ball vs Astra hits (inside ball windows): {ball_stats.get('astra_hits_matched_by_ball_hit_0.3s', 0)}"
                  f"/{ball_stats.get('astra_hits_in_windows', 0)} Astra hits have a ball-track hit within 0.3 s "
                  f"({ball_stats.get('ball_hits', 0)} ball-track hits)",
                  "- hitter within the team (Astra gives the team; docs/PIPELINE.md): " + ", ".join(
                      f"{m} {self.hitter_stats.get('hitter_' + m, 0)} (changed {self.hitter_stats.get('hitter_' + m + '_changed', 0)})"
                      for m in ("serve_depth", "ball_contact", "return_diagonal", "astra", "astra_higher_confidence")),
                  f"- hits with a second Astra call's player (`alternatives`): {self.hitter_stats.get('hits_with_alternatives', 0)}, "
                  f"candidates on both teams {self.hitter_stats.get('team_disagreements', 0)} "
                  f"(team changed {self.hitter_stats.get('team_changed', 0)})",
                  ""]
        lines += self.score_report(R) if self.astra else [
            "## Winners and score", "", "- no Astra annotations: rallies are the local in-play windows "
            "(work/<m>/rallies_local.json); no hits, servers, winners or scores (score model not run)", ""]
        lines += ["## Contradictions and flags", "",
                  f"- hitter on the wrong side of the net (tracks vs team side): {cs.get('hitter_wrong_side', 0)}",
                  f"- alternation breaks (same team hits twice in a row): {cs.get('alternation_breaks', 0)}",
                  f"- line-up (partner pairs) agrees with the player tracker: {cs.get('lineup_agrees_with_tracks', 0)}"
                  f"/{cs.get('lineup_checked', 0)} rallies",
                  f"- server tracked in front of |y| = 5 m: {cs.get('server_not_back', 0)}",
                  f"- rally flags: {dict(sorted(self.report['flags'].items()))}", ""]
        if self.report["contradictions"]:
            lines += ["First contradictions:", ""] + [f"- {c}" for c in self.report["contradictions"][:25]] + [""]
        nerr = sum(lv == "error" for lv, _ in issues)
        lines += ["## Validation", "", f"`model.validate`: {nerr} errors, {len(issues) - nerr} warnings.", ""]
        w = Counter(msg.split(":")[1].strip()[:60] if ":" in msg else msg[:60] for lv, msg in issues if lv == "warning")
        lines += [f"- {k} x{v}" for k, v in w.most_common(10)]
        text = "\n".join(lines) + "\n"
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "fuse_report.md").write_text(text, encoding="utf-8")
        return text


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--match", help="default: the only data/<m>/match_config.json, or $PADEL_MATCH")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--no-endings", action="store_true", help="ignore data/<m>/astra/endings.json (A/B runs)")
    a = ap.parse_args()
    if not a.match:
        import config as C
        a.match = C.default_match()
    Fuser(a.match, use_endings=not a.no_endings).run(quiet=a.quiet)
    return 0


if __name__ == "__main__":
    sys.exit(main())
