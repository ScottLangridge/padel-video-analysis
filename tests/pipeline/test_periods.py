"""End-period segmentation (player_tracking.periods.segment_periods) on frequent changeovers.

This match changed ends only at set breaks, so the standard rule (ends change after every odd game:
periods of 1-2 games) is simulated: blocks of set 1 (team A near) and set 2 (team B near) from the
cached tracklets are interleaved on a new timeline, with block lengths of one or two games. The
segmentation must find every join (within 30 s) and nothing else.

Run: .venv/bin/python tests/pipeline/test_periods.py   (skips, exit 77, without work/<m>/players/tracklets.npz)
"""
import math
import sys

import numpy as np

from _lib import REAL_MATCH, ROOT, skip  # also puts pipeline/ on sys.path
from player_tracking.common import RATE  # noqa: E402
from player_tracking.periods import segment_periods  # noqa: E402

TRACKLETS = ROOT / "work" / REAL_MATCH / "players/tracklets.npz"
SETS = {"A_near": (600.0, 1800.0), "B_near": (1900.0, 3840.0)}     # sources inside one end period
BLOCKS = [125, 265, 115, 290, 140, 250, 135, 275, 120, 260]          # s: ~1 game, then ~2-game periods
# (the earlier 3-min-window segmentation found only 2 of these 9 joins)


def synth(det, desc, clean, tid):
    rows, t_new, joins = [], 0.0, []
    cursor = {k: a for k, (a, _) in SETS.items()}
    for i, L in enumerate(BLOCKS):
        src = "A_near" if i % 2 == 0 else "B_near"
        a = cursor[src]
        assert a + L <= SETS[src][1], "not enough source footage for the blocks"
        m = (det[:, 0] >= a) & (det[:, 0] < a + L)
        idx = np.flatnonzero(m)
        rows.append((idx, t_new - a, i))
        cursor[src] = a + L
        t_new += L
        joins.append(t_new)
    idx = np.concatenate([r[0] for r in rows])
    d = det[idx].copy()
    d[:, 0] += np.concatenate([np.full(len(r[0]), r[1]) for r in rows])
    # tracklet ids must not continue across a join
    t2 = tid[idx].copy()
    blk = np.concatenate([np.full(len(r[0]), r[2]) for r in rows])
    t2 = np.where(t2 >= 0, t2 * 100 + blk, -1)
    o = np.argsort(d[:, 0], kind="stable")
    return d[o], desc[idx][o], clean[idx][o], t2[o], joins[:-1], t_new


def main() -> int:
    if not TRACKLETS.exists():
        return skip(f"{TRACKLETS} missing")
    z = np.load(TRACKLETS)
    det, desc, clean, tid, joins, total = synth(z["det"], z["desc"], z["clean"], z["tid"])
    n = int(math.ceil(total * RATE))
    periods, info = segment_periods(det, desc, clean, tid, n)
    found = info["boundaries_s"]
    print("joins", joins)
    print("found", found, info["boundary_scores"], info["boundary_swap"])
    missed = [j for j in joins if not any(abs(f - j) <= 30 for f in found)]
    extra = [f for f in found if not any(abs(f - j) <= 30 for j in joins)]
    assert not missed, f"missed changeovers at {missed}"
    assert not extra, f"spurious boundaries at {extra}"
    # and the real match: exactly its two set-break changeovers. These times are ground truth (the
    # players' set breaks, data/<m>/match_config.json), not a pipeline output, so pinning them is
    # allowed (AGENTS.md: no pins of real-match outputs).
    periods, info = segment_periods(z["det"], z["desc"], z["clean"], z["tid"], int(math.ceil(5354.2 * RATE)))
    real = info["boundaries_s"]
    assert len(real) == 2 and abs(real[0] - 1840) <= 30 and abs(real[1] - 3900) <= 40, real
    print("ok: test_periods")
    return 0


if __name__ == "__main__":
    sys.exit(main())
