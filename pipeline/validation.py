"""model.validate: structural and consistency checks of a match dict (docs/SCHEMA.md).
Stdlib only."""

from __future__ import annotations

import copy
import math
import os
import sys

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from geometry import apply_h, court_from_px, px_from_court  # noqa: E402
from overrides import normalise  # noqa: E402
from schema import (END_REASONS, ERROR_OUTCOMES, ERROR_TYPES, EVENT_TYPES, FAULT_REASONS,  # noqa: E402
                    PHASE_KINDS, POINT_LABELS, SCHEMA, SEGMENT_KINDS, SHOT_OUTCOMES, SHOT_TYPES, SOURCES,
                    SUMMARY_FIELDS, TEAMS, WALLS)
from score import is_scored  # noqa: E402

# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate(match) -> list:
    """Return a list of (level, message) with level 'error' or 'warning'. `match` is a dict, or a
    record with to_dict() (model.Match)."""
    m = match.to_dict() if hasattr(match, "to_dict") else match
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
