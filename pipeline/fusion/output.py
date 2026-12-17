"""Steps 1, 6, 7: players, ball events, segments and track groups, and the match.json document."""
from __future__ import annotations

import os
from collections import Counter

import config as C
import model

from .common import BALL_MIN_CONF, FLIGHT_NEAR_TOL, r3

PLAY_PAD = 0.4          # s added to each side of a rally window for its play segment (validate allows 0.5)
RALLY_EVENT_PAD_S = 0.5     # a ball event this close to a rally window belongs to it (by time)
TRIMMED_END_SLACK_S = 0.4   # ball events this long after a trimmed rally end are dropped
PRE_SERVE_BOUNCE_S = 2.0    # a bounce this soon before the serve is the server's pre-serve bounce
SPECIAL_MIN_S = 1.0         # overview changeovers / breaks shorter than this inside dead time are ignored
TRACK_GAP_S = 10            # split player-track spans at >= this long with nobody tracked
PLAYER_TRACK_COLUMNS = {"x": {"unit": "m", "scale": 0.01}, "y": {"unit": "m", "scale": 0.01},
                        "bx": {"unit": "px", "scale": 1}, "by": {"unit": "px", "scale": 1},
                        "bw": {"unit": "px", "scale": 1}, "bh": {"unit": "px", "scale": 1},
                        "conf": {"unit": "", "scale": 0.01}}


def players(inp, ov, lineups):
    out = []
    trp = (inp.tr.doc or {}).get("players", {}) if inp.tr.ok else {}
    defaults = {p.id: p for p in model.default_players()}
    first = lineups[0]["teams"]
    for d in ov["players"]:
        pid = d["id"]
        tp = trp.get(pid, {})
        out.append({
            "id": pid, "team": C.team_in(first, pid), "name": f"Player {pid[1:]}",
            "colour": defaults[pid].colour, "appearance": d["descriptor"].split(".")[0],
            "handedness": None,
            "ext": {"appearance_full": d["descriptor"], "start_end": d.get("start_end"),
                    "start_position": d.get("start_position"),
                    "tracker_appearance": tp.get("appearance"), "tracker_colours": tp.get("colours"),
                    "track_coverage": tp.get("coverage")},
        })
    return sorted(out, key=lambda p: p["id"])


def bounce_in(r, shot, hit, court):
    """First bounce after a hit: in the opponents' half (a serve: the diagonal service box)?"""
    x, y = court
    team = C.team_in(r["teams"], hit["player"])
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


def ball_events(works, ball):
    """ball.json bounce / wall / net events -> match.json events, assigned to rallies and shots;
    the first bounce after a hit gets `in`. Returns (events, stats)."""
    out, stats = [], Counter()
    if not ball:
        return out, stats
    win = [(w["t0"], w["t1"]) for w in ball.get("windows", [])]
    stats["windows"] = len(win)
    stats["seconds"] = round(sum(b - a for a, b in win), 1)
    by_astra = {w.out["ext"].get("astra_id"): w for w in works}
    rally_time = lambda t: next((w for w in works if w.out["start_t"] - RALLY_EVENT_PAD_S <= t
                                 <= w.out["end_t"] + RALLY_EVENT_PAD_S), None)
    rally_at = lambda e: by_astra.get((e.get("ext") or {}).get("rally_id")) or rally_time(e["t"])
    astra_hits = [(e["t"], w) for w in works for e in w.events]
    ball_hits = [e for e in ball["events"] if e["type"] == "hit"]
    in_win = [t for t, _ in astra_hits if any(a <= t <= b for a, b in win)]
    stats["astra_hits_in_windows"] = len(in_win)
    stats["astra_hits_matched_by_ball_hit_0.3s"] = sum(
        1 for t in in_win if any(abs(t - e["t"]) <= FLIGHT_NEAR_TOL for e in ball_hits))
    stats["ball_hits"] = len(ball_hits)
    for e in sorted(ball["events"], key=lambda e: e["t"]):
        if e["type"] not in ("bounce", "wall", "net"):
            continue
        if (e.get("conf") or 0) < BALL_MIN_CONF:       # docs/BALL.md: decisions only above 0.5
            stats[f"{e['type']}_low_conf_dropped"] += 1
            continue
        w = rally_at(e)
        r = w.out if w is not None else None
        if w is not None and w.trimmed_end and e["t"] > r["end_t"] + TRIMMED_END_SLACK_S:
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
        if w is not None:
            pairs = [(s, h) for s, h in zip(w.shots, w.events)]
            prior = [(s, h) for s, h in pairs if h["t"] <= e["t"]]
            if not prior:
                if e["type"] == "bounce" and pairs and pairs[0][0]["type"] == "serve" \
                        and pairs[0][1]["t"] - e["t"] <= PRE_SERVE_BOUNCE_S:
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
                        ev["in"] = bounce_in(r, s, h, ev["court"])
                        stats[f"bounce_in_{ev['in']}"] += 1
        out.append(ev)
    return out, stats


def segments(works, ov, dur):
    by_id = {}
    for w in works:
        by_id.setdefault(w.id, w.out)
    plays = []
    for w in works:
        r = w.out
        plays.append([max(0.0, r["start_t"] - PLAY_PAD), min(dur, r["end_t"] + PLAY_PAD), r["id"]])
    for a, b in zip(plays, plays[1:]):
        if a[1] > b[0]:
            mid = round((by_id[a[2]]["end_t"] + by_id[b[2]]["start_t"]) / 2, 3)
            a[1], b[0] = mid, mid
    special = [(p["start_s"], p["end_s"], p["kind"]) for p in ov.get("periods", [])
               if p["kind"] in ("changeover", "break")]
    segs = []

    def fill(t0, t1, default):
        """Cover [t0, t1] with `default`, carving out overview changeovers/breaks."""
        cuts = sorted((max(t0, a), min(t1, b), k) for a, b, k in special if min(t1, b) - max(t0, a) > SPECIAL_MIN_S)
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


def tracks(inp):
    """match.json track groups: the player tracks (spans split at long untracked gaps) and the
    ball group from ball.json."""
    groups = {}
    tr = inp.tr
    if tr.ok:
        cols = PLAYER_TRACK_COLUMNS
        g = model.make_track_group(tr.rate, cols, source="cv")
        P = tr.p
        pids = sorted(P)
        any_v = [any(P[p]["x"][i] is not None for p in pids) for i in range(tr.n)]
        gap_n = int(TRACK_GAP_S * tr.rate)
        i = 0
        n = tr.n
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
            model.add_track_span(g, tr.t0 + i / tr.rate, data)
            i = j
        groups["players"] = g
    if inp.ball and inp.ball.get("group"):
        bg = inp.ball["group"]
        groups["ball"] = {"rate_hz": bg["rate_hz"], "columns": bg["columns"],
                          "spans": sorted(bg["spans"], key=lambda s: s["t0"]), "source": bg.get("source", "cv")}
    return groups


def match_format(phases):
    """The first match phase's `format` (match_config phases), {} without one."""
    ph = next((p for p in phases or [] if p["kind"] == "match"), None)
    return (ph or {}).get("format") or {}


def proxy_rel(inp):
    """match.json video.proxy.path: work/<m>/proxy/<the configured proxy's file name>."""
    return f"work/{inp.match_id}/proxy/{inp.proxy_file}"


def ensure_proxy_link(inp, root):
    """court7 keeps its proxies in the shared work/proxy/: link work/<m>/proxy/<file> to it so
    match.json's proxy path resolves. A new match has its own proxy there already."""
    link = root / proxy_rel(inp)
    target = root / "work" / "proxy" / inp.proxy_file
    if link.exists() or not target.exists():
        return
    if C.media(inp.match_id)["p360"].parent != target.parent:
        return      # only the shared work/proxy/ layout (court7); a new match has its own proxy
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink():
        link.unlink()
    link.symlink_to(os.path.relpath(target, link.parent))
