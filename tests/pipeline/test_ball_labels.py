"""ball_labels.merge_labels on synthetic fixtures: single labels, double-label agreement and
disagreement, unlisted -> refined / unlabelled, the zoom pass over "none", the newest-file rule
and invalid proposals; proposals and the refine / zoom sheets on synthetic frames.

Run: .venv/bin/python tests/pipeline/test_ball_labels.py
"""
import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import ball_labels as B  # noqa: E402

IDS = ["tu0000", "tu0001", "tu0002", "tu0003", "tu0004", "te0005", "te0006"]
INFO = {"seed": 7, "split": {"R1": "tune", "R2": "test"},
        "samples": [{"id": i, "split": "tune" if i.startswith("tu") else "test",
                     "rally": "R1" if i.startswith("tu") else "R2", "phase": "match",
                     "k": 100 + n, "t": round((100 + n) / 25, 2)} for n, i in enumerate(IDS)]}
PROPS = {i: [[100., 200., 9., "m"], [104., 200., 8., "m"], [300., 50., 5., "y"]] for i in IDS}


def ans(i, answer, proposal=None, approx=None, conf="high"):
    return {"id": i, "answer": answer, "proposal": proposal, "approx": approx, "confidence": conf, "note": ""}


def run(answers, refines=()):
    out = B.merge_labels(INFO, PROPS, answers, list(refines))
    return out, {s["id"]: s for s in out["samples"]}


class Merge(unittest.TestCase):
    def test_single_labels(self):
        out, s = run([("a1.json", [ans("tu0000", "proposal", 3), ans("tu0001", "none"),
                                   ans("tu0002", "ambiguous")])])
        self.assertEqual(s["tu0000"]["status"], "ball")
        self.assertEqual((s["tu0000"]["u"], s["tu0000"]["v"]), (450., 75.))   # proxy x 1.5
        self.assertEqual(s["tu0000"]["how"], "proposal")
        self.assertEqual(s["tu0001"]["status"], "none")
        self.assertNotIn("u", s["tu0001"])
        self.assertEqual(s["tu0002"]["status"], "ambiguous")
        self.assertEqual(s["tu0003"]["status"], "unlabelled")
        self.assertEqual(s["tu0000"]["labels"], ["a1:p3"])
        self.assertEqual(out["seed"], 7)
        self.assertEqual(out["split"], INFO["split"])
        self.assertEqual(out["agreement"]["double_labelled"], 0)

    def test_agreement(self):
        # proposals 1 and 2 are 4 px apart (agree, mean position); both none agree
        out, s = run([("a1.json", [ans("tu0000", "proposal", 1), ans("tu0001", "none"), ans("tu0002", "ambiguous")]),
                      ("b1.json", [ans("tu0000", "proposal", 2), ans("tu0001", "none", conf="low"),
                                   ans("tu0002", "ambiguous")])])
        self.assertEqual(s["tu0000"]["status"], "ball")
        self.assertEqual((s["tu0000"]["u"], s["tu0000"]["v"]), (153., 300.))
        self.assertEqual(s["tu0001"]["status"], "none")
        self.assertEqual(s["tu0001"]["labels"], ["a1:none", "b1:none/low"])
        a = out["agreement"]
        self.assertEqual(s["tu0002"]["status"], "ambiguous")
        self.assertEqual((a["double_labelled"], a["agreed"], a["disagreed"]), (3, 3, 0))

    def test_disagreement(self):
        out, s = run([("a1.json", [ans("tu0000", "proposal", 1), ans("tu0001", "proposal", 1),
                                   ans("tu0002", "proposal", 1)]),
                      ("b1.json", [ans("tu0000", "proposal", 3), ans("tu0001", "none"),
                                   ans("tu0002", "ambiguous")])])
        for i in ("tu0000", "tu0001", "tu0002"):
            self.assertEqual(s[i]["status"], "ambiguous")
            self.assertNotIn("u", s[i])
        a = out["agreement"]
        self.assertEqual((a["double_labelled"], a["agreed"], a["disagreed"]), (3, 0, 3))
        self.assertEqual(a["disagreed_ids"], {"tu0000": "position", "tu0001": "presence", "tu0002": "ambiguous"})

    def test_unlisted_refined_or_unlabelled(self):
        answers = [("a1.json", [ans("tu0000", "unlisted", approx=[50, 60]),
                                ans("tu0001", "unlisted", approx=[50, 60]),
                                ans("tu0002", "unlisted", approx=[50, 60])])]
        refines = [("refine_r1.json", [{"id": "tu0000", "answer": "point", "xy": [52, 61], "note": ""},
                                       {"id": "tu0001", "answer": "none", "xy": None, "note": ""}])]
        out, s = run(answers, refines)
        self.assertEqual(s["tu0000"]["status"], "ball")
        self.assertEqual(s["tu0000"]["how"], "refined")
        self.assertEqual((s["tu0000"]["u"], s["tu0000"]["v"]), (78., 91.5))
        self.assertEqual(s["tu0000"]["labels"], ["a1:unlisted(50,60)", "refine:point(52.0,61.0)"])
        self.assertEqual(s["tu0001"]["status"], "none")
        self.assertEqual(s["tu0002"]["status"], "unlabelled")
        self.assertIn("unlisted awaiting refinement", B.summary(out))

    def test_unlisted_against_proposal(self):
        # an unrefined rough position waits for refinement; the refined point is then compared
        two = [("a1.json", [ans("tu0000", "unlisted", approx=[110, 210]),
                            ans("tu0001", "unlisted", approx=[110, 210]),
                            ans("tu0002", "unlisted", approx=[110, 210])]),
               ("b1.json", [ans("tu0000", "proposal", 1), ans("tu0001", "proposal", 1),
                            ans("tu0002", "none")])]
        out, s = run(two)
        self.assertEqual(s["tu0000"]["status"], "unlabelled")
        self.assertEqual(out["agreement"]["pending_refinement"], ["tu0000", "tu0001"])
        self.assertEqual(out["agreement"]["disagreed_ids"], {"tu0002": "presence"})
        out, s = run(two, [("refine_r1.json", [{"id": "tu0000", "answer": "point", "xy": [102, 203]},
                                               {"id": "tu0001", "answer": "point", "xy": [120, 200]}])])
        self.assertEqual(s["tu0000"]["status"], "ball")
        self.assertEqual(s["tu0000"]["how"], "refined")
        self.assertEqual((s["tu0000"]["u"], s["tu0000"]["v"]), (151.5, 302.2))
        self.assertEqual(s["tu0001"]["status"], "ambiguous")
        a = out["agreement"]
        self.assertEqual((a["double_labelled"], a["agreed"], a["disagreed"]), (3, 1, 2))

    def test_newest_file_wins_per_labeller(self):
        out, s = run([("a1.json", [ans("tu0000", "none")]),
                      ("a1.rerun.json", [ans("tu0000", "proposal", 1)]),
                      ("b1.json", [ans("tu0000", "proposal", 2)])])
        self.assertEqual(s["tu0000"]["status"], "ball")
        self.assertEqual(s["tu0000"]["labels"], ["a1:p1", "b1:p2"])
        self.assertEqual(out["agreement"]["agreed"], 1)
        # an explicit labeller field overrides the file name
        out, s = run([("x.json", [dict(ans("tu0000", "none"), labeller="a1")]),
                      ("y.json", [dict(ans("tu0000", "proposal", 1), labeller="a1")])])
        self.assertEqual(s["tu0000"]["status"], "ball")
        self.assertEqual(out["agreement"]["double_labelled"], 0)

    def test_zoom_pass_overrides_only_none(self):
        # tu0000-2: every first-pass answer none; tu0003 proposal, tu0004 ambiguous, te0005 split
        answers = [("a1.json", [ans("tu0000", "none"), ans("tu0001", "none"), ans("tu0002", "none"),
                                ans("tu0003", "proposal", 1), ans("tu0004", "ambiguous"),
                                ans("te0005", "none")]),
                   ("b1.json", [ans("tu0000", "none"), ans("te0005", "proposal", 1)])]
        pt = lambda i, xy: {"id": i, "answer": "point", "xy": xy, "note": ""}
        refines = [("refine_zoom1.json", [pt("tu0000", [640, 120]), {"id": "tu0001", "answer": "ambiguous", "xy": None},
                                          {"id": "tu0002", "answer": "none", "xy": None}, pt("tu0003", [640, 120]),
                                          pt("tu0004", [640, 120]), pt("te0005", [640, 120])])]
        out, s = run(answers, refines)
        self.assertEqual(s["tu0000"]["status"], "ball")            # double none -> zoom point
        self.assertEqual(s["tu0000"]["how"], "zoom")
        self.assertEqual((s["tu0000"]["u"], s["tu0000"]["v"]), (960., 180.))
        self.assertEqual(s["tu0000"]["labels"], ["a1:none", "b1:none", "zoom:point(640.0,120.0)"])
        self.assertEqual(s["tu0001"]["status"], "ambiguous")
        self.assertEqual(s["tu0002"]["status"], "none")
        self.assertEqual((s["tu0003"]["status"], s["tu0003"]["how"]), ("ball", "proposal"))
        self.assertEqual((s["tu0003"]["u"], s["tu0003"]["v"]), (150., 300.))
        self.assertEqual(s["tu0004"]["status"], "ambiguous")
        self.assertEqual(s["te0005"]["status"], "ambiguous")      # none vs proposal stays a disagreement
        self.assertEqual(out["agreement"]["agreed"], 1)
        self.assertIn("ball 2 (0 refined, 1 from the zoom pass)", B.summary(out))

    def test_invalid_proposal_ignored(self):
        out, s = run([("a1.json", [ans("tu0000", "proposal", 4), ans("tu0001", "proposal", 0)])])
        self.assertEqual(s["tu0000"]["status"], "unlabelled")
        self.assertEqual(sorted(out["invalid_answers"]), ["tu0000:a1", "tu0001:a1"])

    def test_summary_per_split(self):
        out, _ = run([("a1.json", [ans("te0005", "proposal", 1), ans("tu0000", "none")])])
        text = B.summary(out)
        self.assertIn("tune: 5 samples, ball 0 (0 refined), none 1", text)
        self.assertIn("test: 2 samples, ball 1 (0 refined), none 0", text)


class Proposals(unittest.TestCase):
    @staticmethod
    def frames():
        a = np.zeros((360, 640, 3), np.uint8)
        a[:] = (200, 90, 40)                                      # blue court (BGR)
        b, c = a.copy(), a.copy()
        cv2.line(b, (300, 190), (316, 216), (255, 255, 255), 4)  # a 30 px streak in frame k only
        cv2.circle(b, (100, 100), 5, (255, 255, 255), -1)         # a brighter, rounder blob...
        return a, b, c

    def test_streak_and_body_weight(self):
        a, b, c = self.frames()
        p = B.proposals(a, b, c)
        self.assertLessEqual(len(p), B.SHOW)
        self.assertTrue(any(abs(x - 308) < 3 and abs(y - 203) < 3 for x, y, _, _ in p[:2]))
        body = B.proposals(a, b, c, boxes=[(90, 90, 110, 110)])  # ...inside a player box
        self.assertLess(abs(body[0][0] - 308), 3)
        on = next(q for q in body if abs(q[0] - 100) < 3)
        off = next(q for q in p if abs(q[0] - 100) < 3)
        self.assertAlmostEqual(on[2], B.BODY * off[2], places=6)

    def test_player_boxes_interpolate(self):
        pb = B.PlayerBoxes.__new__(B.PlayerBoxes)
        pb.rate, pb.t0 = 5., 0.
        pb.tracks = [[[0, 30, None], [0, 30, None], [15, 15, None], [30, 30, None]]]
        self.assertEqual(pb.at(0.1), [(10., 10., 20., 30.)])      # halfway, proxy = source / 1.5
        self.assertEqual(pb.at(0.3), [(20., 20., 30., 40.)])       # next sample missing: nearest
        self.assertEqual(pb.at(5.0), [])


class RefineSheet(unittest.TestCase):
    def test_window_and_scale(self):
        f = np.zeros((100, 120, 3), np.uint8)
        f[30, 40] = 255                     # one bright proxy pixel
        img = B.refine_sheet([f, f, f], 40, 30, "x")
        side = 2 * B.RWIN * B.RZOOM
        self.assertEqual(img.shape[1], 44 + 3 * side + 2 * 24 + 10)
        # the bright pixel is the window centre: a RZOOM x RZOOM block at (40, 40) window px
        y, x = 54 + B.RWIN * B.RZOOM, 44 + B.RWIN * B.RZOOM
        self.assertGreater(int(img[y + 2, x + 2].min()), 150)
        self.assertLess(int(img[y + 2, x - 3].max()), 100)
        # near the frame edge the window is padded, not shifted
        B.refine_sheet([f, f, f], 2, 98, "edge")


class ZoomSheet(unittest.TestCase):
    def test_motion_pixel_position_and_size(self):
        a = np.zeros((720, 1280, 3), np.uint8)
        b, c = a.copy(), a.copy()
        b[100, 640] = 255                   # a one-pixel ball in frame k only
        m = B.motion_map(a, b, c)
        self.assertEqual(m[100, 640], 255.)
        self.assertEqual(float(m.sum()), 255.)
        img = B.zoom_sheet([a, b, c], B.FAR, B.FAR_ZOOM, "x")
        x0, y0, x1, y1 = B.FAR
        pw, ph = int(round((x1 - x0) * B.FAR_ZOOM)), int(round((y1 - y0) * B.FAR_ZOOM))
        self.assertLessEqual(img.shape[0] * img.shape[1], 1.15e6)
        # the pixel shows in the motion panel (below the frame panel) where the ticks say
        X = 36 + int((640 - x0 + .5) * B.FAR_ZOOM)
        Y = 34 + ph + 34 + int((100 - y0 + .5) * B.FAR_ZOOM)
        self.assertGreater(int(img[Y - 1:Y + 2, X - 1:X + 2, 2].max()), 150)   # linear x1.5 spreads it
        self.assertLess(int(img[Y + 12, X + 12].max()), 60)
        near = B.zoom_sheet([a, b, c], B.NEAR, B.NEAR_ZOOM, "n")
        self.assertLessEqual(near.shape[0] * near.shape[1], 1.16e6)


if __name__ == "__main__":
    unittest.main()
