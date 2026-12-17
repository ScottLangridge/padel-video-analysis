#!/usr/bin/env python3
"""Fusion stage: cached stage outputs -> data/<match>/match.json + tracks.json (padel-match/2).

Deterministic and re-runnable. Reads only cached outputs, never calls Astra or a detector:

  data/<m>/astra/annotations.json   rallies, hits (hitter, type, serve result), end reasons, line-ups
  data/<m>/astra/overview.json      player appearance, warm-up end, changeovers, breaks
  data/<m>/calibration.json         camera calibration (copied into match.calibration)
  work/<m>/players.json             player tracks, 5 Hz, court metres (optional, may be partial)
  work/<m>/ball.json                ball track group + contact events (optional, may be partial)

Steps (docs/PIPELINE.md "fuse" has the reasoning)
  1. players P1..P4: appearance from the overview (+ tracker colours in ext)
  2. rallies from Astra, with the line-up per rally (`rally.teams`: partners rotate in set 3) and
     the ends per rally (`rally.sides`: player tracks where they agree, else the overview)
  3. shots + hit events; contact_court = the hitter's feet at the hit time from the tracks;
     side-of-net and alternation sanity checks (flags in rally.ext.flags, lower confidence)
  4. winner per rally from (last hitter, end reason), compared with Astra's winner_team and the
     merge's game-fit suggestion (every candidate kept in rally.prov.winner_team.candidates)
  5. padel score reconstruction (Viterbi over score states, advantage and golden point both
     tried) -> score_before per rally, games that fit, the scoring format that fits better
  6. ball: tracks group + bounce/wall/net events with `in` where the geometry decides it
  7. segments: warm-up, play (rally windows), dead, changeover/break (overview)
  8. validate, save, write work/<m>/fuse_report.md

Usage: python3 pipeline/fuse.py [--match court7_2026-12-16] [--quiet]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import model  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.1.0"

# Source video facts (the stage that encodes proxies does not write a manifest yet).
SOURCE = {"path": "assets/Court7___16-12-2026___20-00-46___21-30-17__000__2L_1L_192.168.194.7__04a0b816.mp4",
          "width": 1920, "height": 1080, "fps": 50, "duration": 5354.04}
PROXY_FILE = "match_720p25.mp4"
PROXY = {"width": 1280, "height": 720, "fps": 25}
TITLE = "Court 7, Wed 16 Dec 2026, 20:00"
RECORDED = ("2026-12-16T20:00:46", "2026-12-16T21:30:17")

PLAY_PAD = 0.4          # s added to each side of a rally window for its play segment (validate allows 0.5)
HIT_TRACK_TOL = 0.3     # s: nearest player sample to a hit must be this close
SIDE_MARGIN = 0.5       # m: a hitter this far past the net on the wrong half is a contradiction
SHOT_TYPES = {"serve": "serve", "forehand": "forehand", "backhand": "backhand", "volley": "volley",
              "smash": "smash", "bandeja": "bandeja", "vibora": "vibora", "lob": "lob", "other": "other"}
# Astra's "return" and "off_the_glass" describe the situation, not the stroke: type unknown, kept in ext.
ERROR_REASONS = {"net", "out_left", "out_right", "out_back", "forced_error", "unforced_error", "error"}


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

    def ys(self, pid, t0, t1):
        if not self.ok or pid not in self.p:
            return []
        a, b = max(0, int((t0 - self.t0) * self.rate)), min(self.n, int((t1 - self.t0) * self.rate) + 1)
        return [y for y in self.p[pid]["y"][a:b] if y is not None]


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


# ============================================================================ score model
POINT_NAMES = ("0", "15", "30", "40")


class Scoring:
    """Padel scoring state machine for one set. State (gA, gB, pA, pB) or DONE.
    golden: at 40-40 the next point wins the game. Tie-break at 6-6 (first to 7, by 2)."""

    DONE = "DONE"

    def __init__(self, golden: bool):
        self.golden = golden

    @staticmethod
    def tiebreak(s):
        return s[0] == 6 and s[1] == 6

    def server_index(self, s):
        """Index into the 4-player service rotation of the server of the next point."""
        g = s[0] + s[1]
        if self.tiebreak(s):
            k = s[2] + s[3]
            return (g + (k + 1) // 2) % 4
        return g % 4

    def point(self, s, w):
        gA, gB, pA, pB = s
        pA, pB = (pA + 1, pB) if w == "A" else (pA, pB + 1)
        if self.tiebreak(s):
            if max(pA, pB) >= 7 and abs(pA - pB) >= 2:
                return self.DONE
            if pA >= 10 and pB >= 10:            # keep the state space finite; -4 keeps server phase
                pA, pB = pA - 4, pB - 4
            return (gA, gB, pA, pB)
        hi, lo = max(pA, pB), min(pA, pB)
        won = hi >= 4 and (hi - lo >= 2 or self.golden)
        if not won:
            if pA >= 3 and pB >= 3:              # deuce / advantage
                pA, pB = 3 + (pA > pB), 3 + (pB > pA)
            return (gA, gB, pA, pB)
        gA, gB = (gA + 1, gB) if pA > pB else (gA, gB + 1)
        hi, lo = max(gA, gB), min(gA, gB)
        if (hi >= 6 and hi - lo >= 2) or hi == 7:
            return self.DONE
        return (gA, gB, 0, 0)

    def label(self, s):
        gA, gB, pA, pB = s
        if self.tiebreak(s):
            return [pA, pB]
        if pA >= 3 and pB >= 3:
            return ["AD", "40"] if pA > pB else ["40", "AD"] if pB > pA else ["40", "40"]
        return [POINT_NAMES[pA], POINT_NAMES[pB]]


def rotations(lineup: dict):
    """The 8 possible service orders of a set: [first server, opponent, partner, opponent's partner]."""
    out = []
    for t in ("A", "B"):
        u = other(t)
        for a in lineup[t]:
            for b in lineup[u]:
                a2 = next(p for p in lineup[t] if p != a)
                b2 = next(p for p in lineup[u] if p != b)
                out.append([a, b, a2, b2])
    return out


def flip_cost(p):
    p = min(0.95, max(0.55, p))
    return math.log(p / (1 - p))


def fit_set(points: list, lineup: dict, golden: bool, set_open_gap: float, set_close_gap: float,
            last_set: bool):
    """Viterbi over score states for one set.

    points[i]: {"w": evidence winner or None, "p": its probability, "server": observed server or
    None, "skip": cost of treating the rally as not a point, "gap": seconds since the previous
    rally (dead time in which missed points could hide), "uncovered": the gap touches time no
    Astra chunk saw}.
    Returns the best path over the 8 service orders: per rally the chosen action, the state before
    it, missed points inserted before it, the expected server; plus the total cost and the order.
    """
    sc = Scoring(golden)
    DONE = Scoring.DONE

    def phantom_cost(gap, uncovered):
        if uncovered:
            return 0.8
        if gap < 15:
            return 6.0
        return 1.5 if gap >= 50 else 3.0

    best = None
    for order in rotations(lineup):
        team_of = {p: t for t, ps in lineup.items() for p in ps}

        def serve_cost(s, obs):
            if obs is None:
                return 0.0
            exp = order[sc.server_index(s)]
            if obs == exp:
                return 0.0
            return 0.8 if team_of.get(obs) == team_of.get(exp) else 2.5

        def expand(layer, pc):
            """Up to 2 missed points: state -> (cost, origin state, number of missed points)."""
            pre = {s: (c, s, 0) for s, c in layer.items()}
            frontier = {s: (c, s) for s, c in layer.items()}
            for k in (1, 2):
                nxt = {}
                for s, (c, origin) in frontier.items():
                    if s == DONE:
                        continue
                    for w in ("A", "B"):
                        s2 = sc.point(s, w)
                        if s2 not in nxt or c + pc < nxt[s2][0] - 1e-12:
                            nxt[s2] = (c + pc, origin)
                for s2, (c2, origin) in nxt.items():
                    if s2 not in pre or c2 < pre[s2][0] - 1e-12:
                        pre[s2] = (c2, origin, k)
                frontier = nxt
            return pre

        layer = {(0, 0, 0, 0): 0.0}
        pres, outs = [], []
        for i, pt in enumerate(points):
            pre = expand(layer, phantom_cost(set_open_gap if i == 0 else pt["gap"], pt["uncovered"]))
            out = {}
            for s, (c, _, _) in pre.items():
                cands = [("skip", s, c + (pt["skip"] if s != DONE else min(pt["skip"], 8.0)))]
                if s != DONE:
                    sv = serve_cost(s, pt["server"])
                    for w in ("A", "B"):
                        wc = 0.0 if pt["w"] in (None, w) else flip_cost(pt["p"])
                        cands.append((w, sc.point(s, w), c + sv + wc))
                for act, s2, c2 in cands:
                    if s2 not in out or c2 < out[s2][0] - 1e-12:
                        out[s2] = (c2, s, act)
            pres.append(pre)
            outs.append(out)
            layer = {s: v[0] for s, v in out.items()}
        closing = expand(layer, phantom_cost(set_close_gap, False))
        final = {s: (c + (0.0 if s == DONE else (3.0 if last_set else 6.0)), origin, k)
                 for s, (c, origin, k) in closing.items()}
        s_end, (cost, s, n_end) = min(final.items(), key=lambda kv: (kv[1][0], str(kv[0])))
        if best is not None and cost >= best["cost"] - 1e-12:
            continue
        path = [None] * len(points)
        for i in range(len(points) - 1, -1, -1):
            _, pre_s, act = outs[i][s]
            _, origin, k = pres[i][pre_s]
            path[i] = {"act": act, "state": pre_s, "phantoms": k,
                       "server": None if pre_s == DONE else order[sc.server_index(pre_s)]}
            s = origin
        best = {"cost": cost, "order": order, "path": path, "end_state": s_end,
                "phantoms_at_end": n_end, "golden": golden}
    return best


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
    def __init__(self, match_id: str):
        self.id = match_id
        self.data = ROOT / "data" / match_id
        cfg = load_config(self.data)
        video = cfg.get("video") or {}
        self.source = {**SOURCE, **(video.get("source") or {})}
        self.proxy = {**PROXY, **{k: v for k, v in (video.get("proxy") or {}).items() if k != "path"}}
        self.proxy_file = os.path.basename((video.get("proxy") or {}).get("path") or PROXY_FILE)
        self.title = cfg.get("title") or TITLE
        self.recorded = (cfg.get("recorded_at") or RECORDED[0], cfg.get("recorded_end") or RECORDED[1])
        self.work = ROOT / "work" / match_id
        self.paths = {
            "annotations": self.data / "astra" / "annotations.json",
            "overview": self.data / "astra" / "overview.json",
            "calibration": self.data / "calibration.json",
            "players": self.work / "players.json",
            "ball": self.work / "ball.json",
        }
        self.ann = read_json(self.paths["annotations"])
        self.ov = read_json(self.paths["overview"])
        self.cal = read_json(self.paths["calibration"])
        self.tr = Tracks(read_json(self.paths["players"]))
        self.ball = read_json(self.paths["ball"])
        if not self.ann or not self.ov:
            raise SystemExit("fuse: needs data/<m>/astra/annotations.json and overview.json (run astra_merge)")
        self.lineups = self.ann.get("lineups") or self.ov.get("lineups")
        self.report = {"flags": Counter(), "notes": [], "contradictions": []}
        self.check_stats_pre = Counter()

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

    def uncovered(self, a, b):
        """True if [a, b] touches time that no answered Astra chunk covered."""
        chunks = read_json(self.data / "astra" / "chunks.json") or {}
        spans = [(c["start_s"], c["start_s"] + c["dur_s"]) for c in chunks.get("chunks", [])]
        t = a
        for s, e in sorted(spans):
            if s > t + 1e-6:
                break
            t = max(t, e)
        return t < b - 1e-6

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
                        outcome = "winner" if ar["end_reason"] in ("winner",) else outcome
                else:
                    outcome = "in"
                if last and not (is_serve and outcome in ("fault", "let")):
                    er = ar["end_reason"]
                    outcome = ("winner" if er == "winner" else er if er in model.ERROR_OUTCOMES
                               else "unknown" if er in ERROR_REASONS or er == "unknown" else outcome)
                    if is_serve and outcome in model.ERROR_OUTCOMES:
                        outcome = "fault"
                stype = SHOT_TYPES.get(h["shot_type"], "unknown")
                shot = {"id": sid, "rally_id": rid, "index": k, "type": stype, "outcome": outcome,
                        "attempt": None, "fault_reason": "unknown" if outcome == "fault" else None,
                        "confidence": r3(h["confidence"]), "source": "astra",
                        "prov": {"type": {"source": "astra", "confidence": 0.5,
                                          "note": "Astra shot types are weak (fps 1, res 240)"}},
                        "ext": {"astra_type": h["shot_type"]} if stype != h["shot_type"] else {}}
                if h.get("_fixed"):
                    shot["ext"]["serve_result_astra"] = "in"
                    shot["prov"]["outcome"] = {"source": "fused", "confidence": 0.6,
                                               "note": "Astra said in, but the server served again"}
                rshots.append(shot)
                revents.append({"type": "hit", "t": r3(h["t"]), "px": None, "court": None, "z": None,
                                "rally_id": rid, "shot_id": sid, "player": h["player"], "in": None,
                                "pre_serve": None, "wall": None, "confidence": r3(h["confidence"]),
                                "source": "astra", "prov": {}, "ext": {}})
            er = ar["end_reason"]
            end_reason = ("error" if er in ("forced_error", "unforced_error") else er
                          if er in model.END_REASONS else "unknown")
            rally = {
                "id": rid, "index": idx, "start_t": r3(st), "end_t": r3(et), "serve_t": None,
                "server": None, "serving_team": None, "sides": sides, "teams": lineup,
                "winner_team": None, "end_reason": end_reason, "last_hitter": None,
                "score_before": None, "confidence": None, "source": "fused",
                "prov": {"end_reason": {"source": "astra", "confidence": r3(ar.get("end_confidence"))},
                         "sides": {"source": side_src, "confidence": 0.9 if side_src == "cv" else 0.8,
                                   "note": "player tracks" if side_src == "cv" else f"overview ({why})"},
                         "teams": {"source": "astra", "note": "line-up from the overview + stills (astra_merge)"}},
                "ext": {"astra_id": ar["id"], "set": ar.get("set"), "astra_server": ar.get("server"),
                        "astra_last_hitter": ar.get("last_hitter"), "astra_end_reason": er,
                        "astra_winner_team": ar.get("winner_team"),
                        "winner_team_game_fit": ar.get("winner_team_game_fit"),
                        "end_confidence": ar.get("end_confidence"), "notes": ar.get("notes"),
                        "chunks": ar.get("chunks"), "flags": flags,
                        "dead_ball_hits": [{"t": h["t"], "player": h["player"]} for h in dead_hits]},
                "_hits": keep, "_shots": rshots, "_events": revents,
            }
            rallies.append(rally)
        self.rallies = rallies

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

    # --- 4. winner logic
    def winners(self):
        for r in self.rallies:
            lineup = r["teams"]
            lh = r["last_hitter"]
            lt = self.team_in(lineup, lh) if lh else None
            er, ar = r["end_reason"], r["ext"]["astra_end_reason"]
            if er == "winner":
                rule = lt
            elif er in ERROR_REASONS or ar in ERROR_REASONS:
                rule = other(lt)
            elif er == "double_fault":
                rule = other(r["serving_team"])
            else:
                rule = None
            astra = r["ext"]["astra_winner_team"] if r["ext"]["astra_winner_team"] in ("A", "B") else None
            fit = r["ext"]["winner_team_game_fit"]
            conf = r["ext"]["end_confidence"] or 0.3
            flags = r["ext"]["flags"]
            # Documented rule (docs/PIPELINE.md): the (last hitter, end reason) semantics decide;
            # Astra's own winner_team only when that rule has no answer. The game-fit suggestion and
            # the score reconstruction never overwrite it; they lower the confidence instead.
            if rule is not None:
                pick, src, p = rule, "rule", conf
                if astra is not None and astra != rule:
                    flags.append("astra_winner_contradicts_end_reason")
                    p = 0.5
            elif astra is not None:
                pick, src, p = astra, "astra", conf * 0.7
            else:
                pick, src, p = None, None, 0.0
            if "last_hitter_differs_from_last_hit" in flags:
                p *= 0.7
            r["_ev"] = {"w": pick, "p": p, "src": src}
            r["winner_team"] = pick
            r["prov"]["winner_team"] = {"source": "fused", "confidence": r3(p), "rule": src,
                                        "candidates": {"rule": rule, "astra": astra, "game_fit": fit}}

    # --- 5. score reconstruction
    def score(self):
        sets = {}
        for r in self.rallies:
            sets.setdefault(r["ext"]["set"] or 1, []).append(r)
        set_ids = sorted(sets)
        changeovers = [c["t_s"] for c in self.ov.get("changeovers", [])]
        bounds = [self.ov.get("match_start_s") or 0] + changeovers + [self.ov.get("match_end_s") or self.source["duration"]]
        results = {}
        for golden in (False, True):
            res = []
            for si, sid in enumerate(set_ids):
                rs = sets[sid]
                pts = []
                for j, r in enumerate(rs):
                    prev_end = rs[j - 1]["end_t"] if j else None
                    nh = len(r["_shots"])
                    skip = 5.0
                    if nh <= 1:
                        skip = 1.0
                    if r["_ev"]["w"] is None:
                        skip = min(skip, 1.5)
                    if "cut_by_chunk_edge" in r["ext"]["flags"]:
                        skip = max(0.5, skip - 1.0)
                    srv = r["server"]
                    pts.append({"w": r["_ev"]["w"], "p": r["_ev"]["p"], "server": srv, "skip": skip,
                                "gap": (r["start_t"] - prev_end) if prev_end is not None else 999,
                                "uncovered": prev_end is not None and self.uncovered(prev_end, r["start_t"])})
                t_open = bounds[si] if si < len(bounds) else rs[0]["start_t"]
                t_close = bounds[si + 1] if si + 1 < len(bounds) else rs[-1]["end_t"]
                best = fit_set(pts, rs[0]["teams"], golden,
                               set_open_gap=rs[0]["start_t"] - t_open,
                               set_close_gap=t_close - rs[-1]["end_t"],
                               last_set=si == len(set_ids) - 1)
                res.append(best)
            results[golden] = res
        cost = {g: sum(b["cost"] for b in res) for g, res in results.items()}
        golden = cost[True] < cost[False] - 1e-9
        self.score_info = {"cost_advantage": round(cost[False], 3), "cost_golden": round(cost[True], 3),
                           "golden_point": golden}
        chosen, alt = results[golden], results[not golden]
        sc = Scoring(golden)
        sc_alt = Scoring(not golden)
        completed = []          # finished sets so far [[gA, gB], ...]
        games_summary = []
        for si, sid in enumerate(set_ids):
            rs, best, best_alt = sets[sid], chosen[si], alt[si]
            cur_game, game_ok = None, True
            set_games = []
            for r, step, astep in zip(rs, best["path"], best_alt["path"]):
                s = step["state"]
                ext = r["ext"]
                fit_w = step["act"] if step["act"] in ("A", "B") else None
                ev = r["_ev"]["w"]
                ext["score"] = {"fit_winner": fit_w, "skipped_as_not_a_point": step["act"] == "skip",
                                "missed_points_before": step["phantoms"], "expected_server": step["server"],
                                "alt_format_fit_winner": astep["act"] if astep["act"] in ("A", "B") else None,
                                "alt_format_score_before": None if astep["state"] == Scoring.DONE else {
                                    "games": list(astep["state"][:2]), "points": sc_alt.label(astep["state"])}}
                r["prov"]["winner_team"]["candidates"]["score_fit"] = fit_w
                r["prov"]["winner_team"]["candidates"]["score_fit_alt_format"] = ext["score"]["alt_format_fit_winner"]
                if s == Scoring.DONE:
                    r["score_before"] = None
                    ext["flags"].append("after_reconstructed_set_end")
                else:
                    srv_team = self.team_in(r["teams"], step["server"])
                    r["score_before"] = {"sets": [list(x) for x in completed], "games": [s[0], s[1]],
                                         "points": sc.label(s), "serving_team": srv_team}
                    # game bookkeeping for the report
                    gkey = (s[0], s[1])
                    if gkey != cur_game:
                        if cur_game is not None:
                            set_games.append(game_ok)
                        cur_game, game_ok = gkey, True
                    if step["phantoms"] or step["act"] == "skip" or (ev and fit_w and ev != fit_w) \
                            or (r["server"] and r["server"] != step["server"]):
                        game_ok = False
                # confidence
                p = r["_ev"]["p"]
                if fit_w is None and ev is None:
                    p = 0.0
                elif ev is None:
                    r["winner_team"] = fit_w        # no direct evidence: the score fit is the only guess
                    r["prov"]["winner_team"]["rule"] = "score_fit"
                    p = 0.3
                elif fit_w is not None and fit_w != ev:
                    ext["flags"].append("winner_conflicts_score_reconstruction")
                    p = min(p, 0.35)
                elif fit_w is None:
                    p = min(p, 0.3)
                if r["end_reason"] == "let":
                    r["winner_team"], p = None, 0.0
                r["prov"]["winner_team"]["confidence"] = r3(p)
                r["confidence"] = r3(p)
                sb_conf = 0.25 if step["phantoms"] or step["act"] == "skip" else 0.5
                r["prov"]["score_before"] = {"source": "fused", "confidence": sb_conf,
                                             "note": f"padel score reconstruction ({'golden point' if golden else 'advantage'})"}
            if cur_game is not None:
                set_games.append(game_ok)
            end = best["end_state"]
            # the set result: replay the last state through the remaining path
            final = self._final_games(best, rs, sc)
            completed.append(final)
            games_summary.append({"set": sid, "games": final, "order": best["order"],
                                  "finished": end == Scoring.DONE, "games_played": len(set_games),
                                  "games_fit_as_is": sum(set_games), "cost": round(best["cost"], 3),
                                  "missed_points": sum(st["phantoms"] for st in best["path"]) + best["phantoms_at_end"],
                                  "skipped_rallies": sum(st["act"] == "skip" for st in best["path"]),
                                  "winner_flips": sum(1 for r, st in zip(rs, best["path"])
                                                      if st["act"] in ("A", "B") and r["_ev"]["w"]
                                                      and st["act"] != r["_ev"]["w"])})
        self.score_info["sets"] = games_summary
        self.score_info["alt_sets"] = [{"set": sid, "cost": round(b["cost"], 3), "finished": b["end_state"] == Scoring.DONE}
                                       for sid, b in zip(set_ids, alt)]

    @staticmethod
    def _final_games(best, rs, sc):
        """Games of the set at its end (count the game that the final DONE transition won)."""
        last = None
        for r, st in zip(rs, best["path"]):
            s = st["state"]
            if s != Scoring.DONE:
                act = st["act"]
                last = sc.point(s, act) if act in ("A", "B") else s
                if last == Scoring.DONE:
                    gA, gB = s[0], s[1]
                    if sc.tiebreak(s):
                        return [7, 6] if act == "A" else [6, 7]
                    return [gA + 1, gB] if act == "A" else [gA, gB + 1]
        if last is None or last == Scoring.DONE:
            return [0, 0]
        return [last[0], last[1]]

    # --- 6. ball
    def ball_events(self):
        out, stats = [], Counter()
        if not self.ball:
            return out, stats
        win = [(w["t0"], w["t1"]) for w in self.ball.get("windows", [])]
        stats["windows"] = len(win)
        stats["seconds"] = round(sum(b - a for a, b in win), 1)
        rally_at = lambda t: next((r for r in self.rallies if r["start_t"] - 0.5 <= t <= r["end_t"] + 0.5), None)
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
            stats[e["type"]] += 1
            r = rally_at(e["t"])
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
                    s, h = prior[-1]
                    ev["shot_id"] = s["id"]
                    if e["type"] == "bounce" and ev["court"]:
                        first = not any(x["type"] == "bounce" and x["shot_id"] == s["id"] for x in out)
                        if first:
                            ev["in"] = self.bounce_in(r, s, h, ev["court"])
                            stats[f"bounce_in_{ev['in']}"] += 1
            out.append(ev)
        return out, stats

    def choose_hitters(self):
        """Astra's hitter is reliable at TEAM level only (it agrees with the tracks' ends 1339/1339,
        but two Astra calls named the same player for only 12 of 19 shared hits). So the team comes
        from Astra and the player within the team from geometry, first rule that decides:
          1. serve_depth: a serve; one teammate at least 2.5 m deeper (|y|) than the partner
             (both-back serve formations stay undecided);
          2. ball_contact: a ball-track hit within 0.3 s; one teammate within 2.5 m of it and the
             other at least 1.5 m further away (ball contact positions can be wrong, so serves
             are decided by depth first);
          3. return_diagonal: the shot after the deciding serve; exactly one receiver on the other
             side of the centre line (x) from the server, both |x| > 0.3 m;
          4. astra: Astra's player, at reduced confidence.
        The method and Astra's original player are kept in event.prov.player."""
        stats = Counter()
        ball_hits = [e for e in (self.ball or {}).get("events", []) if e["type"] == "hit" and e.get("court")]
        for r in self.rallies:
            lineup = r["teams"]
            pairs = list(zip(r["_shots"], r["_events"]))
            serve_k = max((k for k, (s, _) in enumerate(pairs) if s["type"] == "serve"), default=None)
            for k, (s, e) in enumerate(pairs):
                team = self.team_in(lineup, e["player"])
                mates = lineup.get(team, [])
                pos = {p: self.tr.at(p, e["t"]) for p in mates}
                pos = {p: v for p, v in pos.items() if v}
                pick, method, conf, note = None, None, None, None
                if pick is None and s["type"] == "serve" and len(pos) == 2:
                    (pa, va), (pb, vb) = sorted(pos.items(), key=lambda kv: -abs(kv[1][1]))
                    if abs(va[1]) - abs(vb[1]) >= 2.5:
                        pick, method, conf = pa, "serve_depth", 0.85
                        note = f"{pa} at |y|={abs(va[1]):.1f} m, partner at {abs(vb[1]):.1f} m"
                bh = [b for b in ball_hits if abs(b["t"] - e["t"]) <= 0.3]
                if pick is None and bh and len(pos) == 2:
                    b = min(bh, key=lambda b: abs(b["t"] - e["t"]))
                    d = sorted((math.hypot(v[0] - b["court"][0], v[1] - b["court"][1]), p) for p, v in pos.items())
                    if d[0][0] <= 2.5 and d[1][0] - d[0][0] >= 1.5:
                        pick, method, conf = d[0][1], "ball_contact", 0.8
                        note = f"ball contact {d[0][0]:.1f} m from {d[0][1]}, {d[1][0]:.1f} m from {d[1][1]}"
                if pick is None and serve_k is not None and k == serve_k + 1 and len(pos) == 2:
                    srv = self.tr.at(pairs[serve_k][1]["player"], pairs[serve_k][1]["t"])
                    if srv and abs(srv[0]) > 0.3 and all(abs(v[0]) > 0.3 for v in pos.values()):
                        diag = [p for p, v in pos.items() if (v[0] < 0) != (srv[0] < 0)]
                        if len(diag) == 1:
                            pick, method, conf = diag[0], "return_diagonal", 0.85
                            note = f"receiver diagonal to the server (server x={srv[0]:+.1f} m)"
                astra_p = e["player"]
                if pick is None:
                    pick, method, conf = astra_p, "astra", r3((e["confidence"] or 0.5) * 0.7)
                    note = "Astra's player; only its team is reliable"
                stats[f"hitter_{method}"] += 1
                if pick != astra_p:
                    stats[f"hitter_{method}_changed"] += 1
                    r["ext"]["flags"].append("hitter_changed_from_astra")
                e["player"] = pick
                e["confidence"] = conf
                e["prov"]["player"] = {"source": "astra" if method == "astra" else "fused", "confidence": conf,
                                       "method": method, "astra_player": astra_p,
                                       "astra_confidence": s["confidence"], "note": note}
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
        self.choose_hitters()
        self.summaries_and_checks()
        self.winners()
        self.score()
        ball_events, ball_stats = self.ball_events()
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
        inputs = [p for p in self.paths.values() if p.exists()]
        cal = dict(self.cal) if self.cal else None
        match = {
            "schema": model.SCHEMA, "id": self.id, "title": self.title,
            "recorded_at": self.recorded[0], "recorded_end": self.recorded[1],
            "format": {"golden_point": self.score_info["golden_point"], "sets": 3, "final_set": "set"},
            "video": {"source": dict(self.source), "proxy": {"path": proxy_rel, **self.proxy}, "warmup_end": warmup_end},
            "calibration": cal,
            "teams": {"A": {"name": "Team A"}, "B": {"name": "Team B"}},
            "players": self.players(),
            "rallies": rallies, "shots": shots, "events": events, "segments": segments,
            "tracks": self.tracks() or None,
            "sidecars": {"tracks": "tracks.json"},
            "provenance": {
                "pipeline_version": VERSION,
                "generated_at": mtime_iso(inputs + [Path(__file__)]),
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
                     "notes": self.ann.get("source")},
                    {"name": "fuse", "version": VERSION, "outputs": [f"data/{self.id}/match.json", f"data/{self.id}/tracks.json"],
                     "produced": ["rallies.winner_team", "rallies.score_before", "rallies.sides", "rallies.teams",
                                  "segments", "format.golden_point"],
                     "params": {"play_pad_s": PLAY_PAD, "hit_track_tol_s": HIT_TRACK_TOL, "side_margin_m": SIDE_MARGIN}},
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

    def ensure_proxy_link(self, rel):
        link = ROOT / rel
        target = ROOT / "work" / "proxy" / self.proxy_file
        if link.exists() or not target.exists():
            return
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            link.unlink()
        link.symlink_to(os.path.relpath(target, link.parent))

    # --- report
    def write_report(self, m, issues, ball_stats, sizes):
        R = m["rallies"]
        S = m["shots"]
        E = m["events"]
        si = self.score_info
        cs = self.check_stats
        ann_games = self.ann.get("summary", {}).get("game_verdicts", {})
        ann_fit = sum(v for k, v in ann_games.items() if k in ("valid", "golden_ok"))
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
        lines += [f"- ball: {ball_stats.get('windows', 0)} windows ({ball_stats.get('seconds', 0)} s); "
                  f"bounces {ball_stats.get('bounce', 0)}, walls {ball_stats.get('wall', 0)}, net {ball_stats.get('net', 0)}; "
                  f"first-bounce in/out: in {ball_stats.get('bounce_in_True', 0)}, out {ball_stats.get('bounce_in_False', 0)}, "
                  f"unknown {ball_stats.get('bounce_in_None', 0)}; pre-serve {ball_stats.get('pre_serve_bounces', 0)}",
                  f"- ball vs Astra hits (inside ball windows): {ball_stats.get('astra_hits_matched_by_ball_hit_0.3s', 0)}"
                  f"/{ball_stats.get('astra_hits_in_windows', 0)} Astra hits have a ball-track hit within 0.3 s "
                  f"({ball_stats.get('ball_hits', 0)} ball-track hits)",
                  "- hitter within the team (Astra gives the team; docs/PIPELINE.md): " + ", ".join(
                      f"{m} {self.hitter_stats.get('hitter_' + m, 0)} (changed {self.hitter_stats.get('hitter_' + m + '_changed', 0)})"
                      for m in ("serve_depth", "ball_contact", "return_diagonal", "astra")),
                  "", "## Winner logic", "",
                  "Rule: the winner follows from the last hit's player and the end reason (winner -> the "
                  "hitter's team; net/out/forced or unforced error -> the other team; double fault -> the "
                  "receivers). Astra's winner_team is used only when that rule has no answer. Game-fit and "
                  "score-fit winners are kept as candidates and lower the confidence when they disagree.", "",
                  f"- rule vs Astra winner_team disagreements: {self.report['flags'].get('astra_winner_contradicts_end_reason', 0)}",
                  f"- rallies where the merge's game-fit suggestion differs: "
                  f"{sum(1 for r in R if r['ext'].get('winner_team_game_fit'))}",
                  f"- rallies where the score reconstruction prefers the other winner: "
                  f"{self.report['flags'].get('winner_conflicts_score_reconstruction', 0)}",
                  f"- winner unknown after fusion: {sum(1 for r in R if r['winner_team'] is None)}",
                  "", "## Score reconstruction", "",
                  f"Viterbi over padel score states per set (8 service orders tried, missed points and "
                  f"non-point fragments allowed at a cost). Total cost: advantage {si['cost_advantage']}, "
                  f"golden point {si['cost_golden']} -> **{'golden point' if si['golden_point'] else 'advantage'}** fits better.", "",
                  "| set | games (A-B) | finished | games | games fit as-is | winner flips | missed points | skipped rallies | service order |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for s in si["sets"]:
            lines.append(f"| {s['set']} | {s['games'][0]}-{s['games'][1]} | {s['finished']} | {s['games_played']} | "
                         f"{s['games_fit_as_is']} | {s['winner_flips']} | {s['missed_points']} | {s['skipped_rallies']} | "
                         f"{' '.join(s['order'])} |")
        tot = sum(s["games_played"] for s in si["sets"])
        fit = sum(s["games_fit_as_is"] for s in si["sets"])
        lines += ["", f"Games that fit padel scoring with Astra's winners and servers unchanged: **{fit}/{tot}** "
                      f"(the merge's naive per-server check: {ann_fit}/{sum(ann_games.values())}). "
                      "Team letters in set 3 follow the set-3 line-up (A = P1+P4). The fit is weakly determined: "
                      "Astra's point winners are close to coin flips (many winner flips are cheap), so a single "
                      "changed hitter can move a set result (set 1 flipped between 3-6 and 6-3 during development). "
                      "Treat score_before as a plausible reconstruction (prov confidence <= 0.5), not as the score.", "",
                  "## Contradictions and flags", "",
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
    ap.add_argument("--match", default="court7_2026-12-16")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    Fuser(a.match).run(quiet=a.quiet)
    return 0


if __name__ == "__main__":
    sys.exit(main())
