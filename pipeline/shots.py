#!/usr/bin/env python3
"""Shot-type classifier from the ball and player tracks (stage `shots`, docs/PIPELINE.md).

Reads work/<m>/ball.json (fitted flights, docs/BALL.md), work/<m>/players.json (5 Hz boxes and
court positions, docs/PLAYERS.md) and data/<m>/calibration.json; writes work/<m>/shots.json: one
record per ball flight (= one Astra hit) with its features, a type and a confidence. fuse.py takes
the type from here where the confidence is high enough, else Astra's.

  .venv/bin/python pipeline/shots.py [run]  [--match M]   features + types -> work/<m>/shots.json
  .venv/bin/python pipeline/shots.py eval   [--match M]   accuracy vs data/<m>/labels/shot_types.json
  .venv/bin/python pipeline/shots.py sheet  --ids r031.4,r031.5 [--match M]
                                          frame strips around contact for labelling (work/<m>/shots_check/)

Rules, in order (thresholds in CFG; confidence = the deciding feature margins through logistics):
  serve     Astra's serve (structural: first hit of a point, Astra is reliable on it)
  smash     contact >= overhead height, no bounce before, outgoing fast and downward
  bandeja   contact >= overhead height otherwise (vibora lumped in: the side-spin is not observable)
  lob       outgoing apex high, the ball rising off the racket, contact below overhead
  volley    no floor bounce before the contact (incoming flight), contact below overhead
  forehand / backhand   the rest (ball bounced first): the side of the body the ball is on at
            contact, oriented by the hitter's facing (towards the net) and handedness
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C  # noqa: E402
import model  # noqa: E402
from ball_flight import Chain  # noqa: E402

ROOT = C.ROOT
SCHEMA = "padel-shots/1"

# Thresholds (metres, m/s, seconds). Every decision is a sum of log-odds terms, each a feature's
# margin over its threshold divided by its scale ("soft" width; margin 0 -> 0.5, one scale -> 0.73,
# two -> 0.88). Tuned by hand on court7 against data/<m>/labels/shot_types.json (docs/PIPELINE.md).
CFG = {
    "join_tol_s": 0.06,          # the previous flight must end this close to the hit to be its incoming ball
    "player_tol_s": 0.4,         # player sample used for the hitter must be this close in time
    "min_quality": 0.3,          # flights below this quality give no type (unknown)
    # overhead (smash / bandeja) vs the rest
    "overhead_z": 1.7, "overhead_soft": 0.2,       # contact height (m) of an overhead stroke
    "gap_unreliable_m": 1.5,     # incoming and outgoing paths further apart than this at the hit: halve the height evidence
    "bounced_overhead_lo": -0.5,
    "overhead_prior_lo": -1.5,   # without a usable flight (pose only): overheads are a minority # a ball that bounced first is rarely taken overhead
    "smash_sig_speed": 18.0, "smash_sig_vz": 0.0,  # outgoing >= 18 m/s and not rising: only an overhead does that
    "smash_sig_lo": 3.0,
    # smash vs bandeja (vibora lumped with bandeja: its side-spin is not observable here)
    "smash_speed": 17.0, "smash_speed_soft": 2.5,  # outgoing speed (m/s) of a smash
    "smash_vz": 1.0, "smash_vz_soft": 1.5,         # outgoing vertical speed (m/s): a smash goes down
    # lob: high apex or steeply rising off the racket
    "lob_apex": 4.4, "lob_apex_soft": 0.4,
    "lob_vz": 8.8, "lob_vz_soft": 0.6,
    # groundstroke (ball bounced first) vs volley
    "bounce_lo": 2.0,            # log-odds of the incoming flight's bounce reading (floor contact on the hitter's half)
    "bounce_lo_unknown": 1.0,    # ... when the incoming flight does not join this hit (the reading is the outgoing early bounce or nothing)
    "volley_depth": 5.0, "volley_depth_soft": 0.7, # hitter's distance from the net (m): volleys near it, groundstrokes behind
    "depth_lo_max": 4.0,
    "return_lo": 4.0,            # the hit after a serve is a return: the serve bounced first
    # forehand vs backhand: ball at contact to the hitter's right (+) or left, facing the net
    "side_bias_m": 0.1,          # forehands are more common: the boundary sits this far on the backhand side
    "side_soft": 0.2,
    "side_min_n": 12,            # groundstrokes needed to infer a player's handedness
    "lefty_share": 0.38,         # a player with fewer forehand-side contacts than this is left-handed
    # pose of the hitter (yolo11n-pose on the source frames, cache from `shots.py pose`), when available
    "pose_min_box_h": 150,       # px: pose features only for hitters at least this tall in the image (the near half)
    "pose_up": 0.9, "pose_up_soft": 0.15, "pose_up_lo_max": 3.0,  # a wrist above the head (torso lengths above the shoulders) = overhead
    "pose_lat_soft": 0.4, "pose_lat_lo_max": 2.5,  # the extended wrist on the right of the shoulders = forehand
    "ball_side_lo_max": 3.0,
    "accept_conf": 0.3,          # fuse uses this classifier's type at/above this confidence, else Astra's
                                 # (on the labels, 0.3 and 0.0 give the same fused accuracy and 0.6 is worse: the
                                 # less sure calls still beat Astra's. Non-hits are not detected: confidence is
                                 # about the type of a real hit, see the "unclear" labels in eval)
}
OVERHEAD = ("smash", "bandeja")


def sig(x):
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, x))))


def clip(x, m):
    return max(-m, min(m, x))


def r(x, n=3):
    return None if x is None else round(float(x), n)


# ============================================================================ inputs
class Players:
    def __init__(self, doc):
        self.rate, self.t0, self.n = doc["rate_hz"], doc.get("t0", 0.0), doc["n"]
        self.p = doc["players"]

    def at(self, pid, t, tol):
        """Linearly interpolated {x, y, bx, by, bw, bh} of player pid at t, or None. Box values are
        None when players.json has no boxes."""
        pl = self.p.get(pid)
        if pl is None:
            return None
        keys = [kk for kk in ("x", "y", "bx", "by", "bw", "bh") if kk in pl]
        f = (t - self.t0) * self.rate
        i0 = int(math.floor(f))
        k = int(math.ceil(tol * self.rate))

        def ok(i):
            return 0 <= i < self.n and all(pl[kk][i] is not None for kk in keys)

        a = next((i for i in range(i0, i0 - k - 1, -1) if ok(i)), None)
        b = next((i for i in range(i0 + 1, i0 + k + 2) if ok(i)), None)
        if a is None and b is None:
            return None
        out = dict.fromkeys(("x", "y", "bx", "by", "bw", "bh"))
        if a is None or b is None:
            i = a if a is not None else b
            out.update({kk: pl[kk][i] for kk in keys})
            return out
        w = (f - a) / (b - a)
        out.update({kk: (1 - w) * pl[kk][a] + w * pl[kk][b] for kk in keys})
        return out


def team_of_hitter(lus, t, hitter):
    """The hitter and partner from the line-up at t ([hitter] alone without line-ups)."""
    if not lus:
        return [hitter]
    return list(next((ps for ps in C.lineup_at(lus, t)["teams"].values() if hitter in ps), [hitter]))


def load(match):
    d, w = C.data_dir(match), C.work_dir(match)
    ball = json.loads((w / "ball.json").read_text())
    players = json.loads((w / "players.json").read_text())
    cal = json.loads((d / "calibration.json").read_text())
    return ball, players, cal


# ============================================================================ features
def side_sign(side):
    """+1 near half (y < 0, facing +y), -1 far half."""
    return 1.0 if side == "near" else -1.0


def flight_features(f, prev, before_hit_bounces, P: Players, cal, lineup_side_players):
    """Features of the hit that starts flight f. prev: the flight that ends at this hit (or None)."""
    t = float(f["t0"])
    s = side_sign(f["side"])
    out = Chain.from_dict(f["chain"])
    kinds, T = f["chain"]["kinds"], f["chain"]["T"]
    feat = {"t": r(t), "side": f["side"], "quality_out": f.get("quality"), "terminal": f.get("terminal")}

    # --- incoming ball: contacts of the previous flight on the hitter's side, before this hit
    bounced, wall_after_bounce, wall_before = False, None, None
    incoming = None
    if prev is not None and abs(float(prev["t1"]) - t) <= CFG["join_tol_s"]:
        incoming = Chain.from_dict(prev["chain"])
        feat["quality_in"] = prev.get("quality")
        pk, pT = prev["chain"]["kinds"], prev["chain"]["T"]
        last_bounce_t = None
        for k in range(1, len(pk) - 1):
            P_k = incoming.P[k]
            own_side = P_k[1] * s < 0          # contact on the hitter's half
            if pk[k] == "F" and own_side:
                bounced, last_bounce_t = True, pT[k]
            elif pk[k] in ("BN", "BF", "L", "R") and own_side:
                if bounced:
                    wall_after_bounce = pk[k]
                else:
                    wall_before = pk[k]
        feat["t_since_bounce"] = r(t - last_bounce_t) if last_bounce_t is not None else None
    else:
        feat["quality_in"] = None
    # a bounce of the incoming ball that the tracker put at the start of this flight (Astra's hit
    # time was early): the ball did bounce before the contact
    early_bounce = before_hit_bounces.get(f["id"])
    if early_bounce is not None:
        bounced = True
    # the return of serve: a serve that is in has bounced in the service box (structural, whatever the fit says)
    feat["after_serve"] = prev is not None and prev.get("shot_type") == "serve"
    feat["incoming_known"] = incoming is not None or early_bounce is not None
    feat["bounced"] = bounced
    feat["early_bounce"] = early_bounce is not None
    feat["wall_after_bounce"] = wall_after_bounce       # off the glass after the bounce
    feat["wall_before_bounce"] = wall_before

    # --- contact point: where the outgoing path starts (after an early bounce, at that bounce)
    t_c = t
    k0 = 0
    if early_bounce is not None:
        k0 = next((k for k in range(1, len(kinds) - 1) if kinds[k] == "F" and abs(T[k] - early_bounce) < 0.02), 0)
        t_c = T[k0]
    p_out = out.P[k0]
    p_in = incoming.pos(t)[0] if incoming is not None else None
    if p_in is not None and early_bounce is None:
        qi, qo = prev.get("quality") or 0, f.get("quality") or 0
        p_c = (np.asarray(p_in) * qi + np.asarray(p_out) * qo) / max(qi + qo, 1e-6)
        feat["contact_gap_m"] = r(np.linalg.norm(np.asarray(p_in) - np.asarray(p_out)), 2)
    else:
        p_c = np.asarray(p_out)
        feat["contact_gap_m"] = None
    feat["contact"] = [r(p_c[0], 2), r(p_c[1], 2), r(p_c[2], 2)]
    feat["contact_z"] = r(max(0.0, p_c[2]), 2)
    feat["contact_z_in"] = r(p_in[2], 2) if p_in is not None else None
    feat["contact_z_out"] = r(p_out[2], 2)

    # --- outgoing flight: first piece after the contact
    v0 = np.asarray(out.v[k0])
    speed = float(np.linalg.norm(v0))
    t_end1 = T[k0 + 1]
    ts = np.linspace(t_c, t_end1, max(2, int((t_end1 - t_c) / 0.02) + 1))
    zs = out.pos(ts)[:, 2]
    feat["out_speed"] = r(speed, 1)
    feat["out_vz"] = r(v0[2], 2)
    feat["out_vy_toward"] = r(v0[1] * s, 2)            # towards the opponents (+) or own back wall (-)
    feat["out_elev_deg"] = r(math.degrees(math.atan2(v0[2], math.hypot(v0[0], v0[1]))), 1)
    feat["out_apex"] = r(float(zs.max()), 2)
    feat["out_first_contact"] = kinds[k0 + 1]
    bounce_y = None
    for k in range(k0 + 1, len(kinds) - 1):
        if kinds[k] == "F" and out.P[k][1] * s > 0:
            bounce_y = abs(float(out.P[k][1]))
            break
    feat["out_bounce_depth"] = r(bounce_y, 2)           # |y| of the first bounce on the far half

    # --- the hitter: of the two players on the hitter's half, the one nearest the contact
    cands = []
    for pid in lineup_side_players:
        st = P.at(pid, t, CFG["player_tol_s"])
        if st is None or st["y"] * s > 0.5:            # the wrong half
            continue
        dxy = math.hypot(st["x"] - p_c[0], st["y"] - p_c[1])
        cands.append((dxy, pid, st))
    cands.sort(key=lambda c: c[0])
    gap = feat["contact_gap_m"]
    # the contact point only re-assigns the hitter when it means something: a well fitted flight that
    # starts at the racket (not an early bounce) and agrees with the incoming flight
    contact_ok = (early_bounce is None and (f.get("quality") or 0) >= CFG["min_quality"]
                  and (gap is None or gap <= CFG["gap_unreliable_m"]))
    feat["contact_ok"] = contact_ok
    if contact_ok and cands:
        hitter, st = cands[0][1], cands[0][2]
    else:
        hitter = f.get("hitter")
        st = next((c[2] for c in cands if c[1] == hitter), None) or P.at(hitter, t, CFG["player_tol_s"])
    feat["hitter_astra"] = f.get("hitter")
    feat["hitter"] = hitter
    if len(cands) >= 2:
        feat["hitter_margin_m"] = r(cands[1][0] - cands[0][0], 2)
    if st is not None:
        feat["hitter_xy"] = [r(st["x"], 2), r(st["y"], 2)]
        feat["hitter_depth"] = r(abs(st["y"]), 2)
        feat["zone"] = model.depth_zone(st["y"])
        # lateral offset of the ball from the body, positive = the player's right (facing the net)
        feat["side_offset_m"] = r((p_c[0] - st["x"]) * s, 2)
        px = model.px_from_court3d(cal, [float(p_c[0]), float(p_c[1]), float(max(p_c[2], 0.0))])
        if px is not None and st["bw"]:
            cx = st["bx"] + st["bw"] / 2.0
            # image x: right of the box centre is the near player's right, the far player's left
            feat["side_offset_box"] = r((px[0] - cx) / st["bw"] * s, 2)
            feat["contact_px"] = [r(px[0], 1), r(px[1], 1)]
            feat["box"] = [r(st["bx"], 0), r(st["by"], 0), r(st["bw"], 0), r(st["bh"], 0)]
            # contact height relative to the box (0 = feet, 1 = head)
            feat["contact_rel_h"] = r((st["by"] + st["bh"] - px[1]) / st["bh"], 2) if st["bh"] else None
    return feat


# ============================================================================ pose features
def _kp_ok(k, i, c=0.3):
    return k[i][2] >= c


def pose_features(seq, side):
    """Features of one player's pose sequence [[dt, box, kpts]] (pose cache) around a hit.
    up: wrist height above the shoulder line in torso lengths (1.0 ~ above the head);
    lat: wrist offset from the shoulder centre along the image x axis, in torso lengths, signed so
    that + is the player's right when facing the net (near half: image right; far half: image left)."""
    s = side_sign(side)
    ups, ext = [], []
    for dt, box, k in seq:
        if k is None or not (_kp_ok(k, 5) and _kp_ok(k, 6)):
            continue
        sx, sy = (k[5][0] + k[6][0]) / 2, (k[5][1] + k[6][1]) / 2
        if _kp_ok(k, 11) and _kp_ok(k, 12):
            torso = math.hypot((k[11][0] + k[12][0]) / 2 - sx, (k[11][1] + k[12][1]) / 2 - sy)
        else:
            torso = (box[3] - box[1]) * 0.3
        if torso < 5:
            continue
        ws = [(k[i][0], k[i][1]) for i in (9, 10) if _kp_ok(k, i)]
        if not ws:
            continue
        up = max((sy - wy) / torso for _, wy in ws)
        if -0.21 <= dt <= 0.07:
            ups.append(up)
        if -0.13 <= dt <= 0.07:
            lat = [(wx - sx) / torso * s for wx, _ in ws]
            j = int(np.argmax([abs(x) for x in lat]))
            ext.append(lat[j])
    out = {}
    if ups:
        out["pose_up_max"] = r(max(ups), 2)
        out["pose_up_n"] = sum(1 for u in ups if u > 0.8)
    if ext:
        out["pose_lat"] = r(float(np.mean(ext)), 2)            # mean signed offset of the extended wrist
        out["pose_lat_ext"] = r(max(ext, key=abs), 2)          # the most extended frame
    return out


# ============================================================================ rules
def classify(feat, astra_type, lefty):
    """-> (type, confidence, reason, log-odds of each decision). Decisions in order: overhead?, smash
    or bandeja, lob?, groundstroke or volley, forehand or backhand. Confidence = the product of the
    probabilities of the decisions taken, times a fit-quality factor."""
    q = feat.get("quality_out") or 0
    if astra_type == "serve":
        return "serve", 0.95, "astra_serve", {}
    # a flight fitted below min_quality says nothing about the ball: only the hitter's depth and pose decide
    weak = q < CFG["min_quality"]
    # an early bounce (the incoming ball bounced after Astra's hit time): the fitted path never reaches the
    # racket, so the "outgoing" piece is the rebound: no height, outgoing or ball-side evidence either
    weak = weak or feat.get("early_bounce", False)
    if weak and feat.get("pose_up_max") is None and feat.get("pose_lat") is None:
        return "unknown", 0.0, "low_quality", {}
    lo = {}
    qf = 0.6 + 0.4 * min(1.0, q / 0.8)         # a poorly fitted flight makes every reading less sure
    gap = feat.get("contact_gap_m")
    rel_z = 0.0 if weak else 0.5 if gap is not None and gap > CFG["gap_unreliable_m"] else 1.0
    spd, vz = feat["out_speed"], feat["out_vz"]
    smash_sig = not weak and spd >= CFG["smash_sig_speed"] and vz <= CFG["smash_sig_vz"]
    lo["overhead"] = ((feat["contact_z"] - CFG["overhead_z"]) / CFG["overhead_soft"] * rel_z
                      + (CFG["bounced_overhead_lo"] if feat["bounced"] else 0.0)
                      + (CFG["smash_sig_lo"] if smash_sig else 0.0))
    if weak:
        lo["overhead"] = CFG["overhead_prior_lo"]
    if feat.get("pose_up_max") is not None:
        lo["overhead"] += clip((feat["pose_up_max"] - CFG["pose_up"]) / CFG["pose_up_soft"], CFG["pose_up_lo_max"])
    p_over = sig(lo["overhead"])
    if p_over >= 0.5:
        lo["smash"] = min((spd - CFG["smash_speed"]) / CFG["smash_speed_soft"],
                          (CFG["smash_vz"] - vz) / CFG["smash_vz_soft"])
        p = sig(lo["smash"])
        if weak:                               # no outgoing flight: overhead, not which one
            return "bandeja", p_over * 0.5 * qf, "overhead_pose_only", lo
        if p >= 0.5:
            return "smash", p_over * p * qf, "overhead_fast_down", lo
        return "bandeja", p_over * (1 - p) * qf, "overhead_controlled", lo
    lo["lob"] = -9.0 if weak else max((feat["out_apex"] - CFG["lob_apex"]) / CFG["lob_apex_soft"],
                    (vz - CFG["lob_vz"]) / CFG["lob_vz_soft"])
    p_lob = sig(lo["lob"])
    if p_lob >= 0.5:
        return "lob", (1 - p_over) * p_lob * qf, "high_or_steep", lo
    base = (1 - p_over) * (1 - p_lob) * qf
    w = CFG["bounce_lo"] if feat.get("early_bounce") else 0.0 if weak else CFG["bounce_lo"] if feat.get("incoming_known") else CFG["bounce_lo_unknown"]
    if gap is not None and gap > CFG["gap_unreliable_m"]:
        w *= 0.5
    depth = feat.get("hitter_depth")
    d_lo = 0.0 if depth is None else max(-CFG["depth_lo_max"], min(CFG["depth_lo_max"],
                                         (depth - CFG["volley_depth"]) / CFG["volley_depth_soft"]))
    lo["ground"] = (w if feat["bounced"] else -w) + d_lo + (CFG["return_lo"] if feat.get("after_serve") else 0.0)
    p_g = sig(lo["ground"])
    if p_g < 0.5:
        return "volley", base * (1 - p_g), "no_bounce_near_net", lo
    off = feat.get("side_offset_m")
    plat = feat.get("pose_lat")
    if (off is None or weak) and plat is None:
        return "unknown", 0.0, "no_hitter", lo
    hand = -1.0 if lefty else 1.0
    lo["forehand"] = 0.0
    if off is not None and not weak:
        lo["forehand"] += clip((hand * off + CFG["side_bias_m"]) / CFG["side_soft"], CFG["ball_side_lo_max"])
    if plat is not None:
        lo["forehand"] += clip(hand * plat / CFG["pose_lat_soft"], CFG["pose_lat_lo_max"])
    p_fh = sig(lo["forehand"])
    if p_fh >= 0.5:
        return "forehand", base * p_g * p_fh, "forehand_side", lo
    return "backhand", base * p_g * (1 - p_fh), "backhand_side", lo


def handedness(rows):
    """Per player: share of bounced (groundstroke) contacts on the right of the body. A player with
    a clearly lower share than the right-handed majority is left-handed."""
    out = {}
    by = defaultdict(list)
    for row in rows:
        f = row["features"]
        if row["astra_type"] == "serve" or not f.get("bounced") or f.get("side_offset_m") is None:
            continue
        if f["contact_z"] >= CFG["overhead_z"] or abs(f["side_offset_m"]) < 0.15:
            continue
        by[f["hitter"]].append(f["side_offset_m"] > 0)
    for pid, v in sorted(by.items()):
        share = sum(v) / len(v)
        out[pid] = {"n": len(v), "right_share": round(share, 3),
                    "hand": "left" if len(v) >= CFG["side_min_n"] and share < CFG["lefty_share"] else "right"}
    return out


# ============================================================================ run
def build(match):
    ball, pdoc, cal = load(match)
    P = Players(pdoc)
    lus = C.lineups(match) or pdoc.get("lineups") or []
    by_rally = defaultdict(list)
    for f in ball["flights"]:
        by_rally[f["rally_id"]].append(f)
    early = {}
    for e in ball["events"]:
        if e["type"] == "bounce" and (e.get("ext") or {}).get("before_hit"):
            early[e["ext"]["flight"]] = e["t"]
    rows = []
    for rid, fl in sorted(by_rally.items()):
        fl.sort(key=lambda f: f["index"])
        for j, f in enumerate(fl):
            prev = fl[j - 1] if j > 0 and fl[j - 1]["index"] == f["index"] - 1 and not fl[j - 1].get("terminal") else None
            lu = C.lineup_at(lus, f["t0"]) if lus else None
            pids = list(P.p)
            if lu and f.get("hitter"):
                team = next((tm for tm, ps in lu["teams"].items() if f["hitter"] in ps), None)
                pids = lu["teams"][team] if team else pids
            feat = flight_features(f, prev, early, P, cal, pids)
            rows.append({"id": f["id"], "rally_id": rid, "index": f["index"], "t_astra": f["t_astra"],
                         "t": feat["t"], "astra_type": f.get("shot_type"), "features": feat})
    pose = {}
    pd = pose_dir(match)
    if pd.exists():
        for fp in pd.glob("*.json"):
            pose.update(json.loads(fp.read_text()))
    n_pose = 0
    for row in rows:
        f = row["features"]
        rec = pose.get(row["id"])
        # far players are 50-90 px tall: their keypoints made the labelled shots worse, so near half only
        if (rec and rec.get(f.get("hitter")) and rec.get("_t") is not None and abs(rec["_t"] - row["t"]) <= POSE_T_TOL
                and (f.get("box") or [0, 0, 0, 0])[3] >= CFG["pose_min_box_h"]):
            f.update(pose_features(rec[f["hitter"]], f["side"]))
            n_pose += "pose_lat" in f or "pose_up_max" in f
    hands = handedness(rows)
    counts = Counter()
    for row in rows:
        f = row["features"]
        lefty = hands.get(f.get("hitter"), {}).get("hand") == "left"
        typ, conf, why, lo = classify(f, row["astra_type"], lefty)
        row.update(type=typ, confidence=r(conf, 3), reason=why, log_odds={k: r(v, 2) for k, v in lo.items()})
        counts[typ] += 1
    doc = {"schema": SCHEMA, "match_id": match, "config": CFG, "handedness": hands,
           "counts": dict(counts.most_common()),
           "inputs": {"ball": {"schema": ball.get("schema"), "version": ball.get("version")}},
           "shots": rows}
    return doc


def cmd_run(a):
    doc = build(a.match)
    out = C.work_dir(a.match) / "shots.json"
    out.write_text(json.dumps(doc, separators=(",", ":")) + "\n")
    n = len(doc["shots"])
    acc = sum(1 for s in doc["shots"] if s["confidence"] >= CFG["accept_conf"] and s["type"] != "serve")
    print(f"shots: {n} hits -> {out.relative_to(ROOT)}; types {doc['counts']}; "
          f"{acc} non-serve at conf >= {CFG['accept_conf']}; hands {{{', '.join(f'{k}: {v['hand']}' for k, v in doc['handedness'].items())}}}")
    ev = evaluate(a.match, doc, quiet=True)
    if ev:
        print(ev["summary"])


# ============================================================================ evaluation
def labels_path(match):
    return C.data_dir(match) / "labels" / "shot_types.json"


def norm_label(t):
    return {"vibora": "bandeja", "return": "unknown", "off_the_glass": "unknown"}.get(t, t)


COARSE = {"serve": "serve", "forehand": "groundstroke", "backhand": "groundstroke", "volley": "volley",
          "smash": "overhead", "bandeja": "overhead", "vibora": "overhead", "lob": "lob"}


def evaluate(match, doc=None, quiet=False, split=None):
    """Accuracy of shots.py and of Astra on the hand labels. A prediction is right when it is the
    label's type or one of its `also_ok` types; `coarse` groups forehand/backhand and smash/bandeja."""
    p = labels_path(match)
    if not p.exists():
        return None
    labels = json.loads(p.read_text())["labels"]
    doc = doc or json.loads((C.work_dir(match) / "shots.json").read_text())
    by_id = {s["id"]: s for s in doc["shots"]}
    rows, missing, unclear = [], [], []
    for lab in labels:
        if split and lab.get("split") != split:
            continue
        s = by_id.get(lab["id"])
        if s is None:
            missing.append(lab["id"])
            continue
        if lab.get("type") in (None, "unclear"):
            unclear.append(s)
            continue
        ok = {norm_label(lab["type"])} | {norm_label(x) for x in lab.get("also_ok", [])}
        rows.append({"id": lab["id"], "truth": norm_label(lab["type"]), "ok": ok, "sure": lab.get("sure", True),
                     "ours": s["type"], "conf": s["confidence"], "astra": norm_label(s["astra_type"])})
    def acc(key, sub=None, coarse=False):
        rs = [r_ for r_ in rows if sub is None or sub(r_)]
        if coarse:
            hit = sum(1 for r_ in rs if COARSE.get(r_[key]) in {COARSE.get(x) for x in r_["ok"]})
        else:
            hit = sum(1 for r_ in rs if r_[key] in r_["ok"])
        return hit, len(rs)
    for r_ in rows:
        r_["fused"] = r_["ours"] if r_["conf"] >= CFG["accept_conf"] else r_["astra"]
    res = {k: acc(k) for k in ("ours", "astra", "fused")}
    res_c = {k: acc(k, coarse=True) for k in ("ours", "astra", "fused")}
    conf_hit = acc("ours", lambda r_: r_["conf"] >= CFG["accept_conf"])
    nonserve = {k: acc(k, lambda r_: r_["truth"] != "serve") for k in ("ours", "astra")}
    sure = {k: acc(k, lambda r_: r_["sure"]) for k in ("ours", "astra")}
    f = lambda x: f"{x[0]}/{x[1]}"
    if not quiet:
        print(f"  sure labels only: shots.py {f(sure['ours'])}, Astra {f(sure['astra'])}; "
              f"{len(unclear)} 'unclear' labels (no hit visible) left out, shots.py typed "
              f"{sum(1 for s in unclear if s['type'] != 'unknown' and s['confidence'] >= CFG['accept_conf'])} of them "
              f"at conf >= {CFG['accept_conf']}; {len(missing)} labels without a shots.json row {missing or ''}")
    summary = (f"eval on {len(rows)} labelled shots: shots.py {f(res['ours'])}, Astra {f(res['astra'])}, "
               f"fused (shots.py at conf >= {CFG['accept_conf']}, else Astra) {f(res['fused'])}; "
               f"non-serve shots.py {f(nonserve['ours'])} vs Astra {f(nonserve['astra'])}; "
               f"coarse shots.py {f(res_c['ours'])}, Astra {f(res_c['astra'])}, fused {f(res_c['fused'])}; "
               f"shots.py at conf >= {CFG['accept_conf']}: {f(conf_hit)}")
    if not quiet:
        print(summary)
        print("confusion (truth -> shots.py | Astra):")
        for t in sorted({r_["truth"] for r_ in rows}):
            rs = [r_ for r_ in rows if r_["truth"] == t]
            print(f"  {t:9s} n={len(rs):2d}  ours {dict(Counter(r_['ours'] for r_ in rs))}  astra {dict(Counter(r_['astra'] for r_ in rs))}")
        print("shots.py misses:")
        for r_ in rows:
            if r_["ours"] not in r_["ok"]:
                print(f"  {r_['id']:8s} truth {r_['truth']:9s} ours {r_['ours']:9s} ({r_['conf']:.2f})  astra {r_['astra']}"
                      f"{'' if r_['sure'] else '  (unsure label)'}")
    return {"n": len(rows), "exact": res, "coarse": res_c, "nonserve": nonserve, "confident": conf_hit,
            "summary": summary}


def cmd_eval(a):
    for split in ("tuning", "validation", None):
        print(f"== {split or 'all'}")
        r_ = evaluate(a.match, split=split, quiet=split is not None)
        if r_ and split:
            print(r_["summary"])
    if not labels_path(a.match).exists():
        print(f"no labels at {labels_path(a.match)}")


# ============================================================================ labelling sheets
def cmd_sheet(a):
    """Frame strips around each hit for labelling: the hitter's team (both players) and the ball's
    fitted contact point, source frames from -0.4 to +0.3 s around the refined hit time."""
    import cv2
    doc = json.loads((C.work_dir(a.match) / "shots.json").read_text())
    by_id = {s["id"]: s for s in doc["shots"]}
    _, pdoc, _ = load(a.match)
    P = Players(pdoc)
    lus = C.lineups(a.match)
    video = str(C.video(a.match))
    outd = C.work_dir(a.match) / "shots_check"
    outd.mkdir(parents=True, exist_ok=True)
    offs = [-0.36, -0.2, -0.1, -0.03, 0.04, 0.12, 0.26]
    W, H, FPS = video_geometry(a.match)
    for sid in a.ids.split(","):
        s = by_id[sid]
        f = s["features"]
        t = s["t"]
        t0 = t + offs[0] - 0.02
        dur = offs[-1] - offs[0] + 0.06
        raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t0:.3f}", "-i", video, "-t", f"{dur:.3f}",
                              "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, check=True).stdout
        frames = np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)
        team = team_of_hitter(lus, t, f.get("hitter"))
        rows = []
        for pid in team:                       # one row per teammate, the chosen hitter first
            st = P.at(pid, t, 0.6)
            if not st or not st["bw"]:
                continue
            cx, cy = st["bx"] + st["bw"] / 2, st["by"] + st["bh"] / 2
            hh = max(st["bh"] * 1.7, 140)
            x0, x1 = int(max(0, cx - hh * 0.65)), int(min(W, cx + hh * 0.65))
            y0, y1 = int(max(0, cy - hh * 0.55)), int(min(H, cy + hh * 0.45))
            tiles = []
            for o in offs:
                k = min(max(int(round((t + o - t0) * FPS)), 0), len(frames) - 1)
                im = frames[k][y0:y1, x0:x1]
                im = cv2.resize(im, (int(im.shape[1] * 260 / im.shape[0]), 260), interpolation=cv2.INTER_CUBIC)
                cv2.putText(im, f"{o:+.2f} {pid}", (4, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)
                tiles.append(im)
            rows.append(np.hstack(tiles))
        rows.sort(key=lambda r_: 0)
        wmax = max(x.shape[1] for x in rows)
        sheet = np.vstack([np.pad(x, ((0, 0), (0, wmax - x.shape[1]), (0, 0))) for x in rows])
        cv2.imwrite(str(outd / f"{sid}.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
        print(outd / f"{sid}.jpg", flush=True)


# ============================================================================ pose cache
POSE_MODEL = ROOT / "work" / "models" / "yolo11n-pose.pt"        # ultralytics weights (free download)
POSE_OV = ROOT / "work" / "models" / "yolo11n-pose_openvino_model" # its OpenVINO export: ~10x faster on CPU
POSE_OFFS = (-0.2, -0.12, -0.06, -0.02, 0.02, 0.06, 0.12)   # s around the refined hit time
POSE_IMGSZ = 320
POSE_T_TOL = 0.06    # s: cached poses are used while the hit time moved less than this


def video_geometry(match):
    """(width, height, fps) of the source video from match_config (`run.py new` probes them)."""
    src = ((C.load(match).get("video") or {}).get("source") or {})
    return int(src.get("width") or 1920), int(src.get("height") or 1080), float(src.get("fps") or 50)


def pose_dir(match):
    return C.work_dir(match) / "shots" / "pose"


def _pose_rally(args):
    """Pose of both players of the hitting team in a few source frames around each hit of one rally.
    -> work/<m>/shots/pose/<rally>.json: {flight id: {player: [[dt, box, kpts(17x3 source px + conf)] ...]}}"""
    match, rid, items = args
    import os
    import cv2  # noqa: F401
    from ultralytics import YOLO
    out_p = pose_dir(match) / f"{rid}.json"
    model = YOLO(str(POSE_OV), task="pose")
    _, pdoc, _ = load(match)
    P = Players(pdoc)
    video = str(C.video(match))
    W, H, FPS = video_geometry(match)
    res = {}
    for fid, t, team in items:
        t0 = max(0.0, t + POSE_OFFS[0] - 0.03)
        dur = POSE_OFFS[-1] - POSE_OFFS[0] + 0.08
        raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t0:.3f}", "-i", video, "-t", f"{dur:.3f}",
                              "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True).stdout
        nfr = len(raw) // (W * H * 3)
        if nfr == 0:
            continue
        frames = np.frombuffer(raw[:nfr * W * H * 3], np.uint8).reshape(-1, H, W, 3)
        rec = {}
        for pid in team:
            seq = []
            for o in POSE_OFFS:
                st = P.at(pid, t + o, 0.4)
                if not st or not st["bw"]:
                    continue
                k = min(max(int(round((t + o - t0) * FPS)), 0), len(frames) - 1)
                cx, cy = st["bx"] + st["bw"] / 2, st["by"] + st["bh"] / 2
                hh = max(st["bh"] * 1.6, 80)
                x0, x1 = int(max(0, cx - hh * 0.6)), int(min(W, cx + hh * 0.6))
                y0, y1 = int(max(0, cy - hh * 0.6)), int(min(H, cy + hh * 0.5))
                crop = np.ascontiguousarray(frames[k][y0:y1, x0:x1])
                if crop.size == 0:
                    continue
                sc = max(1.0, 256.0 / crop.shape[0])
                if sc > 1:
                    crop = cv2.resize(crop, (int(crop.shape[1] * sc), int(crop.shape[0] * sc)), interpolation=cv2.INTER_CUBIC)
                r_ = model.predict(crop, imgsz=POSE_IMGSZ, verbose=False, conf=0.15)[0]
                if r_.keypoints is None or len(r_.boxes) == 0:
                    seq.append([o, None, None])
                    continue
                bxs = r_.boxes.xyxy.numpy() / sc + [x0, y0, x0, y0]
                # the detection that best overlaps the tracked box
                tb = np.array([st["bx"], st["by"], st["bx"] + st["bw"], st["by"] + st["bh"]])
                ix = np.clip(np.minimum(bxs[:, 2], tb[2]) - np.maximum(bxs[:, 0], tb[0]), 0, None) * \
                     np.clip(np.minimum(bxs[:, 3], tb[3]) - np.maximum(bxs[:, 1], tb[1]), 0, None)
                j = int(np.argmax(ix))
                if ix[j] <= 0:
                    seq.append([o, None, None])
                    continue
                kp = r_.keypoints.data.numpy()[j].copy()
                kp[:, 0] = kp[:, 0] / sc + x0
                kp[:, 1] = kp[:, 1] / sc + y0
                seq.append([o, [round(float(v), 1) for v in bxs[j]], np.round(kp, 2).tolist()])
            rec[pid] = seq
        rec["_t"] = round(t, 3)                 # the hit time the frames are centred on
        res[fid] = rec
    out_p.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_p.with_suffix(".tmp")
    tmp.write_text(json.dumps(res, separators=(",", ":")))
    os.replace(tmp, out_p)
    return rid, f"{len(res)} hits"


def cmd_pose(a):
    """Pose cache for every hit (resumable, one file per rally)."""
    from multiprocessing import Pool
    ball, pdoc, _ = load(a.match)
    lus = C.lineups(a.match)
    want = set(a.rallies.split(",")) if a.rallies else None
    jobs = defaultdict(list)
    for f in ball["flights"]:
        if want and f["rally_id"] not in want:
            continue
        team = team_of_hitter(lus, f["t0"], f.get("hitter"))
        jobs[f["rally_id"]].append((f["id"], float(f["t0"]), list(team)))
    if not POSE_OV.exists():
        from ultralytics import YOLO
        YOLO(str(POSE_MODEL)).export(format="openvino", imgsz=POSE_IMGSZ)
    def fresh(rid, items):
        fp = pose_dir(a.match) / f"{rid}.json"
        if not fp.exists():
            return False
        have = json.loads(fp.read_text())
        # a rally is redone when the ball stage moved a hit (re-fit) by more than POSE_T_TOL
        return all(fid in have and have[fid].get("_t") is not None and abs(have[fid]["_t"] - t) <= POSE_T_TOL for fid, t, _ in items)
    todo = [(a.match, rid, it) for rid, it in sorted(jobs.items()) if not fresh(rid, it)]
    print(f"pose: {len(jobs)} rallies, {len(todo)} to do, {a.workers} workers", flush=True)
    with Pool(a.workers) as pool:
        for i, (rid, msg) in enumerate(pool.imap_unordered(_pose_rally, todo), 1):
            print(f"  [{i}/{len(todo)}] {rid}: {msg}", flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "eval", "sheet", "pose"])
    ap.add_argument("--match", default=None)
    ap.add_argument("--ids", default="")
    ap.add_argument("--rallies", default="")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(argv)
    a.match = a.match or C.default_match()
    {"run": cmd_run, "eval": cmd_eval, "sheet": cmd_sheet, "pose": cmd_pose}[a.cmd](a)


if __name__ == "__main__":
    main()
