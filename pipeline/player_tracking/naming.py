"""Names for the 4 identities (P1..P4, from the Astra overview or the near/far convention) and colour
words for their clothes."""
from __future__ import annotations

import cv2
import numpy as np

from .appearance import N_HUE
from .common import RATE, C, Ctx

import artefacts  # noqa: E402  (pipeline/ on sys.path via .common)
from schema import PLAYER_IDS  # noqa: E402

NAME_WIN_S = 120.0            # naming: median x over this long after the warm-up (Astra overview)

HUE_NAMES = ["red-orange", "orange-yellow", "yellow", "lime", "green", "green", "teal", "blue", "blue",
             "purple", "pink", "red"]                       # 12 bins of 30 degrees from 0
V_NAMES = ["black", "very dark", "dark", "mid grey", "light grey", "white"]   # V_EDGES bins


def colour_name(hist: np.ndarray) -> str:
    """Name of the dominant colour of one region histogram (REG_DIM). Under this venue's blue cast
    dark clothes are named by brightness only (see the descriptor notes)."""
    scores = {}
    for j, nm in enumerate(HUE_NAMES):
        scores[nm] = scores.get(nm, 0) + hist[j]
    for j, nm in enumerate(V_NAMES):
        scores[nm] = scores.get(nm, 0) + hist[N_HUE + j]
    return max(scores, key=scores.get)


def lab_hex(lab3) -> str:
    lab = np.uint8([[np.clip(np.nan_to_num(lab3), 0, 255)]])
    rgb = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)[0, 0][::-1].astype(int)
    return "#%02x%02x%02x" % tuple(rgb)


def near_or_far(lu: dict, pid_of: dict, anchor: str) -> list:
    """Player ids of the pair (in line-up `lu`, identity indices) that contains `anchor`."""
    for pair in (lu["near"], lu["far"]):
        ids = [pid_of[j] for j in pair]
        if anchor in ids:
            return ids
    return []


# Lightness / hue words in free-text clothing descriptors (Astra overview), for the naming check.
LIGHT_WORDS = {"white": 9, "off-white": 9, "pale": 8, "cream": 8, "light": 7, "yellow": 7, "orange": 6,
               "red": 5, "grey": 5, "gray": 5, "blue": 4, "green": 4, "olive": 3, "charcoal": 3,
               "navy": 2, "dark": 2, "black": 1}
RED_WORDS = ("orange", "red", "pink", "coral")


def _first_clause(desc: str) -> str:
    return desc.lower().split(",")[0]


def name_players(ctx: Ctx, idn: dict, cols: dict, observed: np.ndarray):
    """P1..P4 for the 4 identities. With an Astra overview, its own facts decide: each overview
    player has start_end (near/far) and start_position (left/right, camera view) at the start of
    play; the identity in that place over NAME_WIN_S after the overview's warm-up end gets that id.
    Without one: P1, P2 = near pair, P3, P4 = far pair, each left to right. Either way the names are
    then checked against the overview's clothing words (lightest, darkest, reddest top) and the
    result is reported, not silently trusted. Returns (names, identity order, naming info)."""
    lus = idn["lineups"]
    l0 = lus[0]
    warm = C.warmup_end_s(ctx.match)
    s0 = min(max(l0["k0"], int((warm or 0.0) * RATE)), l0["k1"] - 1)
    e0 = min(s0 + int(NAME_WIN_S * RATE), l0["k1"])

    def by_x(pair):
        return sorted(pair, key=lambda i: np.nanmedian(cols["x"][i, s0:e0]) if observed[i, s0:e0].any() else 0)

    slots = {("near", "left"): None, ("near", "right"): None, ("far", "left"): None, ("far", "right"): None}
    (slots[("near", "left")], slots[("near", "right")]) = by_x(l0["near"])
    (slots[("far", "left")], slots[("far", "right")]) = by_x(l0["far"])
    ov = artefacts.overview(ctx.match)
    ov_players = (ov or {}).get("players") or []
    keyed = {(p.get("start_end"), p.get("start_position")): p["id"] for p in ov_players}
    if set(keyed) == set(slots) and len(set(keyed.values())) == 4:
        method = "Astra overview start_end/start_position"
        pairs = sorted((keyed[k], i) for k, i in slots.items())
    else:
        method = "convention (no usable overview): near pair left-right, then far pair"
        pairs = list(zip(PLAYER_IDS, slots.values()))
    names, order = [p for p, _ in pairs], [i for _, i in pairs]
    # appearance check against the overview descriptors
    checks = {}
    if ov_players:
        L = {pid: idn["labs"][i][0] for pid, i in pairs}        # torso Lab L (0-255)
        A = {pid: idn["labs"][i][1] for pid, i in pairs}        # torso Lab a (red-green)
        light = {p["id"]: next((v for w, v in sorted(LIGHT_WORDS.items(), key=lambda x: -len(x[0]))
                                if w in _first_clause(p["descriptor"])), None) for p in ov_players}
        if all(v is not None for v in light.values()):
            for kind, pick in (("lightest", max), ("darkest", min)):
                best = pick(light.values())
                said = [p for p, v in light.items() if v == best]
                if len(said) == 1:
                    checks[kind] = {"overview": said[0], "tracked": pick(L, key=L.get)}
        red = [p["id"] for p in ov_players if any(w in _first_clause(p["descriptor"]) for w in RED_WORDS)]
        if len(red) == 1:
            checks["reddest"] = {"overview": red[0], "tracked": max(A, key=A.get)}
    agrees = all(c["overview"] == c["tracked"] for c in checks.values()) if checks else None
    if agrees is False:
        print(f"  WARNING naming: tracked colours disagree with the overview descriptors: {checks}")
    info = {"method": method, "window_s": [round(s0 / RATE, 1), round(e0 / RATE, 1)],
            "warmup_end_s": warm, "appearance_checks": checks, "appearance_agrees": agrees}
    return names, order, info
