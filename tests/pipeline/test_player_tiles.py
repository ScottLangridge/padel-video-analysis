"""pipeline/player_tracking/common.py derive_tiles: crop_y0 (the first decoded row) is even, so
ffmpeg's crop returns exactly the rows the frame readers expect (court3, 2026-12-19: an odd 187 gave
one row fewer per frame and frames were misread), and it never cuts into a tile.

Synthetic projection (no calibration file). Run: .venv/bin/python tests/pipeline/test_player_tiles.py
"""
import unittest
from unittest import mock

from _lib import ROOT  # noqa: F401  (puts pipeline/ on sys.path)
from player_tracking import common  # noqa: E402


def fake_projection(v_shift: float):
    """A toy camera: x -> u linearly, far (y up to 10.6 m) and high (z) -> small v; shifted by v_shift px."""
    def px(cal, p):
        x, y, z = p
        return (960 + 70 * x, v_shift + 600 - 38 * y - 60 * z + 8 * (y < 0) * -y)
    return px


class CropY0(unittest.TestCase):
    def test_even_and_above_every_tile(self):
        cal = {"image_size": [1920, 1080]}
        seen_odd_raw = False
        for shift in range(0, 6):
            with mock.patch.object(common.M, "px_from_court3d", fake_projection(200 + shift)):
                d = common.derive_tiles(cal)
            raw = min(t[2] for t in d["tiles"])
            seen_odd_raw |= raw % 2 == 1
            self.assertEqual(d["crop_y0"] % 2, 0, d)
            self.assertIn(raw - d["crop_y0"], (0, 1), d)
            self.assertTrue(all(t[2] >= d["crop_y0"] for t in d["tiles"]), d)
        self.assertTrue(seen_odd_raw, "the fixture must exercise an odd first row")


if __name__ == "__main__":
    unittest.main()
