"""Reader of work/<m>/players.json (padel-players/1, docs/PLAYERS.md): the dense per-player series at
`rate_hz` from `t0`, with None where a player was not tracked.

One class, one method per sampling rule its consumers use. Index rounding differs between the
rules on purpose (each method keeps the semantics its consumer was tuned with): add a method rather
than change one. Standard library only (fuse.py runs on the system Python).

  interpolated(pid, t, tol)   linear interpolation between the tracked samples around t
                              (shots.py)
  column(pid, key)            the whole series of one field, None as NaN (rallies_local.py)
  nearest(pid, t, tol)        (x, y, i) of the tracked sample nearest to t (fusion)
  median_xy(pid, t0, t1)      median position over a window (fusion)
  ys(pid, t0, t1)             the tracked y values of a window (fusion)
  last_tracked_t()            time of the last sample where any player is tracked (fusion)
  lineup_at(t)                the partner pairs of players.json `lineups` at t (fusion)
  interpolated_box(pid, t, max_gap)
                              numpy interpolation over every tracked sample within max_gap s, with
                              the box as corners (ball_rally.py; needs numpy)
  box_near(pid, t)            the box of the nearest sample with one, within 5 samples (hits_audit.py)

The file itself: artefacts.players_json(match) (None when missing).
"""
from __future__ import annotations

import math
import statistics

POSITION_KEYS = ("x", "y", "bx", "by", "bw", "bh")


class PlayerTracks:
    def __init__(self, doc: dict):
        self.rate, self.t0, self.n = doc["rate_hz"], doc.get("t0", 0.0), doc["n"]
        self.p = doc["players"]
        self.lineups = doc.get("lineups") or []
        self._np = {}           # pid -> {key: float array, None as NaN} (interpolated_box)

    def ids(self) -> list[str]:
        """Player ids in sorted order."""
        return sorted(self.p)

    def column(self, pid: str, key: str) -> list[float]:
        """The full series of field `key` of player pid, None as NaN."""
        return [math.nan if v is None else v for v in self.p[pid][key]]

    def interpolated(self, pid, t, tol):
        """Linearly interpolated {x, y, bx, by, bw, bh} of player pid at t, or None. The two samples
        used are the last tracked one at or before t and the first after it, each within
        ceil(tol * rate) samples (one side alone: that sample's values). Box values are None when
        players.json has no boxes."""
        pl = self.p.get(pid)
        if pl is None:
            return None
        keys = [kk for kk in POSITION_KEYS if kk in pl]
        f = (t - self.t0) * self.rate
        i0 = int(math.floor(f))
        k = int(math.ceil(tol * self.rate))

        def ok(i):
            return 0 <= i < self.n and all(pl[kk][i] is not None for kk in keys)

        a = next((i for i in range(i0, i0 - k - 1, -1) if ok(i)), None)
        b = next((i for i in range(i0 + 1, i0 + k + 2) if ok(i)), None)
        if a is None and b is None:
            return None
        out = dict.fromkeys(POSITION_KEYS)
        if a is None or b is None:
            i = a if a is not None else b
            out.update({kk: pl[kk][i] for kk in keys})
            return out
        w = (f - a) / (b - a)
        out.update({kk: (1 - w) * pl[kk][a] + w * pl[kk][b] for kk in keys})
        return out

    def nearest(self, pid, t, tol):
        """(x, y, i) of player pid at time t (the tracked sample nearest to round((t - t0) * rate)
        whose time is within tol of t), or None."""
        if pid not in self.p:
            return None
        i0 = int(round((t - self.t0) * self.rate))
        k = int(math.ceil(tol * self.rate))
        best = None
        for i in range(max(0, i0 - k), min(self.n, i0 + k + 1)):
            if self.p[pid]["x"][i] is not None and abs(self.t0 + i / self.rate - t) <= tol + 1e-9:
                if best is None or abs(i - i0) < abs(best - i0):
                    best = i
        return None if best is None else (self.p[pid]["x"][best], self.p[pid]["y"][best], best)

    def median_xy(self, pid, t0, t1):
        """Median (x, y) of player pid over the samples floor((t0 - t0') * rate) ..
        int((t1 - t0') * rate), or None if no sample."""
        if pid not in self.p:
            return None
        a, b = max(0, int(math.floor((t0 - self.t0) * self.rate))), min(self.n, int((t1 - self.t0) * self.rate) + 1)
        pl = self.p[pid]
        xs = [pl["x"][i] for i in range(a, b) if pl["x"][i] is not None]
        ys = [pl["y"][i] for i in range(a, b) if pl["y"][i] is not None]
        return (statistics.median(xs), statistics.median(ys)) if xs and ys else None

    def ys(self, pid, t0, t1):
        """The tracked y values of player pid over the samples int((t0 - t0') * rate) ..
        int((t1 - t0') * rate)."""
        if pid not in self.p:
            return []
        a, b = max(0, int((t0 - self.t0) * self.rate)), min(self.n, int((t1 - self.t0) * self.rate) + 1)
        return [y for y in self.p[pid]["y"][a:b] if y is not None]

    def last_tracked_t(self):
        """The time of the last sample where any player has a value (coverage may be partial
        while the players stage is still running), or None."""
        last = -1
        for pl in self.p.values():
            for i in range(self.n - 1, -1, -1):
                if pl["x"][i] is not None:
                    last = max(last, i)
                    break
        return self.t0 + last / self.rate if last >= 0 else None

    def lineup_at(self, t):
        """The partner pairs the player tracker found at time t (players.json `lineups`), or None."""
        for x in self.lineups:
            if x["t0"] <= t < x["t1"]:
                return x["teams"]
        return None

    def interpolated_box(self, pid, t, max_gap=1.0):
        """{x, y, bx, by, bw, bh, box (x1, y1, x2, y2)} of player pid at time t: numpy linear
        interpolation over the tracked samples within max_gap s, or None."""
        import numpy as np
        if pid not in self.p:
            return None
        P_ = self._np.get(pid)
        if P_ is None:
            P_ = self._np[pid] = {k: np.array([np.nan if a is None else a for a in self.p[pid][k]], float)
                                  for k in POSITION_KEYS}
        i = (t - self.t0) * self.rate
        lo, hi = int(np.floor(i - max_gap * self.rate)), int(np.ceil(i + max_gap * self.rate))
        lo, hi = max(lo, 0), min(hi, self.n - 1)
        ks = np.arange(lo, hi + 1)
        ok = np.isfinite(P_["x"][ks])
        if not ok.any():
            return None
        ks = ks[ok]
        out = {k: float(np.interp(i, ks, P_[k][ks])) for k in POSITION_KEYS}
        out["box"] = (out["bx"], out["by"], out["bx"] + out["bw"], out["by"] + out["bh"])
        return out

    def box_near(self, pid, t):
        """(bx, by, bw, bh) of player pid at the sample nearest to t that has a box, trying offsets
        0, -1, +1, ... +-5 samples, or None."""
        pl = self.p.get(pid)
        if not pl:
            return None
        i0 = int(round((t - self.t0) * self.rate))
        for d in (0, -1, 1, -2, 2, -3, 3, -4, 4, -5, 5):
            i = i0 + d
            if 0 <= i < self.n and pl["bx"][i] is not None:
                return pl["bx"][i], pl["by"][i], pl["bw"][i], pl["bh"][i]
        return None
