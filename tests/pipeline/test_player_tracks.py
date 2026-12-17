"""pipeline/player_tracks.py on a synthetic players.json: the sampling rules shots.py and
rallies_local.py rely on.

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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
