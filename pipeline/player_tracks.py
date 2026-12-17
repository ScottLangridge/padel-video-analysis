"""Reader of work/<m>/players.json (padel-players/1, docs/PLAYERS.md): the dense per-player series at
`rate_hz` from `t0`, with None where a player was not tracked.

One class, one method per sampling rule its consumers use. Index rounding differs between the
rules on purpose (each method keeps the semantics its consumer was tuned with): add a method rather
than change one. Standard library only (fuse.py runs on the system Python).

  interpolated(pid, t, tol)   linear interpolation between the tracked samples around t
                              (shots.py)
  column(pid, key)            the whole series of one field, None as NaN (rallies_local.py)

The file itself: config.players_json(match) (None when missing).
"""
from __future__ import annotations

import math

POSITION_KEYS = ("x", "y", "bx", "by", "bw", "bh")


class PlayerTracks:
    def __init__(self, doc: dict):
        self.rate, self.t0, self.n = doc["rate_hz"], doc.get("t0", 0.0), doc["n"]
        self.p = doc["players"]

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
