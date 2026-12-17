"""Geometry helpers of pipeline/ball_diag.py on synthetic values."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline"))
from ball_diag import along_across, velocity, hint


class AlongAcross(unittest.TestCase):
    def test_axes(self):
        # moving right (+u): an offset ahead is +along; image v points down, so +v (below) is to
        # the right of the motion on screen (across > 0) and -v is to the left (across < 0)
        self.assertEqual(along_across([3, 0], [10, 0]), (3.0, 0.0))
        self.assertEqual(along_across([0, 2], [10, 0]), (0.0, 2.0))
        a, c = along_across([0, -2], [5, 0])
        self.assertEqual((a, c), (0.0, -2.0))

    def test_rotation_invariant_and_vectorised(self):
        off = np.array([[3., 4.], [-1., 2.]])
        vel = np.array([[0., 7.], [1., 1.]])
        a, c = along_across(off, vel)
        np.testing.assert_allclose(a, [4., 1 / np.sqrt(2)])
        np.testing.assert_allclose(c, [-3., 3 / np.sqrt(2)])
        np.testing.assert_allclose(a**2 + c**2, np.sum(off**2, axis=1))

    def test_zero_speed(self):
        a, c = along_across([1, 1], [0, 0])
        self.assertTrue(np.isnan(a) and np.isnan(c))

    def test_velocity(self):
        np.testing.assert_allclose(velocity([0, 0], [1, 1], [4, 2]), [2, 1])
        np.testing.assert_allclose(velocity(None, [1, 1], [4, 2]), [3, 1])
        np.testing.assert_allclose(velocity([0, 0], [1, 1], None), [1, 1])
        self.assertIsNone(velocity(None, [1, 1], None))

    def test_hint(self):
        base = {"label": [0, 0], "marker": [15, 0], "d": 15., "along": 15., "across": 0.,
                "timing": {"-1": 40., "+1": 50.}, "label_cand": None, "label_cand_kept": None}
        self.assertEqual(hint(base, 12), "small-along")
        self.assertEqual(hint({**base, "timing": {"-1": 5., "+1": 50.}}, 12), "timing")
        far = {**base, "d": 200., "along": 150., "across": 130.}
        self.assertEqual(hint(far, 12), "no-candidate")
        self.assertEqual(hint({**far, "label_cand": {"static": True}, "label_cand_kept": False}, 12),
                         "verifier-cut+static")
        self.assertEqual(hint({**far, "label_cand": {"static": False}, "label_cand_kept": True}, 12), "decoder")
        self.assertEqual(hint({**base, "marker": None}, 12), "missing")
        self.assertEqual(hint({**base, "label": None}, 12), "false-marker")


if __name__ == "__main__":
    unittest.main()
