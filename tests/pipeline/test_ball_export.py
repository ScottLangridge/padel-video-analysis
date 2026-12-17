"""Pure pieces of pipeline/ball_export.py on synthetic values: which contacts belong to the point,
the hit-support score, and the track span (overlap trim, 3D columns only inside flights)."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline"))
import ball_export as E  # noqa: E402
from ball_params import P  # noqa: E402


def bounce(t, inside=True, **kw):
    return {"type": "bounce", "t": t, "in": inside, **kw}


class LiveContacts(unittest.TestCase):
    def test_flight_to_the_next_hit_keeps_everything(self):
        cs = [bounce(1.0), bounce(1.5)]
        self.assertEqual(E.live_contacts(cs, False, None), (cs, None))

    def test_second_bounce_ends_the_point(self):
        cs = [bounce(1.0), {"type": "wall", "t": 1.2, "after_net": True}, bounce(1.6), bounce(2.0)]
        keep, t_dead = E.live_contacts(cs, True, None)
        self.assertEqual([c["t"] for c in keep], [1.0, 1.2, 1.6])
        self.assertEqual(t_dead, 1.6)

    def test_out_bounce_net_and_glass_before_the_bounce(self):
        self.assertEqual(E.live_contacts([bounce(1.0, False), bounce(1.5)], True, None)[1], 1.0)
        self.assertEqual(E.live_contacts([{"type": "net", "t": 0.7}, bounce(1.0)], True, None)[1], 0.7)
        wall = {"type": "wall", "t": 0.9, "after_net": True}
        self.assertEqual(E.live_contacts([wall, bounce(1.2)], True, None)[1], 0.9)

    def test_own_side_bounce_before_the_hit_does_not_decide(self):
        cs = [bounce(0.5, before_hit=True), bounce(1.0), bounce(1.4)]
        self.assertEqual(E.live_contacts(cs, True, None)[1], 1.4)

    def test_contacts_after_the_rally_end_are_dead_ball(self):
        cs = [bounce(1.0), {"type": "wall", "t": 3.0, "after_net": False}]
        keep, t_dead = E.live_contacts(cs, True, 2.0)
        self.assertEqual(len(keep), 1)
        self.assertAlmostEqual(t_dead, 2.0 + P["dead_pad"])


class NoContactScore(unittest.TestCase):
    def test_levels(self):
        self.assertIsNone(E.no_contact_score(None))
        self.assertEqual(E.no_contact_score({"evidence": None}), E.HS_MODEL["few_obs"])
        self.assertAlmostEqual(E.no_contact_score({"evidence": E.HS_MODEL["e50"]}), E.HS_MODEL["top"] / 2, places=3)
        self.assertLess(E.no_contact_score({"evidence": 500.0}), 0.01)


class TrackSpan(unittest.TestCase):
    def samples(self, t):
        n = len(t)
        sm = {k: np.full(n, np.nan) for k in ("u", "v", "x", "y", "z", "conf", "image_conf", "image_run")}
        sm["t"], sm["flight"] = np.asarray(t, float), np.full(n, -1)
        sm["u"][:], sm["image_conf"][:] = 100.0, 0.5
        sm["x"][1:], sm["conf"][1:], sm["flight"][1:] = 1.234, 0.9, 0
        return sm

    def test_trim_and_nulls(self):
        sm = self.samples([1.0, 1.04, 1.08, 1.12])
        span, last = E.track_span(sm, "r1", 1.05, 25.0)
        self.assertEqual((span["t0"], span["n"], span["rally_id"]), (1.08, 2, "r1"))
        self.assertAlmostEqual(last, 1.16)
        d = span["data"]["ball"]
        self.assertEqual(list(d), ["u", "v", "x", "y", "z", "conf", "image_conf", "image_run", "flight"])
        self.assertEqual(d["x"], [123, 123])
        self.assertEqual(d["flight"], [0, 0])
        span, _ = E.track_span(sm, "r1", 0.0, 25.0)
        d = span["data"]["ball"]
        self.assertEqual((d["x"][0], d["conf"][0], d["flight"][0], d["u"][0]), (None, None, None, 100))
        self.assertEqual(E.track_span(sm, "r1", 2.0, 25.0), (None, 2.0))


if __name__ == "__main__":
    unittest.main()
