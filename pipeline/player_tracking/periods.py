"""End periods (stretches between changeovers) found without identities, the team pairing of 4
players' court halves, and the line-ups and changeovers of the final identities."""
from __future__ import annotations

import math

import numpy as np

from .appearance import DESC_DIM, hellinger
from .common import RATE

# End periods. Nothing assumes how often ends change: the standard rule (after every odd game) gives
# periods of 1-2 games (~2-8 min), this match changed only at set breaks (35 and 30 min).
MIN_END_S = 90.0              # min length of an end period (period boundaries at least this far apart)
LAYOUT_BIN_S = 10.0           # time bins for the end-period segmentation
LAYOUT_MIN_W = 5.0            # min summed confidence per half for a bin to be used
PERIOD_WIN_S = 90.0           # seconds compared on each side of a candidate boundary (clipped at the
                              # boundaries already found, so short periods are not diluted)
PERIOD_GUARD_S = 20.0         # seconds skipped on each side of it (the changeover walk itself)
PERIOD_MIN_WIN_S = 30.0       # min usable seconds on each side
PERIOD_SPLIT = 0.55           # min same-half colour change on BOTH halves for a period boundary (changeovers
                              # scored 0.78 and 0.69 here, a warm-up hoodie coming off 0.45)


def segment_periods(det, desc, clean, tid, n: int):
    """Split the match into END PERIODS without identities: stretches in which every player stays on
    one half (between changeovers). Each LAYOUT_BIN_S bin gets the summed descriptor of its near-half
    and of its far-half detections. For a candidate boundary c, the PERIOD_WIN_S before and after it
    (minus a PERIOD_GUARD_S guard for the changeover walk) are compared:
      same  = min over halves of the colour change on that half (all four players move, or at
              least one per half when partners rotate). Same-half comparisons, so the lighting
              difference between the ends does not matter.
      swap  = mean over halves of (same-half change - change against the OTHER half after c). At a
              changeover the players who left a half reappear on the other one, so it is positive;
              a warm-up layer coming off, people leaving the court in a set break, or lighting drift
              change one or both halves without a swap (negative here: -0.05 to -0.3).
    Boundaries are taken greedily, strongest first, while same >= PERIOD_SPLIT and swap > 0; each
    accepted boundary clips the windows of its neighbours (short periods are compared only with
    themselves) and no two boundaries are closer than MIN_END_S. Returns [(k0, k1)] sample ranges
    and info."""
    nb = int(math.ceil(n / RATE / LAYOUT_BIN_S))
    S = np.zeros((nb, 2, DESC_DIM))
    Wt = np.zeros((nb, 2))
    m = clean & (desc.sum(1) > 0) & (tid >= 0)
    b = np.minimum((det[m, 0] / LAYOUT_BIN_S).astype(int), nb - 1)
    h = (det[m, 7] > 0).astype(int)
    np.add.at(S, (b, h), desc[m] * det[m, 5:6])
    np.add.at(Wt, (b, h), det[m, 5])
    valid = (Wt >= LAYOUT_MIN_W).all(1)
    win, guard = int(round(PERIOD_WIN_S / LAYOUT_BIN_S)), int(round(PERIOD_GUARD_S / LAYOUT_BIN_S))
    min_win = max(2, int(round(PERIOD_MIN_WIN_S / LAYOUT_BIN_S)))
    sep = int(math.ceil(MIN_END_S / LAYOUT_BIN_S))

    def mean(bins, hh):
        return S[bins, hh].sum(0) / max(Wt[bins, hh].sum(), 1e-9)

    def score(c, cuts):
        prev = max([x for x in cuts if x < c], default=0)
        nxt = min([x for x in cuts if x > c], default=nb)
        lo = [i for i in range(max(prev + (guard if prev else 0), c - guard - win), c - guard) if valid[i]]
        hi = [i for i in range(c + guard, min(nxt - (guard if nxt < nb else 0), c + guard + win)) if valid[i]]
        if len(lo) < min_win or len(hi) < min_win:
            return 0.0, 0.0
        same = [float(hellinger(mean(lo, hh), mean(hi, hh))) for hh in (0, 1)]
        cross = [float(hellinger(mean(lo, hh), mean(hi, 1 - hh))) for hh in (0, 1)]
        return min(same), float(np.mean(same) - np.mean(cross))

    cuts, scores = [], []
    while True:
        best = (0.0, 0.0, None)
        for c in range(1, nb):
            if any(abs(c - x) < sep for x in cuts):
                continue
            same, swap = score(c, cuts)
            if swap > 0 and same > best[0]:
                best = (same, swap, c)
        if best[2] is None or best[0] < PERIOD_SPLIT:
            break
        cuts.append(best[2])
        scores.append(best[:2])
    order = np.argsort(cuts)
    cuts = [cuts[i] for i in order]
    scores = [scores[i] for i in order]
    edges = [0] + cuts + [nb]
    periods = [(int(a_ * LAYOUT_BIN_S * RATE), min(int(b_ * LAYOUT_BIN_S * RATE), n))
               for a_, b_ in zip(edges, edges[1:])]
    info = {"valid_bins": int(valid.sum()), "bin_s": LAYOUT_BIN_S,
            "boundaries_s": [round(c * LAYOUT_BIN_S, 1) for c in cuts],
            "boundary_scores": [round(sc[0], 3) for sc in scores],
            "boundary_swap": [round(sc[1], 3) for sc in scores]}
    return periods, info


def best_pairing(sides: np.ndarray):
    """sides (4, n) in {-1, 0, +1}. The pairing ((a, b), (c, d)) whose partners share a half and
    whose opponents do not, on samples where all 4 are observed. Returns (pairing, score)."""
    m = (sides != 0).all(0)
    best, best_score = ((0, 1), (2, 3)), -1.0
    for pair in (((0, 1), (2, 3)), ((0, 2), (1, 3)), ((0, 3), (1, 2))):
        (a, b), (c, d) = pair
        if not m.any():
            break
        sc = float(np.mean((sides[a, m] == sides[b, m]) & (sides[c, m] == sides[d, m]) & (sides[a, m] != sides[c, m])))
        if sc > best_score:
            best, best_score = pair, sc
    return best, best_score


def partner_array(sides: np.ndarray, periods: list):
    """(4, n) partner of each player per sample (-1 unknown): per end period, the pairing under
    which partners share a half and opponents do not (best_pairing on that period's samples).
    Partnerships are re-estimated per period because they can change between sets."""
    n = sides.shape[1]
    partner = np.full((4, n), -1, np.int8)
    scores = []
    for k0, k1 in periods:
        pairing, sc = best_pairing(sides[:, k0:k1])
        scores.append(round(sc, 3))
        if sc < 0.5:
            continue
        for a_, b_ in pairing:
            partner[a_, k0:k1] = b_
            partner[b_, k0:k1] = a_
    return partner, scores


def lineups_and_changeovers(sides: np.ndarray, periods: list) -> tuple[list, list]:
    """Per end period: which pair is on the near half and which on the far half (partners share a
    half), from the final identities. Consecutive periods with the same line-up are merged. A
    changeover is the switch between two line-ups; its interval runs from the last sample with the
    old near pair both on the near half to the first sample with the new near pair both there,
    searched between the midpoints to the neighbouring boundaries (periods can be short). Line-up
    boundaries are then moved to the changeover END (t_to): the old line-up holds until the new
    one is in place."""
    lineups = []
    for k0, k1 in periods:
        (p1, p2), sc = best_pairing(sides[:, k0:k1])
        seg = sides[:, k0:k1]
        near_first = np.mean(seg[list(p1)][seg[list(p1)] != 0] < 0) if (seg[list(p1)] != 0).any() else 0.5
        near, far = (p1, p2) if near_first >= 0.5 else (p2, p1)
        lu = {"k0": k0, "k1": k1, "near": sorted(map(int, near)), "far": sorted(map(int, far)),
              "pairing_score": round(sc, 3)}
        if lineups and lineups[-1]["near"] == lu["near"] and lineups[-1]["far"] == lu["far"]:
            lineups[-1]["k1"] = k1
        else:
            lineups.append(lu)
    changes = []
    for a_, b_ in zip(lineups, lineups[1:]):
        bnd = b_["k0"]
        lo, hi = (a_["k0"] + bnd) // 2, (bnd + b_["k1"]) // 2
        old_ok = np.flatnonzero((sides[a_["near"], lo:hi] < 0).all(0)) + lo
        old_ok = old_ok[old_ok <= bnd + int(30 * RATE)]
        t_from = int(old_ok.max()) if len(old_ok) else bnd
        new_ok = np.flatnonzero((sides[b_["near"], lo:hi] < 0).all(0)) + lo
        new_ok = new_ok[new_ok > t_from]
        t_to = int(new_ok.min()) if len(new_ok) else bnd
        changes.append({"t_from": round(t_from / RATE, 1), "t_to": round(t_to / RATE, 1),
                        "near_before": a_["near"], "near_after": b_["near"]})
        a_["k1"] = b_["k0"] = t_to
    return lineups, changes
