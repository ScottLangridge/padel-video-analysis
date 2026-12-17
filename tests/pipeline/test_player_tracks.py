"""pipeline/player_tracks.py on a synthetic players.json: the sampling rules shots.py,
rallies_local.py, fusion, ball_rally.py and hits_audit.py rely on.

Run: python3 tests/pipeline/test_player_tracks.py
"""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
from player_tracks import PlayerTracks  # noqa: E402

DOC = {"rate_hz": 5.0, "t0": 0.0, "n": 6, "players": {
    "P2": {"x": [0.0, 1.0, None, None, 4.0, 5.0], "y": [0.0, -1.0, None, None, -4.0, -5.0]},
    "P1": {"x": [1.0, 1.0, 1.0, 1.0, 1.0, 1.0], "y": [2.0, 2.0, 2.0, 2.0, 2.0, 2.0],
           "bx": [10, 10, 10, 10, 10, 10], "by": [20, 20, 20, 20, 20, 20],
           "bw": [5, 5, 5, 5, 5, 5], "bh": [9, 9, 9, 9, 9, 9]}}}


def test_ids_and_column():
    T = PlayerTracks(DOC)
    assert T.ids() == ["P1", "P2"]
    col = T.column("P2", "x")
    assert col[:2] == [0.0, 1.0] and math.isnan(col[2]) and math.isnan(col[3]) and col[4:] == [4.0, 5.0]


def test_interpolated_between_samples():
    T = PlayerTracks(DOC)
    st = T.interpolated("P2", 0.1, 0.4)          # halfway between samples 0 and 1
    assert abs(st["x"] - 0.5) < 1e-12 and abs(st["y"] + 0.5) < 1e-12
    assert st["bx"] is None and set(st) == {"x", "y", "bx", "by", "bw", "bh"}
    st = T.interpolated("P2", 0.5, 0.4)          # across the gap (samples 1 and 4, within ceil(2) + 1)
    assert abs(st["x"] - 2.5) < 1e-12, st
    assert T.interpolated("P1", 0.3, 0.2)["bw"] == 5


def test_interpolated_one_side_and_none():
    T = PlayerTracks(DOC)
    assert T.interpolated("P2", 0.5, 0.0) is None   # samples 2 and 3 (the only ones looked at) untracked
    assert T.interpolated("P2", 0.6, 0.1)["x"] == 4.0   # 3 untracked: the first tracked one after, alone
    st = T.interpolated("P2", 1.2, 0.2)          # past the end: the last sample alone
    assert st["x"] == 5.0
    assert T.interpolated("P9", 0.0, 1.0) is None


def test_nearest_median_ys():
    T = PlayerTracks(DOC)
    assert T.nearest("P2", 0.5, 0.2) is None                  # samples 2, 3 untracked; 4 (0.8 s) too far
    assert T.nearest("P2", 0.62, 0.2) == (4.0, -4.0, 4)       # sample 4 is 0.18 s away
    assert T.nearest("P2", 0.25, 0.2) == (1.0, -1.0, 1)
    assert T.nearest("P2", 0.62, 0.1) is None and T.nearest("P9", 0.0, 1.0) is None
    assert T.median_xy("P2", 0.0, 1.0) == (2.5, -2.5)        # samples 0, 1, 4, 5
    assert T.median_xy("P2", 0.4, 0.7) is None
    assert T.ys("P2", 0.0, 0.5) == [0.0, -1.0] and T.ys("P9", 0.0, 1.0) == []
    assert abs(T.last_tracked_t() - 1.0) < 1e-12


def test_lineup_at():
    T = PlayerTracks({**DOC, "lineups": [{"t0": 0.0, "t1": 0.5, "teams": {"A": ["P1", "P2"]}}]})
    assert T.lineup_at(0.2) == {"A": ["P1", "P2"]} and T.lineup_at(0.5) is None
    assert PlayerTracks(DOC).lineup_at(0.2) is None


def test_boxes():
    T = PlayerTracks(DOC)
    b = T.interpolated_box("P1", 0.3)
    assert b["box"] == (10.0, 20.0, 15.0, 29.0) and b["x"] == 1.0
    assert T.interpolated_box("P9", 0.3) is None and T.interpolated_box(None, 0.3) is None
    assert T.box_near("P1", 0.3) == (10, 20, 5, 9) and T.box_near("P1", 5.0) is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
