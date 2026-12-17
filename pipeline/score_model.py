"""Probabilistic padel score model: an HMM over score states, one set at a time.

Pure functions of per-rally observations (no file I/O); `fuse.py` builds the observations and
writes the results. docs/PIPELINE.md "fuse" step 5 has the reasoning.

Hidden state per set: (games A, games B, points A, points B) or DONE, plus the set's service
order (one of the 8 orders of the 4 players, fixed for the set). Each Astra rally is one step:

  gap      before the rally, k = 0..MAX_MISSED points nobody saw (Poisson, rate from the dead time
           before the rally; a game boundary explains about GAME_BREAK_S of it), winners 50/50
  rally    either a point won by A or B, or "not a point" (a let, a fault-only fragment, a warm-up
           ball) that leaves the score unchanged
  emission the winner evidence (P(A) from the fused sources), the observed server against the
           server the state implies, and the observed serve side (deuce/ad) against the side the
           state implies (even number of points played in the game or tie-break -> deuce)

At the end of the set the state must be DONE (a set that ends unfinished pays P_UNFINISHED).
`end_weights` (wA, wB) weighs the set-winning point by the team that won it: (1, 0) conditions a
set on team A winning it (fuse uses it for a match known to be complete, `match_outcomes`).
Forward-backward gives the marginals (winner, not-a-point, missed points, pre-rally state);
Viterbi gives the jointly most likely path, from which `score_before` is replayed.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

MAX_MISSED = 2          # missed points allowed in one gap
PAUSE_S = 8.0           # median dead time between two points of a game (court7: 95 % < 15 s)
PAUSE_SIGMA = 0.4       # lognormal sigma of that pause
GAME_BREAK_S = 12.0     # extra dead time at a game boundary (median between games 20 s)
POINT_S = 11.0          # median rally duration (a missed point takes this + another pause)
MISSED_SIGMA = 0.35     # lognormal sigma of a gap that holds missed points (sum of several parts)
BROAD_W = 0.1           # weight of the broad component (long pauses)
BROAD_SIGMA = 0.9
P_MISSED = 0.05         # prior missed points per gap (Astra covered 99.6 % of the planned play)
NEG = -1e18
POINT_NAMES = ("0", "15", "30", "40")
DONE = "DONE"


def lse(xs):
    m = max(xs)
    if m <= NEG / 2:
        return NEG
    return m + math.log(sum(math.exp(x - m) for x in xs))


class Scoring:
    """Padel scoring for one set. State (gA, gB, pA, pB) or DONE. golden: at 40-40 the next point
    wins the game. Tie-break at 6-6 (first to 7, by 2). Deuce/advantage is stored as 3-3 / 4-3 and a
    long tie-break is shifted down by 4-4: both keep the parity of points played (serve side) and
    the server phase (a tie-break past 10-10 is therefore labelled 4 points lower)."""

    def __init__(self, golden: bool):
        self.golden = golden
        self._pt = {}

    @staticmethod
    def tiebreak(s):
        return s != DONE and s[0] == 6 and s[1] == 6

    def server_index(self, s):
        """Index into the service order of the server of the next point."""
        g = s[0] + s[1]
        if self.tiebreak(s):
            return (g + (s[2] + s[3] + 1) // 2) % 4
        return g % 4

    @staticmethod
    def side(s):
        """'deuce' (right) when an even number of points of the game / tie-break have been played."""
        return "deuce" if (s[2] + s[3]) % 2 == 0 else "ad"

    def point(self, s, w):
        key = (s, w)
        r = self._pt.get(key)
        if r is None:
            r = self._pt[key] = self._point(s, w)
        return r

    def _point(self, s, w):
        gA, gB, pA, pB = s
        pA, pB = (pA + 1, pB) if w == "A" else (pA, pB + 1)
        if self.tiebreak(s):
            if max(pA, pB) >= 7 and abs(pA - pB) >= 2:
                return DONE
            if pA >= 10 and pB >= 10:
                pA, pB = pA - 4, pB - 4
            return (gA, gB, pA, pB)
        hi, lo = max(pA, pB), min(pA, pB)
        if not (hi >= 4 and (hi - lo >= 2 or self.golden)):
            if pA >= 3 and pB >= 3:
                pA, pB = 3 + (pA > pB), 3 + (pB > pA)
            return (gA, gB, pA, pB)
        gA, gB = (gA + 1, gB) if pA > pB else (gA, gB + 1)
        hi, lo = max(gA, gB), min(gA, gB)
        if (hi >= 6 and hi - lo >= 2) or hi == 7:
            return DONE
        return (gA, gB, 0, 0)

    def label(self, s):
        gA, gB, pA, pB = s
        if self.tiebreak(s):
            return [pA, pB]
        if pA >= 3 and pB >= 3:
            return ["AD", "40"] if pA > pB else ["40", "AD"] if pB > pA else ["40", "40"]
        return [POINT_NAMES[pA], POINT_NAMES[pB]]

    def games_after(self, s, w):
        """Games of the set after point w is played from s (a set-winning point included)."""
        s2 = self.point(s, w)
        if s2 != DONE:
            return [s2[0], s2[1]]
        if self.tiebreak(s):
            return [7, 6] if w == "A" else [6, 7]
        return [s[0] + 1, s[1]] if w == "A" else [s[0], s[1] + 1]


def rotations(lineup: dict):
    """The 8 service orders of a set: [first server, opponent, partner, opponent's partner]."""
    out = []
    for t, u in (("A", "B"), ("B", "A")):
        for a in lineup[t]:
            for b in lineup[u]:
                a2 = next(p for p in lineup[t] if p != a)
                b2 = next(p for p in lineup[u] if p != b)
                out.append((a, b, a2, b2))
    return out


def continued_order(order, games_played: int):
    """The order of the next set if the rotation simply continues after `games_played` games."""
    k = games_played % 4
    return tuple(order[k:] + order[:k])


@dataclass
class Obs:
    """What one rally says. Probabilities are likelihood-calibrated, not hard labels."""
    p_a: float = 0.5                 # P(winner = A | winner evidence); 0.5 = no evidence
    server: str | None = None        # observed server
    server_rel: float = 0.85         # P(observed server is the real one)
    server_mate: float = 0.12        # P(observed = the real server's partner)
    side: str | None = None          # observed serve side 'deuce' | 'ad'
    side_rel: float = 0.95           # P(observed side is right)
    q_skip: float = 0.03             # prior that the rally is not a point
    gap_s: float = 10.0              # dead time before the rally
    uncovered_s: float = 0.0         # part of that gap no Astra chunk saw
    missed_scale: float = 1.0        # multiplies the prior rate of missed points in that gap


def _lognorm_pdf(x, median, sigma):
    if x <= 0:
        x = 0.1
    z = math.log(x / median) / sigma
    return math.exp(-0.5 * z * z) / (x * sigma * math.sqrt(2 * math.pi))


def gap_table(gap_s: float, uncovered_s: float, informative: bool = True, missed_scale: float = 1.0):
    """T[k][b] = P(k missed points) x p(dead time | k, b): the likelihood of the dead time before a
    rally if k points nobody saw were played in it, and b = a game ended in it.

    Measured on court7 (Astra rally end -> next start): within a game the pause is lognormal,
    median 8 s (sigma 0.4); between games 12 s longer; a point lasts a median 11 s. So k missed
    points take about PAUSE_S (k + 1) + POINT_S k + GAME_BREAK_S b. A broad component (weight
    BROAD_W) absorbs long pauses (balls, drinks) without forcing missed points. The prior rate of
    missed points is P_MISSED per gap, plus the time no Astra chunk saw. Gaps that open or close a
    set (changeovers) are not informative about missed points: only the prior applies."""
    lam = (P_MISSED + uncovered_s / 20.0) * missed_scale
    prior = [math.exp(-lam) * lam ** k / math.factorial(k) for k in range(MAX_MISSED + 1)]
    z = sum(prior)
    prior = [p / z for p in prior]
    if not informative:
        return [[p, p] for p in prior]
    out = []
    for k in range(MAX_MISSED + 1):
        row = []
        for b in (0, 1):
            m = PAUSE_S * (k + 1) + POINT_S * k + GAME_BREAK_S * b
            sig = PAUSE_SIGMA if k == 0 else MISSED_SIGMA
            lik = (1 - BROAD_W) * _lognorm_pdf(gap_s, m, sig) + BROAD_W * _lognorm_pdf(gap_s, 2 * m, BROAD_SIGMA)
            row.append(prior[k] * lik)
        out.append(row)
    return out


class StateSpace:
    """Every reachable score state of a set under one format, indexed, with its successors."""

    _cache = {}

    @classmethod
    def get(cls, golden: bool):
        if golden not in cls._cache:
            cls._cache[golden] = cls(golden)
        return cls._cache[golden]

    def __init__(self, golden: bool):
        sc = self.sc = Scoring(golden)
        start = (0, 0, 0, 0)
        states, idx, todo = [start], {start: 0}, [start]
        while todo:
            s = todo.pop()
            if s == DONE:
                continue
            for w in ("A", "B"):
                s2 = sc.point(s, w)
                if s2 not in idx:
                    idx[s2] = len(states)
                    states.append(s2)
                    todo.append(s2)
        order = sorted(states, key=lambda s: (s == DONE, str(s)))     # deterministic numbering
        self.states = order
        self.idx = {s: i for i, s in enumerate(order)}
        self.done = self.idx[DONE]
        self.start = self.idx[start]
        n = len(order)
        self.succ = [None] * n          # (A successor, B successor) or None for DONE
        self.side = [None] * n          # "deuce" | "ad"
        self.srv = [0] * n              # index into the service order
        self.game_start = [False] * n
        for i, s in enumerate(order):
            if s == DONE:
                continue
            self.succ[i] = (self.idx[sc.point(s, "A")], self.idx[sc.point(s, "B")])
            # golden point at 40-40: the receivers choose the side, so it carries no parity
            self.side[i] = None if golden and not sc.tiebreak(s) and s[2] == 3 and s[3] == 3 else Scoring.side(s)
            self.srv[i] = sc.server_index(s)
            self.game_start[i] = s[2] + s[3] == 0
        # gap_paths[i] = [(j, k, crossed, weight)]: the states k missed points lead to from i;
        # weight = sum over paths of 0.5^k (winners of missed points are 50/50); crossed = a game
        # ended in the gap (the rally before ended one, or a missed point did).
        # gap_win[i][n] = (weight won by A, by B) of entry n when it ends the set (j = DONE)
        # inside the gap (who won the missed set point), else None
        self.gap_paths, self.gap_win = [], []
        for i in range(n):
            if self.succ[i] is None:
                self.gap_paths.append([(i, 0, True, 1.0)])
                self.gap_win.append([None])
                continue
            ent, win = [(i, 0, self.game_start[i], 1.0)], [None]
            frontier = {(i, self.game_start[i], None): 1.0}
            for k in range(1, MAX_MISSED + 1):
                nxt = {}
                for (j, c, wt), w in frontier.items():
                    if self.succ[j] is None:
                        continue
                    for team, j2 in zip("AB", self.succ[j]):
                        key = (j2, c or j2 == self.done or self.game_start[j2], team if j2 == self.done else None)
                        nxt[key] = nxt.get(key, 0.0) + 0.5 * w
                merged = {}
                for (j2, c, team), w in nxt.items():
                    m = merged.setdefault((j2, c), [0.0, 0.0, 0.0])
                    m[0] += w
                    if team:
                        m[1 if team == "A" else 2] += w
                for (j2, c), (w, wa, wb) in sorted(merged.items()):
                    ent.append((j2, k, c, w))
                    win.append((wa, wb) if j2 == self.done else None)
                frontier = nxt
            self.gap_paths.append(ent)
            self.gap_win.append(win)


class _Emit:
    """Side and server likelihood of one rally as a function of the pre-rally state."""

    def __init__(self, ss, o, srv_of, team_of):
        self.ss, self.o, self.srv_of, self.team_of = ss, o, srv_of, team_of
        self.t_obs = team_of.get(o.server) if o.server else None
        self.s_bad = max(1e-4, (1 - o.server_rel - o.server_mate) / 2)
        self.tab = {}

    def __call__(self, i):
        v = self.tab.get(i)
        if v is not None:
            return v
        ss, o = self.ss, self.o
        v = 1.0
        if i == ss.done:
            # a rally after the set ended: its server and side are uninformative (normalised
            # like every other state: 1/2 per side, 1/4 per server)
            v = (0.5 if o.side is not None else 1.0) * (0.25 if o.server else 1.0)
        else:
            if o.side is not None:
                sd = ss.side[i]
                v = 0.5 if sd is None else (o.side_rel if sd == o.side else 1 - o.side_rel)
            if o.server:
                e = self.srv_of[i]
                v *= (o.server_rel if e == o.server else
                      o.server_mate if self.team_of.get(e) == self.t_obs else self.s_bad)
        self.tab[i] = v
        return v


@dataclass
class SetResult:
    order: tuple
    log_z: float
    path: list | None = None         # per rally: {"act", "state", "missed", "server"} (MAP)
    end_state: object = None
    missed_at_end: int = 0
    post: list | None = None         # per rally: {"A", "B", "skip", "missed", "state_p"}
    final_games: list = field(default_factory=lambda: [0, 0])


PRUNE = 1e-10                        # drop states below this fraction of a layer's mass


class SetModel:
    """One set under one scoring format. Linear-space forward-backward with per-layer scaling and
    pruning (deterministic); Viterbi in the same layout. A rally that is "not a point" keeps the
    gaps on both sides as ordinary pauses (a variant that merged them into one pause around the
    fragment had lower evidence on court7: -721 vs -712)."""

    def __init__(self, obs: list, lineup: dict, golden: bool, open_gap: tuple, close_gap: tuple,
                 p_unfinished: float, close_informative: bool = False, end_weights: tuple | None = None):
        self.obs, self.lineup = obs, lineup
        self.ss = StateSpace.get(golden)
        self.p_unf = p_unfinished
        # end_weights (wA, wB): factor on the set-winning point by its winner (None = 1, 1).
        # gpaths[i] = [(j, k, crossed, forward weight, Viterbi factor)]: ss.gap_paths with the
        # end weights applied (Viterbi follows one path: 0.5^k x the best allowed winner's weight)
        ew = self.ew = tuple(end_weights) if end_weights else (1.0, 1.0)
        self.gpaths = []
        for ent, win in zip(self.ss.gap_paths, self.ss.gap_win):
            row = []
            for (j, k, c, w), wn in zip(ent, win):
                if wn is None:
                    row.append((j, k, c, w, 0.5 ** k))
                    continue
                fw = wn[0] * ew[0] + wn[1] * ew[1]
                vf = 0.5 ** k * max(ew[0] if wn[0] > 0 else 0.0, ew[1] if wn[1] > 0 else 0.0)
                if fw > 0:
                    row.append((j, k, c, fw, vf))
            self.gpaths.append(row)
        self.team_of = {p: t for t, ps in lineup.items() for p in ps}
        self.gp = [gap_table(*open_gap, informative=False, missed_scale=obs[0].missed_scale if obs else 1.0)] + \
            [gap_table(o.gap_s, o.uncovered_s, missed_scale=o.missed_scale) for o in obs[1:]]
        # the closing gap (last rally -> set break) is informative only for a set known to be complete:
        # then its dead time is a real end-of-set pause that may hold the set's last points nobody saw
        self.gp_close = gap_table(*close_gap, informative=close_informative)
        # rally factors independent of the state: not a point (winner evidence uninformative), A, B
        self.f = [(o.q_skip * 0.5, (1 - o.q_skip) * o.p_a, (1 - o.q_skip) * (1 - o.p_a)) for o in obs]

    def _emit_tables(self, order):
        """Per rally a callable state index -> side x server likelihood (cached per state)."""
        srv_of = [order[k] for k in self.ss.srv]
        return [_Emit(self.ss, o, srv_of, self.team_of) for o in self.obs]

    def _gap(self, layer, T):
        pre = {}
        get = pre.get
        gp = self.gpaths
        for s, v in layer.items():
            for j, k, c, w, _vf in gp[s]:
                pre[j] = get(j, 0.0) + v * T[k][c] * w
        return pre

    def _emit(self, pre, fac, f):
        fs, fa, fb = f
        succ, done = self.ss.succ, self.ss.done
        ewa, ewb = self.ew
        out = {}
        get = out.get
        for s, v in pre.items():
            e = v * fac(s)
            out[s] = get(s, 0.0) + e * fs
            if s != done:
                a, b = succ[s]
                out[a] = get(a, 0.0) + e * fa * (ewa if a == done else 1.0)
                out[b] = get(b, 0.0) + e * fb * (ewb if b == done else 1.0)
        return out

    @staticmethod
    def _norm(layer):
        c = sum(layer.values())
        if c <= 0:
            return layer, float("-inf")
        lim = c * PRUNE
        return {s: v / c for s, v in layer.items() if v > lim}, math.log(c)

    def _end(self, j):
        return 1.0 if j == self.ss.done else self.p_unf

    def forward(self, order):
        """log Z, plus the per-rally layers needed by backward()."""
        ss, tabs = self.ss, self._emit_tables(order)
        layer, log_c = {ss.start: 1.0}, 0.0
        layers, pres = [], []
        for i in range(len(self.obs)):
            layers.append(layer)
            pre = self._gap(layer, self.gp[i])
            pres.append(pre)
            layer, lc = self._norm(self._emit(pre, tabs[i], self.f[i]))
            log_c += lc
        z = sum(v * self._end(j) for j, v in self._gap(layer, self.gp_close).items())
        return log_c + (math.log(z) if z > 0 else float("-inf")), (tabs, layers, pres, layer)

    def backward(self, fw):
        """Per-rally marginals from the forward layers (each step normalised locally)."""
        ss = self.ss
        tabs, layers, pres, last = fw
        succ, done, gp = ss.succ, ss.done, self.gpaths
        ewa, ewb = self.ew

        def back_gap(beta_pre, layer, T):
            """beta over a layer before a gap; also sum alpha T beta per number of missed points."""
            out, per_k = {}, [0.0] * (MAX_MISSED + 1)
            for s, a in layer.items():
                tot = 0.0
                for j, k, c, w, _vf in gp[s]:
                    t = T[k][c] * w * beta_pre.get(j, 0.0)
                    tot += t
                    per_k[k] += a * t
                out[s] = tot
            m = max(out.values(), default=0.0)
            if m > 0:
                out = {s: v / m for s, v in out.items()}
            return out, per_k

        beta, _ = back_gap({j: self._end(j) for j in range(len(ss.states))}, last, self.gp_close)
        post = [None] * len(self.obs)
        for i in range(len(self.obs) - 1, -1, -1):
            fs, fa, fb = self.f[i]
            fac = tabs[i]
            acc = {"A": 0.0, "B": 0.0, "skip": 0.0}
            set_end = {"A": 0.0, "B": 0.0}
            beta_pre, sp = {}, {}
            for s, v in pres[i].items():
                e = fac(s)
                ts = fs * beta.get(s, 0.0)
                ta = tb = 0.0
                if s != done:
                    a, b = succ[s]
                    ta = fa * beta.get(a, 0.0) * (ewa if a == done else 1.0)
                    tb = fb * beta.get(b, 0.0) * (ewb if b == done else 1.0)
                bp = e * (ts + ta + tb)
                beta_pre[s] = bp
                sp[s] = v * bp
                acc["skip"] += v * e * ts
                acc["A"] += v * e * ta
                acc["B"] += v * e * tb
                if s != done:
                    if a == done:
                        set_end["A"] += v * e * ta
                    if b == done:
                        set_end["B"] += v * e * tb
            z = acc["A"] + acc["B"] + acc["skip"]
            zs = sum(sp.values())
            state_p = {ss.states[s]: x / zs for s, x in sp.items() if zs > 0 and x / zs > 1e-6}
            beta, per_k = back_gap(beta_pre, layers[i], self.gp[i])
            zk = sum(per_k)
            missed = sum(k * x for k, x in enumerate(per_k)) / zk if zk > 0 else 0.0
            post[i] = {"A": acc["A"] / z, "B": acc["B"] / z, "skip": acc["skip"] / z,
                       "missed": missed, "state_p": state_p,
                       "set_won": {k: x / z for k, x in set_end.items()}} if z > 0 else \
                {"A": 0.0, "B": 0.0, "skip": 1.0, "missed": 0.0, "state_p": {}, "set_won": {"A": 0.0, "B": 0.0}}
        return post

    def viterbi(self, order, tabs=None):
        """The most likely path: per rally the act, the pre-rally state and the missed points."""
        ss = self.ss
        tabs = tabs or self._emit_tables(order)
        succ, done, gp = ss.succ, ss.done, self.gpaths
        ewa, ewb = self.ew

        def gap_max(layer, T, end=None):
            pre = {}
            for s, v in layer.items():
                for j, k, c, _w, vf in gp[s]:
                    x = v * T[k][c] * vf * (end(j) if end else 1.0)   # one path: 0.5^k (x end weight)
                    if j not in pre or x > pre[j][0] * (1 + 1e-12):
                        pre[j] = (x, s, k)
            return pre

        layer = {ss.start: 1.0}
        steps = []
        for i, (fs, fa, fb) in enumerate(self.f):
            pre = gap_max(layer, self.gp[i])
            fac = tabs[i]
            out = {}
            for s, (v, _, _) in pre.items():
                e = v * fac(s)
                cands = [("skip", s, e * fs)]
                if s != done:
                    a, b = succ[s]
                    cands += [("A", a, e * fa * (ewa if a == done else 1.0)),
                              ("B", b, e * fb * (ewb if b == done else 1.0))]
                for act, s2, x in cands:
                    if s2 not in out or x > out[s2][0] * (1 + 1e-12):
                        out[s2] = (x, s, act)
            m = max(x[0] for x in out.values())
            out = {s: (x[0] / m, x[1], x[2]) for s, x in out.items() if x[0] > m * PRUNE}
            steps.append((pre, out))
            layer = {s: x[0] for s, x in out.items()}
        closing = gap_max(layer, self.gp_close, self._end)
        j_end = max(closing, key=lambda j: (closing[j][0], -j))
        _, s, n_end = closing[j_end]
        self._closing_info = (ss.states[s], n_end, ss.states[j_end])
        path = [None] * len(self.obs)
        for i in range(len(self.obs) - 1, -1, -1):
            pre, out = steps[i]
            _, pre_s, act = out[s]
            _, origin, k = pre[pre_s]
            st = ss.states[pre_s]
            path[i] = {"act": act, "state": st, "missed": k,
                       "server": None if st == DONE else order[ss.srv[pre_s]]}
            s = origin
        return path, ss.states[j_end], n_end

    def final_games(self, path):
        """Games at the end of the set on the MAP path, the missed points after the last rally
        included (the first winner sequence, A before B, that reaches the path's end state)."""
        sc, last = self.ss.sc, [0, 0]
        for st in path:
            if st["state"] == DONE:
                continue
            last = sc.games_after(st["state"], st["act"]) if st["act"] in ("A", "B") else [st["state"][0], st["state"][1]]
        s, k, s_end = self._closing_info
        if k and s != DONE:
            for seq in itertools.product("AB", repeat=k):
                cur, games = s, None
                for w in seq:
                    if cur == DONE:
                        break
                    games, cur = sc.games_after(cur, w), sc.point(cur, w)
                if cur == s_end:
                    return games
        return last


ORDER_MIN_WEIGHT = 1e-6              # orders below this (uniform prior) get no backward/Viterbi pass


def fit_set(obs, lineup, golden, open_gap, close_gap, p_unfinished, orders=None, close_informative=False,
            end_weights=None):
    """Service orders of one set (default: all 8) -> {order: SetResult}; marginals and the MAP
    path only for the orders that carry weight. end_weights: see SetModel."""
    m = SetModel(obs, lineup, golden, open_gap, close_gap, p_unfinished, close_informative, end_weights)
    fws = {order: m.forward(order) for order in (orders or rotations(lineup))}
    zmax = max(lz for lz, _ in fws.values())
    out = {}
    for order, (lz, fw) in fws.items():
        res = SetResult(order=order, log_z=lz)
        if lz - zmax > math.log(ORDER_MIN_WEIGHT):
            res.post = m.backward(fw)
            res.path, res.end_state, res.missed_at_end = m.viterbi(order, fw[0])
            res.final_games = m.final_games(res.path)
        out[order] = res
    return out


def combine_sets(set_fits: list, lineups: list, p_continue: float = 0.6):
    """Order weights per set and the chosen (most probable) order, with a prior that the rotation
    continues from the previous set when the partnerships did not change.

    set_fits[i]: {order: SetResult}. Returns (chosen orders, per-set {order: weight}, log evidence).
    """
    chosen, weights, total = [], [], 0.0
    prev = None
    for i, fits in enumerate(set_fits):
        orders = sorted(fits)
        prior = {o: 1.0 / len(orders) for o in orders}
        if prev is not None and sorted(map(sorted, lineups[i].values())) == sorted(map(sorted, lineups[i - 1].values())):
            cont = continued_order(list(prev.order), sum(prev.final_games))
            if cont in fits:
                prior = {o: (p_continue if o == cont else (1 - p_continue) / (len(orders) - 1)) for o in orders}
        lp = {o: fits[o].log_z + math.log(prior[o]) for o in orders}
        z = lse(list(lp.values()))
        total += z
        w = {o: math.exp(lp[o] - z) for o in orders}
        best = max((o for o in orders if fits[o].path is not None), key=lambda o: (w[o], o))
        chosen.append(best)
        weights.append(w)
        prev = fits[best]
    return chosen, weights, total


def mixed_posterior(fits: dict, weights: dict):
    """Per-rally marginals averaged over the service orders that carry weight."""
    orders = [o for o in sorted(fits) if fits[o].post is not None]
    wsum = sum(weights[o] for o in orders)
    n = len(fits[orders[0]].post)
    out = []
    for i in range(n):
        d = {"A": 0.0, "B": 0.0, "skip": 0.0, "missed": 0.0, "set_won_A": 0.0, "set_won_B": 0.0}
        for o in orders:
            p = fits[o].post[i]
            for k in ("A", "B", "skip", "missed"):
                d[k] += weights[o] / wsum * p[k]
            d["set_won_A"] += weights[o] / wsum * p["set_won"]["A"]
            d["set_won_B"] += weights[o] / wsum * p["set_won"]["B"]
        out.append(d)
    return out


def state_confidence(fits: dict, weights: dict, i: int, state):
    """Posterior probability that the score before rally i is exactly `state`."""
    orders = [o for o in sorted(fits) if fits[o].post is not None]
    wsum = sum(weights[o] for o in orders)
    return sum(weights[o] / wsum * fits[o].post[i]["state_p"].get(state, 0.0) for o in orders)


def choose_formats(ev_adv: list, ev_golden: list, p_switch: float):
    """The scoring format per set (True = golden point) maximising the summed set evidence with a
    prior P(format changes between consecutive sets) = p_switch (Viterbi over 2 states)."""
    ls, lk = math.log(p_switch), math.log(1 - p_switch)
    score = {False: ev_adv[0], True: ev_golden[0]}
    back = []
    for i in range(1, len(ev_adv)):
        nxt, bp = {}, {}
        for g, ev in ((False, ev_adv[i]), (True, ev_golden[i])):
            stay, switch = score[g] + lk, score[not g] + ls
            nxt[g], bp[g] = (stay + ev, g) if stay >= switch else (switch + ev, not g)
        score = nxt
        back.append(bp)
    g = score[True] > score[False]
    out = [g]
    for bp in reversed(back):
        g = bp[g]
        out.append(g)
    return out[::-1]


def match_outcomes(n_sets: int, best_of: int):
    """Set-winner sequences of a best-of-`best_of` match that was played to its end in exactly
    `n_sets` sets: the winner takes the last set and reaches ceil(best_of / 2) sets, the loser
    stays below. [] when no complete match has that many sets."""
    need = best_of // 2 + 1
    out = []
    for seq in itertools.product("AB", repeat=n_sets):
        w = seq[-1]
        if seq.count(w) == need and seq.count("B" if w == "A" else "A") < need:
            out.append(seq)
    return out


def outcome_matches(seq, result: dict) -> bool:
    """Does a set-winner sequence agree with a known result {winner_team?, sets_won? [A, B],
    set_winners? ["A", ...]} (match_config phases[].result)? Keys that are absent do not constrain."""
    if result.get("winner_team") and seq[-1] != result["winner_team"]:
        return False
    sw = result.get("sets_won")
    if sw and [seq.count("A"), seq.count("B")] != list(sw):
        return False
    sw = result.get("set_winners")
    return not sw or list(seq) == list(sw)
