"""Stage `identify`: tracklets -> exactly 4 identities (colour per half + per-period team layout +
occupancy + motion), line-ups, changeovers -> identities.json."""
from __future__ import annotations

import math

import numpy as np

import jsonio

from .appearance import DESC_DIM, hellinger
from .common import RATE, Ctx, fresh
from .periods import lineups_and_changeovers, partner_array, segment_periods

# 1. Each tracklet gets a colour descriptor: the weighted mean over its clean detections.
# 2. End periods: stretches between changeovers, found where the colours of BOTH halves change
#    (segment_periods). No identities needed, and the halves are compared only with themselves.
# 3. Seeds: within a period each half holds 2 players: constrained agglomerative clustering of that
#    half's tracklets (average linkage, Hellinger distance; tracklets that coexist cannot merge;
#    consecutive tracklets must be reachable at running speed), 2 biggest clusters. The periods'
#    clusters are linked to 4 identities by appearance only (Hungarian, same-half prototypes where
#    possible). Partnerships are NOT assumed constant: they rotate between sets in this match.
# 4. Refinement rounds: every tracklet, longest first, goes to the player with the lowest cost among
#    those free for its span and reachable from that player's neighbouring tracklets:
#      cost = appearance distance to the player's local prototype FOR THAT HALF of the court (far
#             players are smaller, blurrier and lit differently) + TEAM_W x team inconsistency
#             (fraction of the tracklet's samples where the candidate's partner in that period, from
#             the previous round, is on the other half, or an opponent on the same half).
#    The team term is what separates two similarly dressed opponents (here: black and dark olive
#    tops look alike at the far end). Prototypes and per-period partners are re-estimated each
#    round. Elimination and motion continuity place what colour alone cannot. Tracklets that match
#    no player (spectators, coaches, junk) stay unassigned.

SEED_S = 3.0                  # tracklets at least this long seed the clustering
MERGE_MAX = 0.55              # stop merging clusters above this appearance distance
ASSIGN_MAX = 0.95             # appearance distance above which a tracklet is never assigned
ASSIGN_SURE = 0.6             # below this cost a match needs no margin over the other players
ASSIGN_RATIO = 0.85           # otherwise its cost must be this much lower than any other player's
COST_MAX = 1.05               # total cost above which a tracklet stays unassigned
TEAM_W = 0.5                  # weight of the team-consistency term
ROUNDS = 5                    # refinement rounds
PROTO_WIN_S = 480.0           # local colour prototypes: tracklets within +- this many seconds
PROTO_BIN_S = 60.0
PROTO_MIN_W = 20.0            # minimum evidence (sum of detection weights) for a local prototype
ELIM_MIN_S = 2.0              # elimination applies to rejected tracklets at least this long
MOTION_GAP_S = 2.0            # motion continuity: max gap to the neighbouring tracklet
MOTION_JUMP_M = 0.7           # ... and max distance: this + MOTION_SPEED x gap
MOTION_SPEED = 4.0
TRIM_MAX = int(3 * RATE)      # a tracklet may overlap a player's other tracklets this much at its ends
RUN_SPEED = 7.0               # m/s; max plausible speed between tracklets of one player
JUMP_M = 1.5                  # plus this slack (m) for foot-point noise


class Tracklet:
    __slots__ = ("id", "idx", "k0", "k1", "p0", "p1", "desc", "w", "lab", "n", "ks", "sides", "half", "xy")

    def __init__(self, tid, idx, det, desc, lab, clean):
        self.id = tid
        self.idx = idx
        k = np.round(det[idx, 0] * RATE).astype(int)
        self.k0, self.k1, self.n = int(k[0]), int(k[-1]), len(idx)
        self.p0, self.p1 = det[idx[0], 6:8], det[idx[-1], 6:8]
        h = det[idx, 4] - det[idx, 2]
        w = det[idx, 5] * np.clip(h / 80, 0.3, 1.0) * np.where(clean[idx], 1.0, 0.05)
        w = w * (desc[idx].sum(1) > 0)
        self.w = float(w.sum())
        self.desc = (w[:, None] * desc[idx]).sum(0) / max(self.w, 1e-9)
        lw = w[:, None] * np.nan_to_num(lab[idx])
        self.lab = lw.sum(0) / max(self.w, 1e-9)
        self.ks = k
        self.xy = det[idx, 6:8]
        self.sides = np.sign(det[idx, 7]).astype(np.int8)       # +1 far half, -1 near half
        self.half = 1 if np.median(det[idx, 7]) > 0 else 0       # prototype index: 0 near, 1 far

    @property
    def dur(self):
        return (self.k1 - self.k0 + 1) / RATE

    def trimmed(self, lo: int, hi: int) -> "Tracklet | None":
        """Copy restricted to samples lo..hi (colour descriptor kept), or None if empty."""
        m = (self.ks >= lo) & (self.ks <= hi)
        if m.all():
            return self
        if not m.any():
            return None
        t = object.__new__(Tracklet)
        for f in self.__slots__:
            setattr(t, f, getattr(self, f))
        t.idx, t.ks, t.xy, t.sides = self.idx[m], self.ks[m], self.xy[m], self.sides[m]
        t.k0, t.k1, t.n = int(t.ks[0]), int(t.ks[-1]), int(m.sum())
        t.p0, t.p1 = t.xy[0], t.xy[-1]
        return t


def reachable(k_a, p_a, k_b, p_b) -> bool:
    gap = abs(k_b - k_a) / RATE
    return np.hypot(*(p_b - p_a)) <= JUMP_M + RUN_SPEED * gap


class Identity:
    """Occupancy of one player (sorted, non-overlapping tracklets) and colour prototypes per half."""

    def __init__(self, n: int):
        self.trs: list[Tracklet] = []
        self.dsum = np.zeros((2, DESC_DIM))
        self.wsum = np.zeros(2)
        self.side = np.zeros(n, np.int8)        # per sample: +1 far, -1 near, 0 not observed

    @property
    def desc(self):
        return self.dsum.sum(0) / max(self.wsum.sum(), 1e-9)

    def proto(self, half: int) -> np.ndarray:
        """Prototype for one half; falls back to the overall one when that half has little data."""
        if self.wsum[half] >= 20:
            return self.dsum[half] / self.wsum[half]
        return self.desc

    def _pos(self, tr):
        import bisect
        return bisect.bisect_left([t.k0 for t in self.trs], tr.k0)

    def place(self, tr: Tracklet) -> "Tracklet | None":
        """The tracklet as it can join this player, or None. Overlaps with the player's existing
        tracklets are allowed only at the ends (at most TRIM_MAX samples, less than half of it): the
        overlapping samples are trimmed (a person briefly seen twice, or a tracker hand-over). The
        result must be free and reachable from the neighbouring tracklets."""
        lo, hi = tr.k0, tr.k1
        for t in self.trs:
            if t.k1 < tr.k0 or t.k0 > tr.k1:
                continue
            if t.k0 <= tr.k0 and t.k1 - tr.k0 + 1 <= TRIM_MAX:
                lo = max(lo, t.k1 + 1)
            elif t.k1 >= tr.k1 and tr.k1 - t.k0 + 1 <= TRIM_MAX:
                hi = min(hi, t.k0 - 1)
            else:
                return None
        if hi - lo + 1 < max(1, (tr.k1 - tr.k0 + 1) / 2):
            return None
        tr = tr.trimmed(lo, hi)
        if tr is None:
            return None
        i = self._pos(tr)
        prev = self.trs[i - 1] if i > 0 else None
        nxt = self.trs[i] if i < len(self.trs) else None
        if prev is not None and (prev.k1 >= tr.k0 or not reachable(prev.k1, prev.p1, tr.k0, tr.p0)):
            return None
        if nxt is not None and (nxt.k0 <= tr.k1 or not reachable(tr.k1, tr.p1, nxt.k0, nxt.p0)):
            return None
        return tr

    def add(self, tr: Tracklet):
        self.trs.insert(self._pos(tr), tr)
        self.dsum[tr.half] += tr.w * tr.desc
        self.wsum[tr.half] += tr.w
        self.side[tr.ks] = tr.sides


class LocalPrototypes:
    """Colour prototype of each player per court half, from its tracklets within +-PROTO_WIN_S of a
    time (players change clothes: a hoodie comes off after the warm-up). Falls back to the
    whole-match prototype of that half, then to the overall one, when a window has little data."""

    def __init__(self, players: list, n: int):
        nb = int(math.ceil(n / RATE / PROTO_BIN_S)) + 1
        self.S = np.zeros((len(players), 2, nb + 1, DESC_DIM))
        self.W = np.zeros((len(players), 2, nb + 1))
        for i, p in enumerate(players):
            for t in p.trs:
                b = int((t.k0 + t.k1) / 2 / RATE // PROTO_BIN_S) + 1
                self.S[i, t.half, b] += t.w * t.desc
                self.W[i, t.half, b] += t.w
        self.S = np.cumsum(self.S, axis=2)
        self.W = np.cumsum(self.W, axis=2)
        self.players = players
        self.nb = nb
        self.r = int(round(PROTO_WIN_S / PROTO_BIN_S))

    def get(self, i: int, half: int, k: int) -> np.ndarray:
        b = int(k / RATE // PROTO_BIN_S) + 1
        lo, hi = max(b - self.r - 1, 0), min(b + self.r, self.nb)
        w = self.W[i, half, hi] - self.W[i, half, lo]
        if w >= PROTO_MIN_W:
            return (self.S[i, half, hi] - self.S[i, half, lo]) / w
        return self.players[i].proto(half)


def _junctions_ok(trs: list) -> bool:
    for a, b in zip(trs, trs[1:]):
        if not reachable(a.k1, a.p1, b.k0, b.p0):
            return False
    return True


def cluster_seeds(seeds: list) -> list:
    """Constrained agglomerative clustering. Returns list of clusters (lists of Tracklet)."""
    n = len(seeds)
    X = np.array([s.desc for s in seeds])
    W = np.array([s.w for s in seeds], float)
    D = hellinger(X[:, None, :], X[None, :, :]).astype(np.float64)
    k0 = np.array([s.k0 for s in seeds]); k1 = np.array([s.k1 for s in seeds])
    OV = (k0[:, None] <= k1[None, :]) & (k0[None, :] <= k1[:, None])
    np.fill_diagonal(D, np.inf)
    D[OV] = np.inf
    members = {i: [seeds[i]] for i in range(n)}
    alive = np.ones(n, bool)
    while True:
        flat = np.argmin(D)
        a, b = divmod(flat, n)
        if not np.isfinite(D[a, b]) or D[a, b] > MERGE_MAX:
            break
        merged = sorted(members[a] + members[b], key=lambda t: t.k0)
        if not _junctions_ok(merged):
            D[a, b] = D[b, a] = np.inf
            continue
        # merge b into a (Lance-Williams average linkage)
        wa, wb = W[a], W[b]
        D[a] = (wa * D[a] + wb * D[b]) / (wa + wb)
        D[:, a] = D[a]
        OV[a] |= OV[b]
        OV[:, a] = OV[a]
        D[a, OV[a]] = np.inf
        D[OV[a], a] = np.inf
        D[a, a] = np.inf
        D[b, :] = np.inf
        D[:, b] = np.inf
        W[a] = wa + wb
        members[a] = merged
        del members[b]
        alive[b] = False
    return list(members.values())


def _cluster_mean(cluster):
    w = sum(t.w for t in cluster)
    return sum(t.w * t.desc for t in cluster) / w


def period_seeds(trs: dict, periods: list):
    """Initial 4 players. In each period each half holds 2 players: cluster that half's tracklets
    (constrained agglomerative clustering, same lighting and scale) and keep the 2 biggest clusters.
    Then link the periods' clusters to 4 identities, longest period first: Hungarian assignment of
    the period's 4 clusters to the identities, comparing with the identity's prototype for the same
    half when it has one (the same player seen on that half in another period), else the other
    half. Partnerships may change between periods (they rotate for set 3 here), so nothing is
    assumed about teams. Returns 4 lists of tracklets and per-period info."""
    from scipy.optimize import linear_sum_assignment
    found = []
    for pi, (k0, k1) in enumerate(periods):
        halves = []
        for h in (0, 1):
            sub = [t for t in trs.values() if t.w > 0 and t.dur >= SEED_S and t.half == h
                   and k0 <= (t.k0 + t.k1) // 2 < k1]
            cl = sorted(cluster_seeds(sub), key=lambda c_: -sum(t.dur for t in c_)) if sub else []
            halves.append(cl[:2])
        found.append((pi, halves))
    found.sort(key=lambda f: -(periods[f[0]][1] - periods[f[0]][0]))
    players = [[] for _ in range(4)]
    proto = np.full((4, 2, DESC_DIM), np.nan)        # identity x half
    info = []
    for pi, halves in found:
        clusters = [(h, c) for h in (0, 1) for c in halves[h]]
        if not clusters:
            continue
        if all(len(p) == 0 for p in players):
            ids = list(range(len(clusters)))
        else:
            C = np.zeros((len(clusters), 4))
            for r, (h, c) in enumerate(clusters):
                d = _cluster_mean(c)
                for i in range(4):
                    pr = proto[i, h] if not np.isnan(proto[i, h]).any() else proto[i, 1 - h]
                    C[r, i] = float(hellinger(d, pr)) if not np.isnan(pr).any() else 1.0
            rows, ids_ = linear_sum_assignment(C)
            ids = [None] * len(clusters)
            for r, i in zip(rows, ids_):
                ids[r] = int(i)
        for (h, c), i in zip(clusters, ids):
            if i is None:
                continue
            players[i] += c
            pr = proto[i, h]
            d = _cluster_mean(c)
            proto[i, h] = d if np.isnan(pr).any() else (pr + d) / 2
        info.append({"period_s": [round(periods[pi][0] / RATE, 1), round(periods[pi][1] / RATE, 1)],
                     "near": [i for (h, c), i in zip(clusters, ids) if h == 0],
                     "far": [i for (h, c), i in zip(clusters, ids) if h == 1]})
    return players, info


def make_tracklets(det, desc, lab, tid, clean) -> dict:
    order = np.argsort(tid, kind="stable")
    split = np.split(order, np.flatnonzero(np.diff(tid[order])) + 1)
    trs = {}
    for g in split:
        if len(g) == 0 or tid[g[0]] < 0:
            continue
        g = g[np.argsort(det[g, 0], kind="stable")]
        trs[int(tid[g[0]])] = Tracklet(int(tid[g[0]]), g, det, desc, lab, clean)
    return trs


def team_cost(tr: Tracklet, i: int, sides: np.ndarray, partner: np.ndarray) -> float:
    """Fraction of the tracklet's samples where candidate player i would break the team layout of
    its end period: partner on the other half or an opponent on the same half (only samples where
    they are seen)."""
    pj = partner[i, tr.ks]
    bad = tot = 0
    for p in np.unique(pj):
        if p < 0:
            continue
        sel = pj == p
        ks, ts = tr.ks[sel], tr.sides[sel]
        for j in range(4):
            if j == i:
                continue
            sj = sides[j, ks]
            seen = sj != 0
            agree = sj[seen] == ts[seen]
            bad += np.sum(~agree if j == p else agree)
            tot += seen.sum()
    return bad / tot if tot else 0.0


def _continuous(a: Tracklet, b: Tracklet) -> bool:
    """b starts where a ended: short gap and a walkable distance (tighter than `reachable`)."""
    gap = (b.k0 - a.k1) / RATE
    return 0 < gap <= MOTION_GAP_S and np.hypot(*(b.p0 - a.p1)) <= MOTION_JUMP_M + MOTION_SPEED * gap


def fill_by_motion(players: list, rejected: list, protos) -> int:
    """Motion continuity for tracklets the colours could not decide (short, occluded, mixed): one
    goes to a player when it continues that player's track within MOTION_GAP_S on one side, does
    not break it on the other, its colours do not contradict (appearance <= ASSIGN_MAX), and no
    other player fits that way. Longest first; returns how many were assigned."""
    n = 0
    for t in sorted(rejected, key=lambda t: -t.dur):
        fits = []
        for i, p in enumerate(players):
            tt = p.place(t)
            if tt is None:
                continue
            if t.w > 0 and float(hellinger(t.desc, protos.get(i, t.half, (t.k0 + t.k1) // 2))) > ASSIGN_MAX:
                continue
            j = p._pos(tt)
            prev = p.trs[j - 1] if j > 0 else None
            nxt = p.trs[j] if j < len(p.trs) else None
            c_prev = prev is not None and _continuous(prev, tt)
            c_next = nxt is not None and _continuous(tt, nxt)
            if c_prev or c_next:
                fits.append((i, tt))
        if len(fits) == 1:
            players[fits[0][0]].add(fits[0][1])
            n += 1
    return n


def assign_identities(det, desc, lab, tid, clean, n: int):
    trs = make_tracklets(det, desc, lab, tid, clean)
    periods, layout_info = segment_periods(det, desc, clean, tid, n)
    seed_lists, seed_info = period_seeds(trs, periods)
    layout_info["seeds"] = seed_info
    print(f"  periods: {layout_info}")
    players = []
    for c in seed_lists:
        idn = Identity(n)
        for t in sorted(c, key=lambda t: -t.dur):
            tt = idn.place(t)
            if tt is not None:
                idn.add(tt)
        players.append(idn)
    order = sorted(trs.values(), key=lambda t: -t.dur)
    history = []
    for rnd in range(ROUNDS):
        sides = np.array([p.side for p in players])
        partner, pscores = partner_array(sides, periods)
        use_team = True
        protos = LocalPrototypes(players, n)
        new = [Identity(n) for _ in range(4)]
        n_elim = 0
        rejected = []
        for t in order:
            cands = []
            kmid = (t.k0 + t.k1) // 2
            apps = [float(hellinger(t.desc, protos.get(i, t.half, kmid))) if t.w > 0 else 0.5
                    for i in range(4)]
            costs = [apps[i] + (TEAM_W * team_cost(t, i, sides, partner) if use_team else 0.0)
                     for i in range(4)]
            for i in range(4):
                tt = new[i].place(t)
                if tt is None:
                    continue
                # absolute colour gate, and clearly cheaper than any other player (the team term
                # included: it is what separates two dark tops on different teams)
                others = min(costs[j] for j in range(4) if j != i)
                if apps[i] > ASSIGN_MAX or (costs[i] > ASSIGN_SURE and costs[i] > ASSIGN_RATIO * others):
                    continue
                cands.append((costs[i], i, tt))
            cands.sort(key=lambda c: c[:2])
            if cands and cands[0][0] <= COST_MAX and (t.w > 0 or (len(cands) == 1 and t.dur <= 1.0)):
                new[cands[0][1]].add(cands[0][2])   # (no colour evidence: only short ones forced)
                continue
            # Elimination: exactly 4 players. A tracklet that matches nobody's colours (e.g. new
            # clothes) is the one free, reachable player when the other 3 are present during its
            # span and the team layout agrees (both judged on the previous round's assignment).
            if use_team and t.dur >= ELIM_MIN_S:
                present = [np.mean(sides[j, t.ks] != 0) for j in range(4)]
                absent = [i for i in range(4) if present[i] < 0.1]
                i = absent[0] if len(absent) == 1 else None
                tt = new[i].place(t) if i is not None else None
                if tt is not None and min(present[j] for j in range(4) if j != i) >= 0.5 \
                        and team_cost(tt, i, sides, partner) <= 0.2:
                    new[i].add(tt)
                    n_elim += 1
                    continue
            rejected.append(t)
        n_motion = fill_by_motion(new, rejected, protos)
        n_rej = len(rejected) - n_motion
        prev_ids = [{tr.id for tr in p.trs} for p in players]
        changed = sum(1 for i in range(4) for tr in new[i].trs if tr.id not in prev_ids[i])
        players = new
        history.append({"round": rnd, "period_pairing_scores": pscores,
                        "assigned_samples": int(sum(sum(tr.n for tr in p.trs) for p in players)),
                        "rejected": n_rej, "by_elimination": n_elim, "by_motion": n_motion, "moved_tracklets": changed})
        print(f"  round {rnd}: pairing scores {pscores}, rejected {n_rej}, "
              f"by elimination {n_elim}, by motion {n_motion}, moved {changed}")
    return players, trs, periods, layout_info, n_rej, history


def median_lab(lab, clean, det, mine) -> list:
    """Typical Lab colour (torso, legs) of a player: median over its clean near-half detections
    (large and well lit); the median also ignores a warm-up hoodie worn for a minority of the time."""
    m = mine & clean & (det[:, 7] < 0) & ~np.isnan(lab).any(1)
    if m.sum() < 20:
        m = mine & ~np.isnan(lab).any(1)
    return np.median(lab[m], axis=0).tolist() if m.any() else [np.nan] * 6


def stage_identify(ctx: Ctx, force=False):
    out = ctx.dir / "identities.json"
    if not force and fresh(out, [ctx.dir / "tracklets.npz"]):
        print("identify: cached")
        return
    z = np.load(ctx.dir / "tracklets.npz")
    det, desc, lab, tid, clean = z["det"], z["desc"], z["lab"], z["tid"], z["clean"]
    n = int(math.ceil(ctx.duration * RATE))
    players, trs, periods, layout_info, rejected, history = assign_identities(det, desc, lab, tid, clean, n)
    owner = np.full(len(det), -1, int)
    for i, p in enumerate(players):
        for t in p.trs:
            owner[t.idx] = i
    sides = np.array([p.side for p in players])
    lineups, changes = lineups_and_changeovers(sides, periods)
    res = {
        "owner": owner.tolist(),
        "lineups": lineups,
        "changeovers": changes,
        "periods": layout_info,
        "unassigned_tracklets": rejected,
        "rounds": history,
        "n_tracklets": len(trs),
        "prototypes": [p.desc.tolist() for p in players],
        "prototypes_half": [[p.proto(0).tolist(), p.proto(1).tolist()] for p in players],
        "labs": [median_lab(lab, clean, det, owner == i) for i in range(4)],
        "consistency": identity_consistency(det, desc, clean, owner, LocalPrototypes(players, n)),
    }
    jsonio.write_json(out, res, indent=None)
    print(f"identify: {len(trs)} tracklets, unassigned {rejected}, line-ups "
          f"{[(round(l['k0'] / RATE), l['near'], l['far'], l['pairing_score']) for l in lineups]}, "
          f"changeovers {changes}")


def identity_consistency(det, desc, clean, owner, protos: "LocalPrototypes", win_s=10.0) -> dict:
    """Appearance check of the identities: per player, 10 s windows of its clean detections (on one
    half). A window is consistent when its mean colour is closer to that player's local prototype
    than to any other player's. Runs of inconsistent windows count as suspected identity switches.
    (Prototypes come from the same assignment, so this finds windows that look like someone else;
    it cannot see a switch between two players who look the same.)"""
    per, switches, total = [], 0, 0
    kwin = np.floor(det[:, 0] / win_s).astype(int)
    half = (det[:, 7] > 0).astype(int)
    for i in range(4):
        m = (owner == i) & clean & (desc.sum(1) > 0)
        if not m.any():
            per.append(None)
            continue
        key = kwin[m] * 2 + half[m]
        uk, inv = np.unique(key, return_inverse=True)
        mean = np.zeros((len(uk), desc.shape[1]))
        np.add.at(mean, inv, desc[m])
        cnt = np.bincount(inv)
        mean /= cnt[:, None]
        ok = []
        for u, d, c in zip(uk, mean, cnt):
            if c < 10:
                continue
            kmid = int((u // 2 + 0.5) * win_s * RATE)
            dist = [float(hellinger(d, protos.get(j, int(u % 2), kmid))) for j in range(4)]
            ok.append(int(np.argmin(dist)) == i)
        ok = np.array(ok, bool)
        per.append(round(float(ok.mean()) * 100, 1) if len(ok) else None)
        total += len(ok)
        switches += int(np.sum(np.diff(np.r_[0, (~ok).astype(int)]) == 1))
    return {"appearance_consistent_windows_pct": per, "suspected_switch_runs": switches,
            "windows_checked": total}
