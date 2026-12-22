"""pipeline/ball_config.py: the burned-in logo masks and the verifier holdout come from match_config
`ball` only (none by default); court7's old code defaults now live in its config and reproduce the
old masks exactly.

Run: .venv/bin/python tests/pipeline/test_ball_config.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from _lib import REAL_MATCH, ROOT  # noqa: E402  (also puts pipeline/ on sys.path)

sys.path.insert(0, str(ROOT))   # tools/
import ball_config  # noqa: E402
import config  # noqa: E402
from ball_camera import apply_masks  # noqa: E402
from tools.ball import labels  # noqa: E402

# court7's three logo boxes, as the code defaults were until 2026-12-22 (a fixture, not read from data/)
OLD_DEFAULT_MASKS = ((0, 0.86, 0.14, 1), (0.77, 0.925, 1, 1), (0.875, 0, 1, 0.085))


def old_logo_slices(m):
    """The three logo boxes exactly as ball.py search_region / ball_labels.logo_mask cleared them."""
    h, w = m.shape[:2]
    m[int(h * 0.86):, : int(w * 0.14)] = 0
    m[int(h * 0.925):, int(w * 0.77):] = 0
    m[: int(h * 0.085), int(w * 0.875):] = 0
    return m


class Masks(unittest.TestCase):
    def test_boxes_equal_old_slices(self):
        for h, w in [(1080, 1920), (720, 1280), (360, 640), (101, 203)]:
            new = apply_masks(np.full((h, w), 255, np.uint8), OLD_DEFAULT_MASKS)
            old = old_logo_slices(np.full((h, w), 255, np.uint8))
            self.assertTrue(np.array_equal(new, old), (h, w))

    def test_label_proposals_mask_what_they_are_given(self):
        old = old_logo_slices(np.ones((360, 640), np.uint8)).astype(bool)
        self.assertTrue(np.array_equal(labels.logo_mask(360, 640, OLD_DEFAULT_MASKS), old))
        self.assertTrue(labels.logo_mask(360, 640).all(), "no masks by default")

    def test_no_defaults(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "ROOT", Path(d)):
            config.load.cache_clear()
            try:
                (Path(d) / "data" / "newmatch").mkdir(parents=True)
                (Path(d) / "data" / "newmatch" / "match_config.json").write_text(json.dumps({"match_id": "newmatch"}))
                self.assertEqual(ball_config.burned_in_masks("newmatch"), ())
                self.assertEqual(ball_config.verifier_holdout("newmatch"), ())
                self.assertEqual(ball_config.burned_in_masks("no_config"), ())
                (Path(d) / "data" / "other").mkdir()
                (Path(d) / "data" / "other" / "match_config.json").write_text(json.dumps(
                    {"ball": {"burned_in_masks": [[0, 0, 0.5, 0.5]], "verifier_holdout_rallies": ["r001"]}}))
                self.assertEqual(ball_config.burned_in_masks("other"), ((0, 0, 0.5, 0.5),))
                self.assertEqual(ball_config.verifier_holdout("other"), ("r001",))
            finally:
                config.load.cache_clear()

    def test_court7_config_keeps_the_old_defaults(self):
        """Behaviour-preserving for court7: its config holds exactly the old code defaults."""
        if not config.config_path(REAL_MATCH).exists():
            self.skipTest(f"no data/{REAL_MATCH}")
        self.assertEqual(ball_config.burned_in_masks(REAL_MATCH), OLD_DEFAULT_MASKS)
        self.assertEqual(ball_config.verifier_holdout(REAL_MATCH),
                         ("r018", "r019", "r027", "r028", "r031", "r075", "r123", "r162", "r165", "r191"))


class TestSourceFps(unittest.TestCase):
    """The source fps comes from the match (match_config, else ffprobe), never a 50 fps default."""

    def run_with(self, source, probed):
        import ball_cache
        import hits_audit
        cfg = {"video": {"source": source}}
        with mock.patch.object(config, "load", return_value=cfg), \
             mock.patch.object(ball_cache, "find_video", return_value="v.mp4"), \
             mock.patch("media.probe_csv", side_effect=lambda v, entries: [probed[k] for k in entries[7:].split(",")]) \
                as probe:
            return ball_cache.source_fps("m"), hits_audit.source_geometry("m", "v.mp4"), probe.call_count

    def test_from_match_config(self):
        fps, geo, probes = self.run_with({"width": 1280, "height": 720, "fps": 25}, {})
        self.assertEqual((fps, geo, probes), (25.0, (1280, 720, 25.0), 0))

    def test_probed_when_not_configured(self):
        fps, geo, probes = self.run_with({}, {"width": "1280", "height": "720", "r_frame_rate": "30000/1001"})
        self.assertAlmostEqual(fps, 29.97, places=2)
        self.assertEqual(geo[:2], (1280, 720))
        self.assertAlmostEqual(geo[2], 29.97, places=2)
        self.assertEqual(probes, 2)


if __name__ == "__main__":
    unittest.main()
