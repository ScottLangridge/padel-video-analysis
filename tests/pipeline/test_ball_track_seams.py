"""The pieces of `ball.py track` that golden does not cover, on small synthetic inputs:
ball_rally.flight_specs, assign_seeds, start_bounds, end_bounds, restart_bounds, _chained_end, the per-flight
random generator (contact_grid, flight_seed), and
ball_seeds.seed_segments on a ballistic flight projected through the committed court7 camera.

The exact values pin the behaviour as it is (constants 0.02 / 0.4 / 0.8 / 0.25, clip order, `prev`
handling); seed_segments is checked for invariants (one segment, on the true path in the image, within 1 m
in 3D).

Run: .venv/bin/python tests/pipeline/test_ball_track_seams.py
"""
import json
import unittest
from types import SimpleNamespace

import numpy as np

from _lib import REAL_MATCH, ROOT  # noqa: E402  (also puts pipeline/ on sys.path)
import ball_rally as BR  # noqa: E402
from ball_camera import Camera  # noqa: E402
from ball_detect import CAND_FIELDS, Cands  # noqa: E402
from ball_seeds import seed_segments  # noqa: E402

DTM = 0.5   # ball_flight.P2["hit_dt_max"]


class Seg:
    """A seed segment stand-in: straight path from p0 with velocity v, candidate rows idx."""

    def __init__(self, t0, t1, idx, p0=(0.0, 0.0, 1.0), v=(0.0, 1.0, 0.0)):
        self.t0, self.t1, self.idx = t0, t1, np.asarray(idx, np.int64)
        self.p0, self.v = np.array(p0, float), np.array(v, float)

    def pos(self, t):
        t = np.atleast_1d(np.asarray(t, float))
        return self.p0 + (t - self.t0)[:, None] * self.v


def hits(*spec):
    return [{"t": t, "shot_type": st, "player": "P1"} for t, st in spec]


class FlightSpecs(unittest.TestCase):
    def test_terminal_rules(self):
        rally = {"end_s": 20.0}
        sp = BR.flight_specs(hits((10.0, "serve"), (11.0, "volley"), (15.0, "lob"), (16.0, "serve")), rally, 21.0)
        self.assertEqual([s["terminal"] for s in sp], [False, True, True, True])
        self.assertEqual([s["te"] for s in sp][0], 11.0)                 # next hit
        self.assertEqual(sp[1]["te"], 11.0 + 3.0)                         # flight_max_s (gap 4.0 > 3.5)
        self.assertAlmostEqual(sp[2]["te"], 16.0 - 0.4)                   # before the next serve
        self.assertAlmostEqual(sp[3]["te"], min(16.0 + 3.0, 20.0 + 0.8, 21.0 - 0.02))
        self.assertIsNone(sp[1]["nxt"])
        self.assertEqual(sp[0]["nxt"]["t"], 11.0)

    def test_window_end_limits(self):
        sp = BR.flight_specs(hits((10.0, "serve")), {"end_s": 12.0}, 11.0)
        self.assertAlmostEqual(sp[0]["te"], 11.0 - 0.02)


class Seeds(unittest.TestCase):
    def specs(self):
        return BR.flight_specs(hits((10.0, "serve"), (11.0, "volley")), {"end_s": 12.0}, 13.0)

    def test_assign_by_overlap_and_court(self):
        W = SimpleNamespace(t=np.arange(20) * 0.1 + 10.0)
        sp = self.specs()
        a = Seg(10.1, 10.5, [1, 2, 3, 4, 5])
        b = Seg(10.8, 11.6, [8, 9, 12, 16])                               # mostly after hit 2
        off = Seg(10.2, 10.4, [6, 7], p0=(6.0, 0.0, 1.0))                 # outside the court: ignored
        BR.assign_seeds(sp, [a, b, off], W)
        self.assertEqual([len(s["segs"]) for s in sp], [1, 1])
        self.assertEqual(sp[0]["seed"].tolist(), [1, 2, 3, 4, 5])
        self.assertAlmostEqual(sp[0]["first"], 10.1)
        self.assertAlmostEqual(sp[0]["last"], 10.5)
        self.assertAlmostEqual(sp[1]["first"], 10.8)
        self.assertAlmostEqual(sp[1]["last"], 11.6)

    def test_no_seeds(self):
        sp = self.specs()
        BR.assign_seeds(sp, [], SimpleNamespace(t=np.zeros(0)))
        self.assertEqual(sp[0]["first"], np.inf)
        self.assertEqual(sp[0]["last"], -np.inf)
        self.assertEqual(sp[0]["seed"].dtype, np.int64)


class Bounds(unittest.TestCase):
    def specs(self, first0=10.2, last0=10.7, first1=11.3, last1=11.8):
        sp = BR.flight_specs(hits((10.0, "serve"), (11.0, "volley")), {"end_s": 12.0}, 13.0)
        sp[0].update(first=first0, last=last0)
        sp[1].update(first=first1, last=last1)
        return sp

    def test_start(self):
        sp = self.specs()
        self.assertEqual(BR.start_bounds(sp, 0, None, DTM), (10.0, (9.5, 10.18)))
        T0, b = BR.start_bounds(sp, 1, None, DTM)                         # after flight 0's seeds
        self.assertAlmostEqual(b[0], 10.72)
        self.assertAlmostEqual(b[1], 11.28)
        self.assertEqual(T0, 11.0)
        prev = {"res": SimpleNamespace(T=np.array([10.0, 10.93]))}
        self.assertEqual(BR.start_bounds(sp, 1, prev, DTM), (10.93, (10.93, 10.93)))

    def test_start_empty_range_collapses_to_hi(self):
        sp = self.specs(first0=9.4)                                       # seeds before the anchor range
        T0, b = BR.start_bounds(sp, 0, None, DTM)
        self.assertAlmostEqual(b[0], 9.38)
        self.assertEqual(b[0], b[1])
        self.assertEqual(T0, b[0])

    def test_end(self):
        sp = self.specs()
        T1, b = BR.end_bounds(sp, 0, DTM)                                 # non-terminal: around hit 2
        self.assertAlmostEqual(b[0], 10.72)
        self.assertAlmostEqual(b[1], 11.28)
        self.assertEqual(T1, 11.0)
        self.assertEqual(BR.end_bounds(sp, 1, DTM), (sp[1]["te"], (sp[1]["te"], sp[1]["te"])))  # terminal: fixed
        sp = self.specs(last0=11.6)                                       # empty: collapses to lo
        T1, b = BR.end_bounds(sp, 0, DTM)
        self.assertAlmostEqual(b[0], 11.62)
        self.assertEqual(b[0], b[1])
        self.assertEqual(T1, b[0])

    def test_restart(self):
        sp = self.specs()
        T0, b = BR.restart_bounds(sp, 0, 10.3, DTM)                       # widened to include T0
        self.assertEqual(T0, 10.3)
        self.assertEqual(b, (9.5, 10.3))
        T0, b = BR.restart_bounds(sp, 1, 11.1, DTM)
        self.assertAlmostEqual(b[0], 10.72)
        self.assertAlmostEqual(b[1], 11.28)
        self.assertEqual(T0, 11.1)


class ChainedEnd(unittest.TestCase):
    def test_good_end(self):
        chain = SimpleNamespace(T=np.array([10.0, 11.0]), P=np.array([[0, 0, 1], [1, 2, 1.5]], float))
        fps = 50.0
        fl = {"inliers": [536, 540, 543, 546, 548, 550], "rms_px": 2.0}    # 5 in (10.7, 11.0]
        out = BR._chained_end(fl, "best", chain, fps)
        self.assertEqual(out["res"], "best")
        self.assertTrue(out["good_end"])
        self.assertEqual(out["end_pos"].tolist(), [1.0, 2.0, 1.5])
        self.assertFalse(BR._chained_end({**fl, "rms_px": 3.0}, "b", chain, fps)["good_end"])
        self.assertFalse(BR._chained_end({**fl, "rms_px": None}, "b", chain, fps)["good_end"])   # None -> 9
        self.assertFalse(BR._chained_end({**fl, "inliers": fl["inliers"][:4]}, "b", chain, fps)["good_end"])


class SeedSegments(unittest.TestCase):
    def test_one_flight(self):
        cal = json.loads((ROOT / "data" / REAL_MATCH / "calibration.json").read_text())
        cam = Camera(cal)
        fps = 50.0
        t = np.arange(0, 0.8, 1 / fps)
        p0, v0 = np.array([1.0, -6.0, 1.0]), np.array([0.5, 14.0, 4.0])
        X = p0 + t[:, None] * v0 + 0.5 * t[:, None] ** 2 * np.array([0, 0, -9.81])
        uv = cam.project(X)
        f0 = 1000
        rows = np.zeros((len(t), len(CAND_FIELDS)))
        rows[:, 0] = f0 + np.arange(len(t))
        rows[:, 1:3] = uv
        rows[:, 3] = 20                       # npx
        rows[:, 4:6] = 5                      # w, h
        rows[:, 6] = 80                       # dmax: strong
        rows[:, 7] = 40                       # dmean
        C = Cands(rows, cam, fps)
        segs = seed_segments(C, cam)
        self.assertEqual(len(segs), 1)
        s = segs[0]
        self.assertGreaterEqual(len(s.idx), 0.8 * len(t))
        tt = np.linspace(s.t0, s.t1, 5)
        truth = p0 + (tt - f0 / fps)[:, None] * v0 + 0.5 * (tt - f0 / fps)[:, None] ** 2 * np.array([0, 0, -9.81])
        # monocular depth is loose; the image path is not
        self.assertLess(np.abs(s.pos(tt) - truth).max(), 1.0)
        self.assertLess(np.abs(cam.project(s.pos(tt)) - cam.project(truth)).max(), 3.0)


class TestFitRandomness(unittest.TestCase):
    """B-2: the contact-time sub-sample is drawn from a generator the caller owns, seeded per flight."""

    def grid(self, seed):
        import ball_flight as bf
        # three contacts with many candidate times: far more than max_combos combinations
        cands = {k: list(np.linspace(0.1, 1.9, 12)) for k in (bf.FLOOR, bf.BACK_FAR, bf.FLOOR)}
        return bf.contact_grid((bf.FLOOR, bf.BACK_FAR, bf.FLOOR), 0.0, 2.0, cands, np.random.default_rng(seed))

    def test_contact_grid_reproducible(self):
        a, b = self.grid(7), self.grid(7)
        self.assertEqual(len(a), 30)
        self.assertEqual(a, b)                    # same seed: same sub-sample, whatever ran before
        self.assertNotEqual(a, self.grid(8))

    def test_no_shared_default_generator(self):
        import inspect
        import ball_flight as bf
        self.assertIs(inspect.signature(bf.contact_grid).parameters["rng"].default, inspect.Parameter.empty)

    def test_flight_seed(self):
        self.assertEqual(BR.flight_seed("r031", 2), BR.flight_seed("r031", 2))
        self.assertNotEqual(BR.flight_seed("r031", 2), BR.flight_seed("r031", 3))
        self.assertNotEqual(BR.flight_seed("r031", 2), BR.flight_seed("r032", 2))


if __name__ == "__main__":
    unittest.main()
