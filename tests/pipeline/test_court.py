"""court.net_tape_height: one net, read from schema.COURT (0.88 m centre, 0.92 m posts), sagging as a
parabola, the same shape calibrate.py fits the camera to; and the flight fitter's net test uses it.

Run: .venv/bin/python tests/pipeline/test_court.py
"""
import unittest

import numpy as np

import _lib  # noqa: F401  (puts pipeline/ on sys.path)
import ball_flight as bf  # noqa: E402
import calibrate  # noqa: E402
from court import HW, net_tape_height  # noqa: E402
from schema import COURT  # noqa: E402


class NetTape(unittest.TestCase):
    def test_shape(self):
        self.assertAlmostEqual(net_tape_height(0.0), COURT["net_height_centre"])
        for x in (-HW, HW, -7.0, 6.0):                      # at and beyond the posts: post height
            self.assertAlmostEqual(net_tape_height(x), COURT["net_height_post"])
        mid = COURT["net_height_centre"] + 0.25 * (COURT["net_height_post"] - COURT["net_height_centre"])
        self.assertAlmostEqual(net_tape_height(HW / 2), mid)
        xs = np.linspace(-HW, HW, 41)
        np.testing.assert_allclose(net_tape_height(xs), calibrate.net_tape_height(xs))
        self.assertTrue(np.all(np.diff(net_tape_height(np.linspace(0, HW, 11))) > 0))

    def crossing(self, x, z_net):
        """violations() of a fast straight-ish flight along y crossing y = 0 at (x, z_net)."""
        path = bf.Path([0.0, 0.2], (bf.HIT, bf.END), c=[1e-6])
        vy = 30.0
        t_net = 3.0 / vy
        # z(t) = z0 + vz t - g t^2 / 2 (no drag): level at the net
        vz = 9.81 * t_net
        z0 = z_net - vz * t_net + 0.5 * 9.81 * t_net ** 2
        theta = np.array([x, -3.0, z0, 0.0, vy, vz])
        _, tot = bf.violations(path, theta, net_ok=False, dt=0.005)
        return tot

    def test_fitter_uses_the_sag(self):
        # 0.95 m clears the centre tape by more than the 5 cm margin, but not the tape near a post
        self.assertEqual(self.crossing(0.0, 0.95), 0.0)
        self.assertGreater(self.crossing(4.8, 0.95), 0.0)
        self.assertGreater(self.crossing(0.0, 0.90), 0.0)


if __name__ == "__main__":
    unittest.main()
