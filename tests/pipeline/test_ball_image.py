"""Local image-space tracking and interpolation on synthetic observations."""
import sys
import unittest
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pipeline"))
import ball
from ball_image import image_samples, _interpolate


class BallImage(unittest.TestCase):
    def test_short_occlusion_and_distractors(self):
        f = np.arange(30)
        true = np.column_stack((f, 80 + f*7, 66 + f*3, .95 * np.ones_like(f)))
        candidates = np.vstack((np.delete(true, [8, 9, 10], axis=0),
                                [8, 800, 400, .999], [12, 320, 700, .999]))
        out = image_samples(candidates[::-1], f)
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
        out = image_samples(np.vstack((run, run+[50, 800, 0, 0])), np.arange(70))
        self.assertTrue(np.isnan(out["u"][24:46]).all())
        self.assertNotEqual(out["image_run"][12], out["image_run"][56])

    def test_export_with_and_without_verifier(self):
        frames = np.arange(20)
        sm = dict(t=frames/50, x=frames*.1, conf=frames/20, flight=frames*0,
                  u=frames*3, v=frames*2)
        rec = dict(fps=50, t0=0, t1=.4)
        cam = SimpleNamespace(size=(1920, 1080))
        tag = ball.window_tag(0, .4)
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(ball, "_paths", return_value={"ball": temp}), \
             patch("ball_sync.align") as align:
            for subdir in ("cands", "verif"):
                (Path(temp) / subdir).mkdir()
            rows = np.column_stack((frames, frames*7+50, frames*5))
            np.savez(Path(temp) / "cands" / f"cands_{tag}.npz", cands=rows)
            ball.overlay_samples("fixture", rec, cam, sm)
            np.testing.assert_equal(sm["u"], frames*3)
            align.assert_not_called()
            np.save(Path(temp) / "verif" / f"verif_{tag}.npy", np.ones_like(frames))
            ball.overlay_samples("fixture", rec, cam, sm)
            align.assert_called_once()
            np.testing.assert_allclose(sm["u"], rows[:,1])
            np.testing.assert_equal(sm["x"], frames*.1)
            np.testing.assert_equal(sm["conf"], frames/20)

    def test_no_support(self):
        f = np.arange(30)
        for rows in [np.empty((0,4)), np.array([[0,10,20,1.]]),
                     np.column_stack((f, 50+f, 100+f, .1*np.ones_like(f)))]:
            out = image_samples(rows, f)
            self.assertTrue(np.isnan(out["u"]).all())


if __name__ == "__main__":
    unittest.main()
