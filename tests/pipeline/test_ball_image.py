"""Local image-space tracking and interpolation on synthetic observations."""
import unittest
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

import numpy as np

import _lib  # noqa: F401  (puts pipeline/ on sys.path)
import ball_export
from ball_cache import BallCache, window_tag
from ball_image import image_samples, contact, _hold, _join, _interpolate

FPS = 50.0   # synthetic fixtures are counted in 50 fps source frames


class BallImage(unittest.TestCase):
    def test_short_occlusion_and_distractors(self):
        f = np.arange(30)
        true = np.column_stack((f, 80 + f*7, 66 + f*3, .95 * np.ones_like(f)))
        candidates = np.vstack((np.delete(true, [8, 9, 10], axis=0),
                                [8, 800, 400, .999], [12, 320, 700, .999]))
        out = image_samples(candidates[::-1], f, fps=FPS)
        np.testing.assert_allclose(out["u"], true[:, 1])
        np.testing.assert_allclose(out["v"], true[:, 2])
        self.assertLess(out["image_conf"][9], out["image_conf"][6])

    def test_occluded_contact(self):
        f = np.arange(20)
        v = np.where(f < 8, f*15, 120 - (f-8)*30)
        obs = np.column_stack((f, 85 + f*4, v, .99*np.ones_like(f)))
        xy, _ = _interpolate(obs[(f < 6) | (f > 12)], f, 1.)
        np.testing.assert_allclose(xy, obs[:, 1:3])

    def test_acceleration(self):
        f = np.arange(20)
        obs = np.column_stack((f, 50 + 5*f + f*f, 100 + f, .99*np.ones_like(f)))
        xy, _ = _interpolate(obs[(f < 6) | (f > 12)], f, 1.)
        np.testing.assert_allclose(xy, obs[:, 1:3])

    def test_restart(self):
        f = np.arange(20)
        run = np.column_stack((f, 50+f*7, 400+f*4, .98*np.ones_like(f)))
        out = image_samples(np.vstack((run, run+[50, 800, 0, 0])), np.arange(70), fps=FPS)
        self.assertTrue(np.isnan(out["u"][24:46]).all())
        self.assertNotEqual(out["image_run"][12], out["image_run"][56])

    def test_export_with_and_without_verifier(self):
        frames = np.arange(20)
        sm = dict(t=frames/50, x=frames*.1, conf=frames/20, flight=frames*0,
                  u=frames*3, v=frames*2)
        rec = dict(fps=50, t0=0, t1=.4)
        cam = SimpleNamespace(size=(1920, 1080))
        tag = window_tag(0, .4)
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(ball_export, "BallCache", lambda m: BallCache(m, root=temp)), \
             patch("ball_sync.align") as align:
            for subdir in ("cands", "verif"):
                (Path(temp) / subdir).mkdir()
            rows = np.column_stack((frames, frames*7+50, frames*5))
            np.savez(Path(temp) / "cands" / f"cands_{tag}.npz", cands=rows)
            ball_export.overlay_samples("fixture", rec, cam, sm)
            np.testing.assert_equal(sm["u"], frames*3)
            align.assert_not_called()
            np.save(Path(temp) / "verif" / f"verif_{tag}.npy", np.ones_like(frames))
            ball_export.overlay_samples("fixture", rec, cam, sm)
            align.assert_called_once()
            np.testing.assert_allclose(sm["u"], rows[:,1])
            np.testing.assert_equal(sm["x"], frames*.1)
            np.testing.assert_equal(sm["conf"], frames/20)

    def test_hold_at_contact(self):
        # Slow ball merging with a racket: the marker stays near the last sighting for 3 frames.
        f = np.arange(20)
        run = np.column_stack((f, 400 + f, 300 - f, .98*np.ones_like(f)))
        out = image_samples(run, np.arange(30), fps=FPS)
        self.assertTrue(np.isfinite(out["u"][20:23]).all())
        self.assertTrue(np.isnan(out["u"][23:]).all())
        np.testing.assert_allclose(out["u"][20:23], [420, 421, 422])
        self.assertLess(out["image_conf"][20], .5)
        out = image_samples(run, np.arange(30), hold=False, fps=FPS)
        self.assertTrue(np.isnan(out["u"][20:]).all())

    def test_hold_reach_is_bounded(self):
        edge = np.column_stack((np.arange(5), np.arange(5)*30., np.zeros(5), np.ones(5)))[::-1]
        held = _hold(edge, 50., 1., frames=3, reach=12., max_speed=None)
        self.assertEqual(len(_hold(edge, 50., 1., max_speed=4.)), 5)
        self.assertEqual(len(held), 8)
        self.assertTrue(np.all(np.abs(held[:3, 1] - 120) <= 12 + 1e-9))

    def test_contact_join(self):
        # Incoming (6, 4) px/frame to a racket contact at frame 20, outgoing (-5, -8).
        f_in, f_out = np.arange(10, 19), np.arange(22, 32)
        inc = np.column_stack((f_in, 220 + 6*(f_in-20), 180 + 4*(f_in-20), np.ones(9)))
        out = np.column_stack((f_out, 220 - 5*(f_out-20), 180 - 8*(f_out-20), np.ones(10)))
        point = contact(inc, out)
        np.testing.assert_allclose(point, [20, 220, 180], atol=1e-6)
        runs = _join([out, inc], 1.)
        self.assertEqual(len(runs), 1)
        xy, _ = _interpolate(runs[0], np.arange(10, 32), 1.)
        true_u = np.where(np.arange(10, 32) <= 20, 220 + 6*(np.arange(10, 32)-20), 220 - 5*(np.arange(10, 32)-20))
        np.testing.assert_allclose(xy[:, 0], true_u, atol=1.)
        # Ends that do not meet (30 px apart at any time) stay separate: no jump is drawn.
        self.assertIsNone(contact(inc, out + [0, 30, 0, 0]))
        self.assertEqual(len(_join([inc, out + [0, 30, 0, 0]], 1.)), 2)
        # Too long a gap.
        self.assertIsNone(contact(inc, out + [10, 0, 0, 0]))

    def test_brief_run_beyond_the_sidelines(self):
        # Our ball (centre) and a brief and a long run in a "side" region (u > 1500).
        f = np.arange(60)
        ours = np.column_stack((f[:20], 800 + 5*f[:20], 300 + 3*f[:20], .99*np.ones(20)))
        brief = np.column_stack((f[30:40], 1600 + 9*np.arange(10), 160 + 4*np.arange(10), .95*np.ones(10)))
        long = np.column_stack((f[40:60], 1600 + 9*np.arange(20), 600 - 4*np.arange(20), .95*np.ones(20)))
        side = lambda uv: uv[:, 0] > 1500
        rows = np.vstack((ours, brief, long))
        out = image_samples(rows, f, side=side, fps=FPS)
        self.assertTrue(np.isnan(out["u"][30:37]).all())   # 37..39: hold of the long run
        self.assertTrue(np.isfinite(out["u"][42:58]).all())
        self.assertTrue(np.isfinite(out["u"][2:18]).all())
        out = image_samples(rows, f, fps=FPS)
        self.assertTrue(np.isfinite(out["u"][32:38]).all())

    def test_no_marker_outside_the_image(self):
        f = np.arange(20)
        run = np.column_stack((f, 500 + f*2, 60 - f*6, .98*np.ones_like(f)))
        out = image_samples(run, f, size=(1920, 1080), fps=FPS)
        self.assertTrue(np.isfinite(out["v"][:10]).all())
        self.assertTrue(np.isnan(out["v"][f > 10]).all())

    def test_no_support(self):
        f = np.arange(30)
        for rows in [np.empty((0,4)), np.array([[0,10,20,1.]]),
                     np.column_stack((f, 50+f, 100+f, .1*np.ones_like(f)))]:
            out = image_samples(rows, f, fps=FPS)
            self.assertTrue(np.isnan(out["u"]).all())


if __name__ == "__main__":
    unittest.main()
