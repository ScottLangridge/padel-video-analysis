#!/usr/bin/env python3
"""Generate a plausible SYNTHETIC match (padel-match/3) so the web app can be built
before real pipeline output exists.

    python3 pipeline/synth.py                       # -> data/synthetic/match.json + tracks.json
    python3 pipeline/synth.py --rallies 60 --seed 7
    python3 pipeline/synth.py --no-stretch          # realistic pacing; the match ends early

What it simulates (deliberately simple and readable, NOT physics):
  * real padel scoring (advantage scoring, sets to 6, simple tie-break), serve rotation,
    deuce/ad serve side, ends switched after odd games
  * first-serve faults (with a fault reason), double faults, service lets inside the point
    (the let serve is replayed with the same attempt number), the pre-serve bounce
  * shot sequences: serve -> return -> rallies of drives/volleys/lobs/overheads,
    team modes ("net" / "back") that flip on lobs
  * endings: winner (sometimes bounce-in then out of the enclosure: still a winner), out_back /
    out_left / out_right (back glass or side mesh hit on the fly), net, error
  * ball arcs (contact -> bounce -> optional wall -> next contact) sampled at 25 Hz,
    projected to image pixels with an approximate homography of the real Court 7 camera
  * player movement at 5 Hz: keyframes at each hit, smooth interpolation + jitter
  * play/dead/changeover/break segments; the first 8 minutes are warmup

The video paths point at the real proxy, so the overlays will NOT match the footage.
That is expected: this data is for building the UI only.
"""

from __future__ import annotations

import argparse
import os
import random
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import model as M  # noqa: E402
from schema import PLAYER_IDS  # noqa: E402

# ---------------------------------------------------------------------------
# Knobs (tweak freely)
# ---------------------------------------------------------------------------

DURATION = 5354.04          # source video length (s)
WARMUP_END = 480.0          # first ~8 minutes are warmup
LAST_END = 5320.0           # stretch the match to end around here
REAL_ID = "court7_2026-12-16"   # where the real proxy will live: work/<id>/proxy/
SOURCE_VIDEO = ("assets/Court7___16-12-2026___20-00-46___21-30-17__000__"
                "2L_1L_192.168.194.7__04a0b816.mp4")

P_TEAM_A_WINS = 0.52
P_FIRST_SERVE_FAULT = 0.22
P_DOUBLE_FAULT = 0.03       # per point
P_LET_SERVE = 0.08          # per point: a service let (net cord, lands in) before a serve
END_REASON_WEIGHTS = {      # how decided points end (double faults handled separately)
    "winner": 34, "net": 24, "out_back": 15, "out_left": 8, "out_right": 8, "error": 11,
}
DEAD_TIME = (14.0, 28.0)    # natural gap between points (s)
CHANGEOVER = (60.0, 95.0)
SET_BREAK = (110.0, 150.0)
PLAYER_HZ = 5
BALL_HZ = 25
TRACK_PAD = 2.0             # seconds of player track before/after each rally

# Approximate calibration of the real camera, eyeballed from a frame
# (1920x1080): service-line ends near/far. The real calibration stage replaces this.
CAL_POINTS_COURT = [[-5, -6.95], [5, -6.95], [5, 6.95], [-5, 6.95]]
CAL_POINTS_PX = [[300, 738], [1582, 760], [1148, 292], [750, 285]]

LANE = {"P1": "right", "P2": "left", "P3": "right", "P4": "left"}   # own-perspective lane


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

class Cam:
    def __init__(self):
        self.H_c2p = M.homography_from_points(CAL_POINTS_COURT, CAL_POINTS_PX)
        self.H_p2c = M.mat3_inv(self.H_c2p)

    def ground_px(self, x, y):
        return M.apply_h(self.H_c2p, x, y)

    def px(self, x, y, z=0.0):
        """Approximate image position of a 3D point: ground point lifted by z.

        Vertical pixels per metre are taken as the local horizontal scale, which
        is a fair approximation for a high, steep camera.
        """
        u, v = self.ground_px(x, y)
        if z:
            u1, _ = self.ground_px(x + 0.5, y)
            u0, _ = self.ground_px(x - 0.5, y)
            v -= z * abs(u1 - u0) * 0.95
        return (u, v)


def sgn(side):            # y sign of a team's half
    return -1.0 if side == "near" else 1.0


def lane_x(lane, side, mag=2.5):
    """x of a lane ('right'/'left' from the player's own view) on a given end."""
    right_is_pos = side == "near"
    return mag if (lane == "right") == right_is_pos else -mag


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

PT = ["0", "15", "30", "40"]


class Score:
    """Padel scoring with advantage, sets to 6 (tie-break at 6-6)."""

    def __init__(self):
        self.sets = []              # completed sets [[a, b], ...]
        self.games = [0, 0]
        self.points = [0, 0]
        self.serving_team = "A"
        self.server_idx = {"A": 0, "B": 0}   # which team member serves next
        self.sides = {"A": "near", "B": "far"}
        self.games_in_match = 0

    @property
    def tiebreak(self):
        return self.games == [6, 6]

    def server(self):
        members = {"A": ["P1", "P2"], "B": ["P3", "P4"]}[self.serving_team]
        return members[self.server_idx[self.serving_team]]

    def points_label(self):
        a, b = self.points
        if self.tiebreak:
            return [str(a), str(b)]
        if a >= 3 and b >= 3:
            if a == b:
                return ["40", "40"]
            return ["AD", "40"] if a > b else ["40", "AD"]
        return [PT[min(a, 3)], PT[min(b, 3)]]

    def serve_side(self):
        """'right' (deuce) on even point count, 'left' (ad) on odd."""
        return "right" if sum(self.points) % 2 == 0 else "left"

    def snapshot(self):
        return {"sets": [list(s) for s in self.sets], "games": list(self.games),
                "points": self.points_label(), "serving_team": self.serving_team}

    def award(self, team):
        """Award a point. Returns 'game', 'set' or None (what just ended)."""
        i = 0 if team == "A" else 1
        self.points[i] += 1
        a, b = self.points
        target = 7 if self.tiebreak else 4
        if self.tiebreak and sum(self.points) % 2 == 1:
            self._next_server()      # tie-break: serve changes after 1st point, then every 2
        if max(a, b) >= target and abs(a - b) >= 2:
            return self._game_won(i)
        return None

    def _next_server(self):
        """Serve passes to the other team; the outgoing team alternates its member."""
        self.server_idx[self.serving_team] ^= 1
        self.serving_team = "B" if self.serving_team == "A" else "A"

    def _game_won(self, i):
        was_tb = self.tiebreak
        self.games[i] += 1
        self.points = [0, 0]
        self.games_in_match += 1
        if not was_tb:
            self._next_server()
        ended = "game"
        g = self.games
        if (max(g) >= 6 and abs(g[0] - g[1]) >= 2) or max(g) == 7:
            self.sets.append(list(g))
            self.games = [0, 0]
            ended = "set"
        # switch ends after odd total games in the set (set end: odd games in finished set)
        total = sum(self.sets[-1]) if ended == "set" else sum(g)
        if total % 2 == 1:
            self.sides = {"A": self.sides["B"], "B": self.sides["A"]}
            return ended + "+switch"
        return ended


# ---------------------------------------------------------------------------
# Rally simulation (times relative to rally start; shifted later)
# ---------------------------------------------------------------------------

class RallyBuilder:
    """Builds one rally: events, shots, ball keyframes and player keyframes."""

    def __init__(self, rng, cam, rid, sides, server, serve_side):
        self.rng, self.cam, self.rid = rng, cam, rid
        self.sides = sides                   # {"A": "near", ...}
        self.server = server
        self.serve_side = serve_side
        self.events, self.shots = [], []
        self.ball = []                       # legs: (t0, p0(x,y,z), t1, p1, apex)
        self.keys = {p: [] for p in PLAYER_IDS}   # (t, x, y)
        self.mode = {"A": "back", "B": "back"}
        self.ecount = 0
        self.serve_t = None

    # -- small utils --
    def team(self, p):
        return "A" if p in ("P1", "P2") else "B"

    def other(self, team):
        return "B" if team == "A" else "A"

    def members(self, team):
        return ["P1", "P2"] if team == "A" else ["P3", "P4"]

    def partner(self, p):
        return {"P1": "P2", "P2": "P1", "P3": "P4", "P4": "P3"}[p]

    def side_of(self, p):
        return self.sides[self.team(p)]

    def add_event(self, typ, t, pos, shot_id, **kw):
        self.ecount += 1
        x, y, z = pos
        u, v = self.cam.px(x, y, z)
        ev = {"id": f"{self.rid}-E{self.ecount:03d}", "type": typ, "t": t,
              "px": [round(u), round(v)], "court": [round(x, 2), round(y, 2)],
              "z": round(z, 2) if typ in ("hit", "wall", "net", "out") else 0.0,
              "rally_id": self.rid, "shot_id": shot_id, "player": None, "in": None,
              "wall": None, "confidence": round(self.rng.uniform(0.6, 0.97), 2),
              "source": "synthetic", "prov": {}, "ext": {}}
        ev.update(kw)
        self.events.append(ev)
        return ev

    def add_shot(self, typ, outcome="in"):
        sid = f"{self.rid}-S{len(self.shots) + 1:02d}"
        self.shots.append({"id": sid, "rally_id": self.rid, "index": len(self.shots) + 1,
                           "type": typ, "outcome": outcome,
                           "confidence": round(self.rng.uniform(0.55, 0.95), 2),
                           "source": "synthetic", "prov": {}, "ext": {}})
        return self.shots[-1]

    def leg(self, t0, p0, t1, p1, apex):
        self.ball.append((t0, p0, t1, p1, apex))

    def formation(self, p, ball_x=0.0):
        side, team = self.side_of(p), self.team(p)
        x = lane_x(LANE[p], side) * 0.85 + 0.25 * ball_x
        y = sgn(side) * (3.6 if self.mode[team] == "net" else 8.6)
        return (clamp(x, -4.6, 4.6), y)

    def key_all(self, t, hitter=None, hit_pos=None, ball_x=0.0):
        for p in self.keys:
            if p == hitter:
                self.keys[p].append((t, hit_pos[0], hit_pos[1]))
            else:
                x, y = self.formation(p, ball_x)
                self.keys[p].append((t, x + self.rng.gauss(0, 0.25), y + self.rng.gauss(0, 0.25)))

    # -- the rally --
    def build(self, ending, first_fault, last_team, let_serve=False):
        """ending: end_reason; last_team: team of the last hitter (None for a double fault)."""
        rng = self.rng
        srv, steam = self.server, self.team(self.server)
        rteam = self.other(steam)
        sside = self.side_of(srv)
        # receiver: opponent in the diagonal box, i.e. the same lane label as the serve side
        receiver = next(p for p in self.members(rteam) if LANE[p] == self.serve_side)
        sx = lane_x(self.serve_side, sside, 1.6)
        serve_pos = (sx + rng.uniform(-0.4, 0.4), sgn(sside) * 9.4)

        # serve formation keyframes at t=0
        self.mode = {steam: "back", rteam: "back"}
        for p in self.keys:
            if p == srv:
                pos = serve_pos
            elif p == self.partner(srv):
                pos = (lane_x(LANE[p], sside) * 0.9, sgn(sside) * 3.4)
            elif p == receiver:
                pos = (lane_x(LANE[p], self.sides[rteam], 2.6), sgn(self.sides[rteam]) * 9.0)
            else:
                pos = (lane_x(LANE[p], self.sides[rteam], 2.4), sgn(self.sides[rteam]) * 6.6)
            self.keys[p].append((0.0, pos[0], pos[1]))

        t = 1.2   # serve contact after a short preparation (the server bounces the ball first)
        if ending == "double_fault":
            schedule = ["fault", "fault"]
        else:
            schedule = ["fault", "good"] if first_fault else ["good"]
        if let_serve:   # a service let replays that serve only, with the same attempt number
            schedule.insert(rng.randrange(len(schedule)), "let")
        box_x = -lane_x(self.serve_side, sside, 2.5)   # diagonal box centre x
        box_sign = sgn(self.sides[rteam])

        # --- serves ---
        attempt = 1
        for kind in schedule:
            contact = (serve_pos[0], serve_pos[1], 0.9)
            # pre-serve bounce: belongs to the rally, not to the serve shot
            pre = (serve_pos[0] + 0.25, serve_pos[1] - sgn(sside) * 0.3, 0.0)
            self.leg(t - 0.9, (pre[0], pre[1], 1.0), t - 0.55, pre, 0.0)
            self.leg(t - 0.55, pre, t, contact, 0.15)
            self.add_event("bounce", t - 0.55, pre, None, pre_serve=True)
            shot = self.add_shot("serve")
            shot["attempt"] = attempt
            self.add_event("hit", t, contact, shot["id"], player=srv)
            self.keys[srv].append((t, serve_pos[0], serve_pos[1]))
            if kind == "fault":
                reason = rng.choice(["long", "net", "long", "wrong_box"])
                shot["outcome"], shot["fault_reason"] = "fault", reason
                if reason == "net":
                    tn = t + 0.45
                    pn = (contact[0] * 0.5 + box_x * 0.3, 0.0, 0.7)
                    self.leg(t, contact, tn, pn, 0.3)
                    self.add_event("net", tn, pn, shot["id"])
                    pb = (pn[0], -box_sign * 0.8, 0.0)
                    self.leg(tn, pn, tn + 0.3, pb, 0.1)
                    self.add_event("bounce", tn + 0.3, pb, shot["id"], **{"in": False})
                    t = tn + 0.3
                else:
                    if reason == "long":
                        pb = (box_x + rng.uniform(-1.5, 1.5), box_sign * rng.uniform(7.1, 8.5), 0.0)
                    else:   # wrong box: across the centre service line
                        pb = (-box_x * rng.uniform(0.3, 1.0), box_sign * rng.uniform(3, 6.5), 0.0)
                    tb = t + 0.75
                    self.leg(t, contact, tb, pb, 1.2)
                    self.add_event("bounce", tb, pb, shot["id"], **{"in": False})
                    t = tb
                attempt = 2
                t += rng.uniform(2.5, 4.0)
                continue
            # good serve (or let): bounce in the diagonal box
            pb = (box_x + rng.uniform(-1.8, 1.8), box_sign * rng.uniform(4.0, 6.7), 0.0)
            tb = t + rng.uniform(0.65, 0.85)
            if kind == "let":
                pn = ((contact[0] + pb[0]) / 2, 0.0, 0.85)
                tn = t + 0.4
                self.leg(t, contact, tn, pn, 0.4)
                self.add_event("net", tn, pn, shot["id"])
                self.leg(tn, pn, tb, pb, 0.3)
                self.add_event("bounce", tb, pb, shot["id"], **{"in": True})
                shot["outcome"] = "let"
                t = tb + rng.uniform(4.0, 6.0)
                continue
            self.leg(t, contact, tb, pb, 1.0)
            self.add_event("bounce", tb, pb, shot["id"], **{"in": True})
            self.serve_t = t
            last_pos = pb
            # the serving team moves up after the serve
            self.mode[steam] = "net"
            prev_type, hitter_team, t = "serve", rteam, tb
            # receiver contacts after the bounce (maybe off the back glass)
            break
        else:
            # double fault: nothing more
            self.key_all(t + 1.0)
            return t + 1.5

        # --- rally shots ---
        # Number of further shots: geometric, parity fixed so the last hitter is last_team.
        n = 1 + int(rng.expovariate(1 / 5.0))
        n = min(n, 24)
        # shot j (1-based) after the serve is hit by rteam if j odd
        want_odd = last_team == rteam
        if (n % 2 == 1) != want_odd:
            n += 1
        bounce_before = True     # did the incoming ball bounce?
        for j in range(1, n + 1):
            team = rteam if j % 2 == 1 else steam
            side = self.sides[team]
            is_last = j == n
            # choose hitter: receiver for the return, otherwise the player whose lane covers the ball
            if j == 1:
                hitter = receiver
            else:
                cand = self.members(team)
                lane_pos = {p: lane_x(LANE[p], side) for p in cand}
                hitter = min(cand, key=lambda p: abs(lane_pos[p] - last_pos[0]) + rng.uniform(0, 1.5))
            # contact point
            if bounce_before:
                cy = clamp(last_pos[1] + sgn(side) * rng.uniform(0.8, 2.5), -9.7, 9.7)
                if abs(last_pos[1]) > 7.2 and rng.random() < 0.55:
                    # off the back glass first
                    tw = t + rng.uniform(0.35, 0.6)
                    pw = (clamp(last_pos[0] + rng.uniform(-1, 1), -4.8, 4.8), sgn(side) * 10.0,
                          rng.uniform(0.8, 1.8))
                    self.leg(t, last_pos, tw, pw, 0.6)
                    self.add_event("wall", tw, pw, self.shots[-1]["id"], wall="back_glass")
                    last_pos, t = pw, tw
                    cy = sgn(side) * rng.uniform(7.0, 8.5)
                cx = clamp(last_pos[0] + rng.uniform(-0.8, 0.8), -4.7, 4.7)
                cz = rng.uniform(0.6, 1.2)
            else:
                cx = clamp(last_pos[0], -4.7, 4.7)
                cy = last_pos[1]
                cz = last_pos[2]
            tc = t + rng.uniform(0.3, 0.6) if bounce_before else t
            contact = (cx, cy, cz)

            # shot type from position/situation
            d = abs(cy)
            if prev_type == "lob" and not bounce_before:
                typ = rng.choice(["bandeja", "bandeja", "vibora", "smash"])
            elif not bounce_before:
                typ = "volley"
            elif prev_type == "lob" and rng.random() < 0.25:
                typ = "smash" if d < 7 else "lob"
            else:
                r = rng.random()
                typ = "lob" if r < 0.2 else ("forehand" if (cx * (1 if side == "near" else -1)) > -0.3 else "backhand")
            shot = self.add_shot(typ)
            self.add_event("hit", tc, contact, shot["id"], player=hitter)
            self.key_all(tc, hitter, (cx + rng.uniform(-0.4, 0.4), cy - sgn(side) * 0.3), cx)
            if t != tc:
                self.leg(t, last_pos, tc, contact, 0.5 if bounce_before else 0.0)
            t = tc
            opp = self.other(team)
            oside = self.sides[opp]
            os_ = sgn(oside)

            if is_last:
                self._finish(shot, contact, t, ending, side, oside)
                return self._end_t
            # rally continues: what does the opponent do with this ball?
            if typ == "lob":
                self.mode[team], self.mode[opp] = "net", "back"
                if rng.random() < 0.4:
                    # opponent takes it in the air (overhead) around the service line
                    nxt = (clamp(cx + rng.uniform(-2.5, 2.5), -4.5, 4.5), os_ * rng.uniform(5.5, 7.0), 2.4)
                    tn = t + rng.uniform(1.3, 1.7)
                    self.leg(t, contact, tn, nxt, 4.5)
                    last_pos, t, bounce_before = nxt, tn, False
                else:
                    pb = (clamp(cx + rng.uniform(-3, 3), -4.6, 4.6), os_ * rng.uniform(7.6, 9.4), 0.0)
                    tb = t + rng.uniform(1.5, 2.0)
                    self.leg(t, contact, tb, pb, 5.0)
                    self.add_event("bounce", tb, pb, shot["id"], **{"in": True})
                    last_pos, t, bounce_before = pb, tb, True
            elif self.mode[opp] == "net" and rng.random() < 0.7:
                # volleyed at the net, no bounce
                nxt = (clamp(cx + rng.uniform(-3, 3), -4.5, 4.5), os_ * rng.uniform(2.5, 4.5), rng.uniform(0.7, 1.4))
                tn = t + rng.uniform(0.5, 0.9)
                self.leg(t, contact, tn, nxt, 0.6)
                last_pos, t, bounce_before = nxt, tn, False
            else:
                depth = rng.uniform(4.5, 9.5) if typ not in ("volley", "bandeja", "vibora") else rng.uniform(5.5, 9.6)
                pb = (clamp(cx + rng.uniform(-4, 4), -4.7, 4.7), os_ * depth, 0.0)
                tb = t + rng.uniform(0.6, 1.0)
                self.leg(t, contact, tb, pb, 1.2)
                self.add_event("bounce", tb, pb, shot["id"], **{"in": True})
                if rng.random() < 0.15:
                    # bounce, then side glass, then the opponent plays it
                    pw = (4.95 if pb[0] > 0 else -4.95, os_ * rng.uniform(7, 9.5), 1.0)
                    tw = tb + 0.35
                    self.leg(tb, pb, tw, pw, 0.5)
                    self.add_event("wall", tw, pw, shot["id"], wall="side_glass")
                    pb, tb = (pw[0] * 0.8, pw[1], 0.0), tw
                last_pos, t, bounce_before = pb, tb, True
                if self.mode[team] == "back" and rng.random() < 0.15:
                    self.mode[team] = "net"     # a good drive lets the team go forward
            prev_type = typ
        return t + 1.0

    def _finish(self, shot, contact, t, ending, side, oside):
        """Last shot of the rally: produce the ending events."""
        rng = self.rng
        cx = contact[0]
        os_ = sgn(oside)
        if ending == "winner":
            shot["outcome"] = "winner"
            pb = (clamp(cx + rng.uniform(-4, 4), -4.6, 4.6), os_ * rng.uniform(3, 9), 0.0)
            tb = t + rng.uniform(0.5, 0.9)
            self.leg(t, contact, tb, pb, 1.0)
            self.add_event("bounce", tb, pb, shot["id"], **{"in": True})
            if rng.random() < 0.2:
                # bounces in, then leaves the enclosure over the side wall: still the hitter's winner
                po = (5.0 if pb[0] >= 0 else -5.0, clamp(pb[1] + os_ * 1.5, -9.5, 9.5), 3.6)
                self.leg(tb, pb, tb + 0.6, po, 2.0)
                self.add_event("out", tb + 0.6, po, shot["id"])
                end = tb + 0.6
            else:
                p2 = (clamp(pb[0] + rng.uniform(-1.5, 1.5), -4.9, 4.9), clamp(pb[1] + os_ * 2.5, -9.9, 9.9), 0.0)
                self.leg(tb, pb, tb + 0.45, p2, 0.7)
                self.add_event("bounce", tb + 0.45, p2, shot["id"], **{"in": True})
                end = tb + 0.45
        elif ending == "out_back":
            shot["outcome"] = "out_back"
            pw = (clamp(cx + rng.uniform(-3, 3), -4.8, 4.8), os_ * 10.0, rng.uniform(2.0, 3.6))
            tw = t + rng.uniform(0.8, 1.2)
            self.leg(t, contact, tw, pw, 1.5)
            self.add_event("wall", tw, pw, shot["id"], wall="back_glass" if pw[2] < 3 else "side_mesh")
            end = tw
        elif ending in ("out_left", "out_right"):
            # choose the camera-x side that matches the hitter-perspective direction
            left_neg = side == "near"
            xs = -5.0 if (ending == "out_left") == left_neg else 5.0
            shot["outcome"] = ending
            pw = (xs, os_ * rng.uniform(0.5, 5.5), rng.uniform(1.0, 2.5))
            tw = t + rng.uniform(0.5, 0.8)
            self.leg(t, contact, tw, pw, 1.0)
            self.add_event("wall", tw, pw, shot["id"], wall="side_mesh")
            end = tw
        elif ending == "net":
            shot["outcome"] = "net"
            pn = (clamp(cx * 0.6, -4.5, 4.5), 0.0, rng.uniform(0.4, 0.85))
            tn = t + abs(contact[1]) / rng.uniform(14, 22)
            self.leg(t, contact, tn, pn, 0.5)
            self.add_event("net", tn, pn, shot["id"])
            pb = (pn[0], -os_ * rng.uniform(0.5, 1.5), 0.0)
            self.leg(tn, pn, tn + 0.3, pb, 0.1)
            self.add_event("bounce", tn + 0.3, pb, shot["id"], **{"in": False})
            end = tn + 0.3
        else:  # error: ball leaves the enclosure over the far mesh
            shot["outcome"] = "unknown"
            po = (clamp(cx + rng.uniform(-3, 3), -4.8, 4.8), os_ * 10.0, 4.2)
            to = t + rng.uniform(1.0, 1.4)
            self.leg(t, contact, to, po, 3.0)
            self.add_event("out", to, po, shot["id"])
            end = to
        self.key_all(end + 0.8)
        self._end_t = end + 1.2


# ---------------------------------------------------------------------------
# Sampling tracks
# ---------------------------------------------------------------------------

def sample_ball(legs, t):
    for (t0, p0, t1, p1, apex) in legs:
        if t0 <= t <= t1 and t1 > t0:
            s = (t - t0) / (t1 - t0)
            x = p0[0] + (p1[0] - p0[0]) * s
            y = p0[1] + (p1[1] - p0[1]) * s
            z = p0[2] + (p1[2] - p0[2]) * s + apex * 4 * s * (1 - s)
            return (x, y, max(0.0, z))
    return None


def interp_keys(keys, t):
    """Smoothstep interpolation between (t, x, y) keyframes."""
    if t <= keys[0][0]:
        return keys[0][1:]
    for (ta, xa, ya), (tb, xb, yb) in zip(keys, keys[1:]):
        if ta <= t <= tb:
            s = 0 if tb == ta else (t - ta) / (tb - ta)
            s = s * s * (3 - 2 * s)
            return (xa + (xb - xa) * s, ya + (yb - ya) * s)
    return keys[-1][1:]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def generate(n_rallies=40, seed=42, stretch=True):
    rng = random.Random(seed)
    cam = Cam()
    score = Score()

    # 1) simulate rallies in relative time
    sims = []
    for i in range(1, n_rallies + 1):
        rid = f"R{i:03d}"
        r = rng.random()
        if r < P_DOUBLE_FAULT:
            ending = "double_fault"
        else:
            ending = rng.choices(list(END_REASON_WEIGHTS), weights=list(END_REASON_WEIGHTS.values()))[0]
        server = score.server()
        steam = score.serving_team
        if ending == "double_fault":
            winner = "B" if steam == "A" else "A"
        else:
            winner = "A" if rng.random() < P_TEAM_A_WINS else "B"
        loser = None if winner is None else ("B" if winner == "A" else "A")
        last_team = winner if ending == "winner" else loser
        sides = dict(score.sides)
        rb = RallyBuilder(rng, cam, rid, sides, server, score.serve_side())
        first_fault = ending != "double_fault" and rng.random() < P_FIRST_SERVE_FAULT
        length = rb.build(ending, first_fault, last_team, let_serve=rng.random() < P_LET_SERVE)
        hits = [e for e in rb.events if e["type"] == "hit"]
        rally = {
            "id": rid, "index": i, "start_t": 0.0, "end_t": length,
            # deciding serve: the last serve (the good one, or the 2nd fault of a double fault)
            "serve_t": rb.serve_t if rb.serve_t is not None else hits[-1]["t"],
            "server": server, "serving_team": steam, "sides": sides,
            "winner_team": winner, "end_reason": ending,
            "last_hitter": hits[-1]["player"] if hits else None,
            "score_before": score.snapshot(),
            "confidence": round(rng.uniform(0.6, 0.95), 2), "source": "synthetic",
            "prov": {}, "ext": {},
        }
        ended = score.award(winner) if winner else None
        if ended and "set" in ended:
            gap = rng.uniform(*SET_BREAK); kind = "break"
        elif ended and "switch" in ended:
            gap = rng.uniform(*CHANGEOVER); kind = "changeover"
        else:
            gap = rng.uniform(*DEAD_TIME); kind = "dead"
        sims.append((rally, rb, gap, kind))

    # 2) lay out on the video timeline
    play_total = sum(r["end_t"] for r, *_ in sims)
    gap_total = sum(g for _, _, g, _ in sims[:-1])
    first_start = WARMUP_END + rng.uniform(5, 20)
    factor = 1.0
    if stretch and gap_total > 0:
        factor = max(1.0, (LAST_END - first_start - play_total) / gap_total)

    rallies, shots, events, segments = [], [], [], [{"t0": 0.0, "t1": WARMUP_END, "kind": "warmup"}]
    pl_group = M.make_track_group(PLAYER_HZ, {
        "x": {"unit": "m", "scale": 0.01}, "y": {"unit": "m", "scale": 0.01},
        "bx": {"unit": "px", "scale": 1}, "by": {"unit": "px", "scale": 1},
        "bw": {"unit": "px", "scale": 1}, "bh": {"unit": "px", "scale": 1},
        "conf": {"unit": "", "scale": 0.01}}, source="synthetic")
    ball_group = M.make_track_group(BALL_HZ, {
        "u": {"unit": "px", "scale": 1}, "v": {"unit": "px", "scale": 1},
        "x": {"unit": "m", "scale": 0.01}, "y": {"unit": "m", "scale": 0.01},
        "z": {"unit": "m", "scale": 0.01}, "conf": {"unit": "", "scale": 0.01}}, source="synthetic")

    t_cursor = first_start
    if first_start > WARMUP_END:
        segments.append({"t0": WARMUP_END, "t1": round(first_start, 3), "kind": "dead"})
    prev_span_end = -1e9
    for idx, (rally, rb, gap, kind) in enumerate(sims):
        off = round(t_cursor, 3)
        sh = lambda v: round(v + off, 3)
        rally["start_t"], rally["end_t"] = off, sh(rally["end_t"])
        rally["serve_t"] = sh(rally["serve_t"])
        rallies.append(rally)
        shots.extend(rb.shots)
        for e in rb.events:
            e["t"] = sh(e["t"])
            events.append(e)
        segments.append({"t0": rally["start_t"], "t1": rally["end_t"], "kind": "play", "rally_id": rally["id"]})

        # player track span (padded, never overlapping the previous span)
        t0 = max(rally["start_t"] - TRACK_PAD, prev_span_end)
        t1 = rally["end_t"] + TRACK_PAD
        n = int((t1 - t0) * PLAYER_HZ)
        data = {}
        for p, keys in rb.keys.items():
            keys = sorted(keys)
            cols = {c: [] for c in ("x", "y", "bx", "by", "bw", "bh", "conf")}
            for i in range(n):
                tt = t0 + i / PLAYER_HZ - off
                x, y = interp_keys(keys, tt)
                x += rng.gauss(0, 0.05); y += rng.gauss(0, 0.05)
                miss = rng.random() < 0.02
                u, v = cam.ground_px(x, y)
                _, vh = cam.px(x, y, 1.8)
                hpx = v - vh
                wpx = hpx * 0.42
                vals = {"x": x, "y": y, "bx": u - wpx / 2, "by": v - hpx, "bw": wpx, "bh": hpx,
                        "conf": rng.uniform(0.5, 0.95)}
                for c in cols:
                    cols[c].append(None if miss else vals[c])
            data[p] = cols
        M.add_track_span(pl_group, t0, data)
        prev_span_end = t0 + n / PLAYER_HZ

        # ball span: from first leg to last leg
        if rb.ball:
            b0 = min(l[0] for l in rb.ball) - 0.4
            b1 = max(l[2] for l in rb.ball) + 0.2
            nb = int((b1 - b0) * BALL_HZ)
            cols = {c: [] for c in ("u", "v", "x", "y", "z", "conf")}
            for i in range(nb):
                tt = b0 + i / BALL_HZ
                p = sample_ball(rb.ball, tt)
                if p is None and tt < rb.ball[0][0]:
                    p = rb.ball[0][1]       # ball in the server's hand before the serve
                if p is None or rng.random() < 0.08:   # detector misses
                    for c in cols:
                        cols[c].append(None)
                    continue
                u, v = cam.px(*p)
                for c, val in zip(cols, (u, v, p[0], p[1], p[2], rng.uniform(0.4, 0.95))):
                    cols[c].append(val)
            M.add_track_span(ball_group, b0 + off, {"ball": cols})

        # gap after the rally
        t_cursor = rally["end_t"]
        if idx < len(sims) - 1:
            g = gap * factor
            segments.append({"t0": rally["end_t"], "t1": round(t_cursor + g, 3), "kind": kind})
            t_cursor += g
    segments.append({"t0": round(t_cursor, 3), "t1": DURATION, "kind": "dead"})
    events.sort(key=lambda e: e["t"])

    players = [p.to_dict() for p in M.default_players()]
    looks = ["white t-shirt, grey shorts, cap", "black t-shirt, black shorts",
             "red t-shirt, dark shorts", "navy t-shirt, black shorts"]
    for p, look in zip(players, looks):
        p["appearance"] = look

    cal = {
        "image_size": [1920, 1080], "H_px_to_court": cam.H_p2c, "H_court_to_px": cam.H_c2p,
        "keypoints": [{"name": n, "px": px, "court": c} for n, px, c in zip(
            ["near_service_line_left", "near_service_line_right",
             "far_service_line_right", "far_service_line_left"], CAL_POINTS_PX, CAL_POINTS_COURT)],
        "reprojection_error_px": None, "distortion": None,
        "source": "synthetic", "confidence": 0.3,
    }
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    match = {
        "schema": M.SCHEMA, "id": "synthetic",
        "title": "SYNTHETIC match (UI development data)",
        "recorded_at": "2026-12-16T20:00:46", "recorded_end": "2026-12-16T21:30:17",
        "video": {
            "source": {"path": SOURCE_VIDEO, "width": 1920, "height": 1080, "fps": 50, "duration": DURATION},
            "proxy": {"path": f"work/{REAL_ID}/proxy/match_720p25.mp4", "width": 1280, "height": 720, "fps": 25},
            "warmup_end": WARMUP_END,
        },
        "calibration": cal,
        "teams": {"A": {"name": "Team A"}, "B": {"name": "Team B"}},
        "players": players, "rallies": rallies, "shots": shots, "events": events,
        "segments": segments,
        "tracks": {"players": pl_group, "ball": ball_group},
        "sidecars": {"tracks": "tracks.json"},
        "provenance": {
            "pipeline_version": "0.1.0", "generated_at": now,
            "stages": [{"name": "synth", "version": "1", "ran_at": now,
                        "params": {"rallies": n_rallies, "seed": seed, "stretch": stretch},
                        "produced": ["*"], "notes": "synthetic data; does not match the video"}],
        },
        "ext": {"synthetic": True},
    }
    return match


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rallies", type=int, default=40)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--no-stretch", action="store_true", help="keep natural gaps (match ends early)")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                  "..", "data", "synthetic", "match.json"))
    a = ap.parse_args()
    match = generate(a.rallies, a.seed, not a.no_stretch)
    issues = M.validate(match)
    for lv, msg in issues:
        print(f"{lv.upper():8} {msg}", file=sys.stderr)
    out = os.path.normpath(a.out)
    M.save_match(match, out, tracks_sidecar=True, indent=None)
    sizes = {f: os.path.getsize(os.path.join(os.path.dirname(out), f))
             for f in ("match.json", "tracks.json")}
    print(f"wrote {out}: {len(match['rallies'])} rallies, {len(match['shots'])} shots, "
          f"{len(match['events'])} events; sizes {sizes}")
    return 1 if any(lv == "error" for lv, _ in issues) else 0


if __name__ == "__main__":
    sys.exit(main())
