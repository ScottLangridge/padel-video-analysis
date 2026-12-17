"""Step 4: serve geometry, who served from which side (players.json at the serve)."""
from __future__ import annotations

from .common import r3

SERVE_DEPTH_GAP = 1.0   # m: the serving teammate this much deeper (|y|) than the partner is the server
ASTRA_SIDE_REL = 0.85   # P(Astra's serve_side_camera is right) before combining with the tracks
SIDE_REL_CAP = 0.98     # the two side observations are not fully independent (same serve time)
SERVE_WINDOW_S = 0.8    # player positions are the medians over this long before the serve
NO_SERVE_OFFSET_S = 1.0  # without a serve time: rally start + this
GEO_SIDE_STRONG_REL = 0.95  # side from the tracks: server by depth and >= GEO_SIDE_STRONG_D_M off the partner
GEO_SIDE_STRONG_D_M = 1.5
GEO_SIDE_WEAK_REL = 0.75    # side from the tracks otherwise
AGREE_STRONG_REL = 0.9      # side categories: tracks + Astra agree with a strong tracks side


def serve_geometry(works, inp, stats):
    """Per rally the serve observations for the score model (RallyWork.serve):
    server_obs   the deeper player of the serving team (Astra's team is reliable; the server
                 stands behind the baseline, the partner at the net) when one teammate is >= 1 m
                 deeper, else Astra's server;
    side         'deuce' (the server's right) or 'ad', from the server's x relative to the
                 partner's, oriented per end (near: right = +x; far: right = -x), combined with
                 Astra's serve_side_camera (camera left/right, flipped for the far end);
    side_rel     P(side is right): Bayes combination of the two observations' reliabilities."""
    st = stats.serve
    tr = inp.tr
    for w in works:
        r, ar = w.out, w.ann
        lineup = r["teams"]
        t = r["serve_t"] or ar.get("serve_t") or (r["start_t"] + NO_SERVE_OFFSET_S)
        team = r["serving_team"]
        g = {"t": r3(t), "server_obs": r["server"], "side": None, "side_rel": None, "side_cat": None,
             "geo_side": None, "astra_side": None, "depth_gap_m": None, "d_m": None}
        geo_rel = None
        if team in lineup and tr.ok:
            a, b = lineup[team]
            pa, pb = tr.median_xy(a, t - SERVE_WINDOW_S, t), tr.median_xy(b, t - SERVE_WINDOW_S, t)
            if pa and pb:
                gap = abs(pa[1]) - abs(pb[1])
                g["depth_gap_m"] = r3(abs(gap))
                if abs(gap) >= SERVE_DEPTH_GAP:
                    srv, strong = (a if gap > 0 else b), True
                    g["server_obs"] = srv
                    st["server_by_depth"] += 1
                    if srv != r["server"]:
                        st["server_depth_differs_from_hit"] += 1
                else:
                    srv, strong = (r["server"] if r["server"] in (a, b) else None), False
                if srv:
                    ps, pm = (pa, pb) if srv == a else (pb, pa)
                    o = 1.0 if ps[1] < 0 else -1.0
                    d = o * (ps[0] - pm[0])
                    g["d_m"] = r3(d)
                    g["geo_side"] = "deuce" if d > 0 else "ad"
                    geo_rel = GEO_SIDE_STRONG_REL if strong and abs(d) >= GEO_SIDE_STRONG_D_M else GEO_SIDE_WEAK_REL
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
                g["side_cat"] = "agree" if geo_rel >= AGREE_STRONG_REL else "agree_weak"
                st["side_agree"] += 1
            else:
                pg = geo_rel * (1 - ra) / (geo_rel * (1 - ra) + (1 - geo_rel) * ra)
                g["side"], g["side_rel"] = (gs, pg) if pg >= 0.5 else (asd, 1 - pg)
                g["side_cat"] = "disagree"
                st["side_disagree"] += 1
        elif gs:
            g["side"], g["side_rel"] = gs, geo_rel
            g["side_cat"] = "tracks_only"
            st["side_geo_only"] += 1
        elif asd:
            g["side"], g["side_rel"] = asd, ASTRA_SIDE_REL
            g["side_cat"] = "astra_only"
            st["side_astra_only"] += 1
        else:
            st["side_none"] += 1
        g["side_rel"] = r3(g["side_rel"])
        w.serve = g
