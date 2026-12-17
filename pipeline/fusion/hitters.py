"""Step 3: the hitter of every hit (team from Astra, player within the team from geometry), then
the rally summaries and the hitter sanity checks (alternation, side of the net)."""
from __future__ import annotations

import math

import lineup_rules
from schema import PLAYER_IDS

from .common import r3

SIDE_MARGIN = 0.5       # m: a hitter this far past the net on the wrong half is a contradiction
SERVE_DEPTH_GAP_M = 2.5     # serve_depth: one teammate at least this much deeper (|y|) than the partner
BALL_NEAR_M = 2.5           # ball_contact: one player within this of the ball...
BALL_MARGIN_M = 1.5         # ...and at least this much nearer than every other
DIAGONAL_MIN_X_M = 0.3      # return_diagonal: server and receivers this far off the centre line
CONF_SERVE_DEPTH = 0.85
CONF_BALL_HIT, CONF_BALL_TRACK = 0.8, 0.7   # ball_contact from a ball-track hit / a track sample
CONF_RETURN_DIAGONAL = 0.85
ASTRA_PLAYER_SCALE = 0.7        # Astra's player: only its team is reliable
ASTRA_SPLIT_SCALE = 0.5         # ...lower again when two Astra calls named different players
ASTRA_TEAM_CHANGED_CONF = 0.3   # the team changed and only the other call named someone in it
ALTERNATION_SCALE = 0.6     # confidence factor of a hit by the same team as the previous one
WRONG_SIDE_SCALE = 0.5      # confidence factor of a hitter tracked on the wrong half
SERVER_BACK_M = 5.0         # a server tracked in front of this |y| is flagged
SERVER_IDS = PLAYER_IDS


def ball_at(inp, t):
    """Where the ball was at a hit time: a ball-track hit event within 0.3 s, else the track
    position within one sample. Returns ((x, y), source) or (None, None)."""
    e = inp.bt.hit_near(t)
    if e is not None:
        return (e["court"][0], e["court"][1]), "ball_hit"
    pos = inp.bt.position(t)
    return (pos, "ball_track") if pos else (None, None)


def nearest_to_ball(ball, pos):
    """The one player in pos {pid: (x, y, i)} within 2.5 m of the ball and >= 1.5 m nearer than
    every other, or None. Returns (pid, note)."""
    d = sorted((math.hypot(v[0] - ball[0], v[1] - ball[1]), p) for p, v in pos.items())
    if len(d) >= 2 and d[0][0] <= BALL_NEAR_M and d[1][0] - d[0][0] >= BALL_MARGIN_M:
        return d[0][1], f"ball {d[0][0]:.1f} m from {d[0][1]}, {d[1][0]:.1f} m from {d[1][1]}"
    return None, None


def choose_hitters(works, inp, stats):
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
    st = stats.hitters
    tr = inp.tr
    for w in works:
        r = w.out
        lineup = r["teams"]
        team_in = lambda p: lineup_rules.team_in(lineup, p)
        pairs = list(zip(w.shots, w.events, w.hits))
        serve_k = max((k for k, (s, _, _) in enumerate(pairs) if s["type"] == "serve"), default=None)
        astra_team = [team_in(e["player"]) for _, e, _ in pairs]
        for k, (s, e, h) in enumerate(pairs):
            astra_p = e["player"]
            alts = [a for a in (h.get("alternatives") or []) if team_in(a.get("player"))]
            end = inp.ending_for(r["ext"]["astra_id"])
            if k == len(pairs) - 1 and end:
                if end["last_hitter"] and end["last_hitter"] != astra_p and team_in(end["last_hitter"]):
                    alts.append({"player": end["last_hitter"], "confidence": end["confidence"], "chunk": "endings"})
            cands = list(dict.fromkeys([astra_p] + [a["player"] for a in alts]))
            ball, ball_src = ball_at(inp, e["t"])
            team = astra_team[k]
            team_note = None
            cand_teams = {team_in(p) for p in cands}
            if len(cand_teams) > 1:
                st["team_disagreements"] += 1
                pos = {p: v for p in cands if (v := tr.at(p, e["t"]))}
                pick = nearest_to_ball(ball, pos)[0] if ball and len(pos) == len(cands) else None
                if pick:
                    team, team_note = team_in(pick), f"candidates on both teams; ball ({ball_src}) nearest {pick}"
                else:
                    nb = {astra_team[j] for j in (k - 1, k + 1) if 0 <= j < len(pairs)
                          and pairs[j][0]["outcome"] not in ("fault", "let")}
                    ok = [t for t in cand_teams if t not in nb]
                    if len(nb) == 1 and len(ok) == 1:
                        team, team_note = ok[0], "candidates on both teams; alternation with the neighbouring hits"
                if team != astra_team[k]:
                    st["team_changed"] += 1
            mates = lineup.get(team, [])
            pos = {p: v for p in mates if (v := tr.at(p, e["t"]))}
            pick, method, conf, note = None, None, None, None
            if s["type"] == "serve" and len(pos) == 2:
                (pa, va), (pb, vb) = sorted(pos.items(), key=lambda kv: -abs(kv[1][1]))
                if abs(va[1]) - abs(vb[1]) >= SERVE_DEPTH_GAP_M:
                    pick, method, conf = pa, "serve_depth", CONF_SERVE_DEPTH
                    note = f"{pa} at |y|={abs(va[1]):.1f} m, partner at {abs(vb[1]):.1f} m"
            if pick is None and ball and len(pos) == 2:
                pick, note = nearest_to_ball(ball, pos)
                if pick:
                    method, conf = "ball_contact", CONF_BALL_HIT if ball_src == "ball_hit" else CONF_BALL_TRACK
                    note = f"{note} ({ball_src})"
            if pick is None and serve_k is not None and k == serve_k + 1 and len(pos) == 2:
                srv = tr.at(pairs[serve_k][1]["player"], pairs[serve_k][1]["t"])
                if srv and abs(srv[0]) > DIAGONAL_MIN_X_M and all(abs(v[0]) > DIAGONAL_MIN_X_M for v in pos.values()):
                    diag = [p for p, v in pos.items() if (v[0] < 0) != (srv[0] < 0)]
                    if len(diag) == 1:
                        pick, method, conf = diag[0], "return_diagonal", CONF_RETURN_DIAGONAL
                        note = f"receiver diagonal to the server (server x={srv[0]:+.1f} m)"
            if pick is None:
                in_team = [a for a in [{"player": astra_p, "confidence": e["confidence"]}] + alts
                           if team_in(a["player"]) == team]
                if not in_team:     # the team changed and only the other call named someone in it
                    in_team = [{"player": next(p for p in mates), "confidence": ASTRA_TEAM_CHANGED_CONF}]
                best = max(in_team, key=lambda a: (a.get("confidence") or 0, a["player"] == astra_p))
                split = len({a["player"] for a in in_team}) > 1
                pick = best["player"]
                method = "astra" if not split else "astra_higher_confidence"
                conf = r3((best.get("confidence") or 0.5) * (ASTRA_SPLIT_SCALE if split else ASTRA_PLAYER_SCALE))
                note = "Astra's player; only its team is reliable" + (
                    "; the two Astra calls named different players" if split else "")
            st[f"hitter_{method}"] += 1
            if alts:
                st["hits_with_alternatives"] += 1
            if pick != astra_p:
                st[f"hitter_{method}_changed"] += 1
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


def summaries_and_checks(works, inp, stats):
    """The rally summaries (what normalise derives: serve_t, server, serving_team, last_hitter;
    Astra's server when there is no serve shot), then the alternation and side-of-net checks on
    the final hitters (so after choose_hitters)."""
    st = stats.checks
    tr = inp.tr
    for w in works:
        r = w.out
        lineup, sides, flags = r["teams"], r["sides"], r["ext"]["flags"]
        serves = [(s, e) for s, e in zip(w.shots, w.events) if s["type"] == "serve"]
        if serves:
            r["serve_t"], r["server"] = serves[-1][1]["t"], serves[-1][1]["player"]
        else:
            srv = r["ext"]["astra_server"]
            r["server"] = srv if srv in SERVER_IDS else None
        r["serving_team"] = lineup_rules.team_in(lineup, r["server"]) if r["server"] else None
        r["last_hitter"] = w.events[-1]["player"] if w.events else None
        # alternation: consecutive live-ball hits must change team
        live = [(s, e) for s, e in zip(w.shots, w.events) if s["outcome"] not in ("fault", "let")]
        for (s0, e0), (s1, e1) in zip(live, live[1:]):
            if lineup_rules.team_in(lineup, e0["player"]) == lineup_rules.team_in(lineup, e1["player"]):
                flags.append("same_team_consecutive_hits")
                e1["confidence"] = r3((e1["confidence"] or 0.5) * ALTERNATION_SCALE)
                e1["prov"].setdefault("player", {}).update(
                    confidence=e1["confidence"], warning="same team as the previous hit (alternation broken)")
                st["alternation_breaks"] += 1
        # contact position + side-of-net check
        for s, e in zip(w.shots, w.events):
            st["hits"] += 1
            pos = tr.at(e["player"], e["t"])
            if pos is None:
                continue
            x, y, i = pos
            st["hits_with_position"] += 1
            pl = tr.p[e["player"]]
            e["court"] = [round(x, 2), round(y, 2)]
            bx, by, bw, bh = (pl[k][i] for k in ("bx", "by", "bw", "bh"))
            if None not in (bx, by, bw, bh):
                e["px"] = [round(bx + bw / 2, 1), round(by + bh, 1)]
            e["prov"]["court"] = {"source": "cv", "confidence": r3(pl["conf"][i]),
                                  "note": "hitter's feet from the player tracks at the hit time"}
            e["source"] = "fused"
            exp = sides.get(lineup_rules.team_in(lineup, e["player"]))
            wrong = (exp == "near" and y > SIDE_MARGIN) or (exp == "far" and y < -SIDE_MARGIN)
            if wrong:
                st["hitter_wrong_side"] += 1
                flags.append("hitter_on_wrong_side_of_net")
                e["confidence"] = r3((e["confidence"] or 0.5) * WRONG_SIDE_SCALE)
                e["prov"].setdefault("player", {}).update(
                    confidence=e["confidence"],
                    warning=f"tracks put {e['player']} at y={y:.1f} m, but the team is on the {exp} half")
                stats.contradictions.append(
                    f"{r['id']} {s['id']} t={e['t']:.1f}: {e['player']} tracked at y={y:+.1f} m, "
                    f"team on the {exp} half")
            if s["type"] == "serve" and abs(y) < SERVER_BACK_M:
                flags.append("server_not_behind_service_line")
                st["server_not_back"] += 1
