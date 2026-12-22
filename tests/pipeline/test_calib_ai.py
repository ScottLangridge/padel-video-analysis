"""The AI calibration first pass without Claude: the answer checks (calib_ai_answer.py), the
proposal / confirmed status (calib_setup.py guides refuses an unconfirmed proposal), the CLI
wrapper's parsing (claude_cli.py), and calib_ai.propose end to end on a drawn court with a stub
in place of the Claude call.

Run: .venv/bin/python tests/pipeline/test_calib_ai.py
"""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from _lib import ROOT, TEMP_PREFIX
import calib_ai  # noqa: E402
import calib_ai_answer as A  # noqa: E402
import calib_setup as CS  # noqa: E402
import claude_cli  # noqa: E402

SIZE = (1920, 1080)
# a plausible court -> px homography (court metres -> raw px), from four made-up correspondences
H = cv2.getPerspectiveTransform(np.float32([[-5, 10], [5, 10], [-5, -6.95], [5, -6.95]]),
                                np.float32([[780, 260], [1120, 262], [300, 750], [1600, 752]])).astype(float)


def px(name, h=H):
    q = h @ np.array(CS.LANDMARKS[name][0] + [1.0])
    return [round(float(q[0] / q[2]), 1), round(float(q[1] / q[2]), 1)]


def answer(names, **over):
    items = [{"name": n, "visible": True, "u": px(n)[0], "v": px(n)[1], "confidence": "high"} for n in names]
    for n, patch in over.items():
        items = [{**it, **patch} if it["name"] == n else it for it in items]
    return {"landmarks": items, "notes": ""}


class ParseAnswer(unittest.TestCase):
    def test_vocabulary(self):
        self.assertNotIn("near_left_corner", A.AI_LANDMARKS)
        self.assertNotIn("near_right_corner", A.AI_LANDMARKS)
        self.assertEqual(len(A.AI_LANDMARKS), 10)
        enum = A.ANSWER_SCHEMA["properties"]["landmarks"]["items"]["properties"]["name"]["enum"]
        self.assertEqual(enum, A.AI_LANDMARKS)
        self.assertEqual(set(A.LOOKS), set(A.AI_LANDMARKS))
        self.assertIn("NEAR corners", A.prompt_text(*SIZE))

    def test_keeps_and_drops(self):
        ans = answer(A.AI_LANDMARKS)
        ans["landmarks"] += [
            {"name": "near_left_corner", "visible": True, "u": 10, "v": 1000, "confidence": "low"},
            {"name": "somewhere", "visible": True, "u": 10, "v": 10, "confidence": "high"},
            "junk", {"visible": True}]
        item = {it["name"]: it for it in ans["landmarks"] if isinstance(it, dict) and "name" in it}
        item["far_left_corner"].update(visible=False)                   # hidden
        item["far_right_corner"].update(u=2500.0)                       # outside the frame
        item["far_service_left"].update(u=float("nan"))                 # not a number
        item["far_T"].update(v=True)                                    # a bool is not a number
        pts, conf, dropped = A.parse_answer(ans, SIZE)
        self.assertEqual(set(pts), set(A.AI_LANDMARKS) - {"far_left_corner", "far_right_corner", "far_service_left",
                                                          "far_T"})
        self.assertEqual(set(dropped), {"far_left_corner", "far_right_corner", "far_service_left", "far_T",
                                        "near_left_corner", "somewhere"})
        self.assertIn("near corner", dropped["near_left_corner"])
        self.assertEqual(conf["near_T"], "high")

    def test_duplicates_keep_the_more_confident(self):
        ans = answer(["far_T", "near_T"])
        ans["landmarks"].insert(0, {"name": "far_T", "visible": True, "u": 1.0, "v": 2.0, "confidence": "low"})
        pts, conf, _ = A.parse_answer(ans, SIZE)
        self.assertEqual(pts["far_T"], px("far_T"))
        self.assertEqual(conf["far_T"], "high")
        ans["landmarks"].append({"name": "near_T", "visible": True, "u": 5.0, "v": 5.0, "confidence": "medium"})
        self.assertEqual(A.parse_answer(ans, SIZE)[0]["near_T"], px("near_T"))
        # a hidden duplicate does not undo a visible one
        ans["landmarks"].append({"name": "near_T", "visible": False, "u": 0, "v": 0, "confidence": "high"})
        pts, _, dropped = A.parse_answer(ans, SIZE)
        self.assertIn("near_T", pts)
        self.assertNotIn("near_T", dropped)

    def test_bad_shape(self):
        for bad in (None, [], {"notes": ""}, {"landmarks": "x"}):
            with self.assertRaises(A.AnswerError):
                A.parse_answer(bad, SIZE)


class Outliers(unittest.TestCase):
    def test_drops_the_misplaced_point(self):
        pts = {k: px(k) for k in A.AI_LANDMARKS}
        pts["net_post_right_base"] = [pts["net_post_right_base"][0] + 40, pts["net_post_right_base"][1]]
        kept, dropped, resid = A.drop_outliers(pts)
        self.assertEqual(list(dropped), ["net_post_right_base"])
        self.assertEqual(len(kept), 9)
        self.assertLess(max(v for k, v in resid.items() if k in kept), 1.0)
        self.assertGreater(resid["net_post_right_base"], 35)

    def test_small_noise_kept(self):
        rng = np.random.default_rng(1)
        pts = {k: list(np.add(px(k), rng.uniform(-2, 2, 2))) for k in A.AI_LANDMARKS}
        kept, dropped, _ = A.drop_outliers(pts)
        self.assertEqual(dropped, {})
        self.assertEqual(len(kept), 10)

    def test_too_few_to_check(self):
        names = ["far_left_corner", "far_right_corner", "near_service_left", "near_service_right", "far_T"]
        pts = {k: px(k) for k in names}
        pts["far_T"] = [pts["far_T"][0] + 60, pts["far_T"][1]]
        self.assertEqual(A.drop_outliers(pts)[1], {})                  # 5 < MIN_FOR_OUTLIERS: nothing to vote with

    def test_unusable(self):
        with self.assertRaises(A.AnswerError):
            A.drop_outliers({k: px(k) for k in ["far_left_corner", "far_T", "far_right_corner"]})
        with self.assertRaises(A.AnswerError):                         # all four on the left side line
            A.drop_outliers({k: px(k) for k in ["far_left_corner", "far_service_left", "net_post_left_base",
                                                "near_service_left"]})


class Status(unittest.TestCase):
    def setUp(self):
        self.m = f"{TEMP_PREFIX}calibai-{os.getpid()}"
        self.data, self.work = ROOT / "data" / self.m, ROOT / "work" / self.m
        self.data.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.data, ignore_errors=True)
        shutil.rmtree(self.work, ignore_errors=True)

    def test_proposal_doc(self):
        doc = A.proposal_doc(SIZE, {"far_T": [1, 2]}, {"score": {"ok": True}})
        self.assertEqual(doc["status"], CS.PROPOSED)
        self.assertEqual(doc["image_size"], [1920, 1080])
        self.assertEqual(doc["points"], {"far_T": [1, 2]})

    def test_guides_refuse_a_proposal(self):
        (self.data / "calibration_points.json").write_text(json.dumps(A.proposal_doc(SIZE, {}, {})))
        with self.assertRaises(SystemExit) as e:
            CS.guides_from_points(self.m)
        self.assertIn("not confirmed", str(e.exception))

    def test_existing_status(self):
        p = self.data / "calibration_points.json"
        self.assertIsNone(calib_ai.existing_status(self.m))
        p.write_text(json.dumps({"image_size": [1920, 1080], "points": {}}))
        self.assertEqual(calib_ai.existing_status(self.m), CS.CONFIRMED)   # older files: clicked by a person
        p.write_text(json.dumps({"image_size": [1920, 1080], "points": {}, "status": "proposed"}))
        self.assertEqual(calib_ai.existing_status(self.m), CS.PROPOSED)

    def draw_court(self):
        """A player-free 'background': navy walls, blue floor, white service and centre lines, dark net."""
        img = np.full((SIZE[1], SIZE[0], 3), (60, 30, 20), np.uint8)
        P = lambda x, y: np.array(px_xy(x, y)).round().astype(np.int32)      # noqa: E731
        px_xy = lambda x, y: (lambda q: (q[0] / q[2], q[1] / q[2]))(H @ np.array([x, y, 1.0]))  # noqa: E731
        floor = np.array([P(-5, 10), P(5, 10), P(5, -9), P(-5, -9)])
        cv2.fillPoly(img, [floor], (200, 120, 40))
        for a, b in (((-5, 6.95), (5, 6.95)), ((-5, -6.95), (5, -6.95)), ((0, -6.95), (0, 6.95))):
            cv2.line(img, tuple(P(*a)), tuple(P(*b)), (255, 255, 255), 4, cv2.LINE_AA)
        cv2.line(img, tuple(P(-5, 0)), tuple(P(5, 0)), (20, 20, 20), 3, cv2.LINE_AA)
        return img

    def test_propose_with_a_stub(self):
        (self.data / "match_config.json").write_text(json.dumps({"match_id": self.m, "video": {"source": {
            "path": "assets/none.mp4", "duration": 600.0, "width": 1920, "height": 1080}}}))
        (self.work / "calib").mkdir(parents=True)
        cv2.imwrite(str(self.work / "calib" / "background.jpg"), self.draw_court())
        calls = []

        def stub(blocks, schema, model):
            calls.append((blocks, schema, model))
            ans = answer(A.AI_LANDMARKS)
            ans["landmarks"].append({"name": "near_right_corner", "visible": True, "u": 1900, "v": 1070,
                                     "confidence": "low"})
            return ans, {"model": "stub", "input_tokens": 1}

        doc = calib_ai.propose(self.m, prior="none", drift=False, ask=stub)
        self.assertEqual(len(calls), 1)
        blocks, schema, _ = calls[0]
        self.assertIs(schema, A.ANSWER_SCHEMA)
        self.assertEqual(sum("jpeg" in b for b in blocks), 1 + calib_ai.TILES[0] * calib_ai.TILES[1])
        saved = json.loads((self.data / "calibration_points.json").read_text())
        self.assertEqual(saved, json.loads(json.dumps(doc)))
        self.assertEqual(saved["status"], CS.PROPOSED)
        self.assertEqual(saved["source"], "pipeline/calib_ai.py")
        self.assertNotIn("near_right_corner", saved["points"])
        self.assertIn("near_right_corner", saved["ai"]["dropped"])
        self.assertGreaterEqual(len(saved["points"]), 4)
        self.assertIn("ok", saved["ai"]["score"])
        for k, p in saved["points"].items():                             # snapped or not: near the drawn court
            self.assertLess(np.hypot(p[0] - px(k)[0], p[1] - px(k)[1]), calib_ai.SNAP_MAX_PX + 3, k)
        # the same inputs again: the cached answer, no second call
        calib_ai.propose(self.m, prior="none", drift=False, ask=stub)
        self.assertEqual(len(calls), 1)
        # a confirmed file is never replaced without --force
        saved["status"] = CS.CONFIRMED
        (self.data / "calibration_points.json").write_text(json.dumps(saved))
        with self.assertRaises(SystemExit):
            calib_ai.propose(self.m, prior="none", drift=False, ask=stub)
        self.assertEqual(json.loads((self.data / "calibration_points.json").read_text())["status"], CS.CONFIRMED)

    def test_confirmed_during_the_call_is_kept(self):
        """Check-then-write: a person confirms points while Claude answers; the proposal must not replace them."""
        (self.data / "match_config.json").write_text(json.dumps({"match_id": self.m, "video": {"source": {
            "path": "assets/none.mp4", "duration": 600.0, "width": 1920, "height": 1080}}}))
        (self.work / "calib").mkdir(parents=True)
        cv2.imwrite(str(self.work / "calib" / "background.jpg"), self.draw_court())
        mine = {"image_size": list(SIZE), "points": {"far_T": px("far_T")}, "status": CS.CONFIRMED}

        def stub(blocks, schema, model):
            (self.data / "calibration_points.json").write_text(json.dumps(mine))     # the web's Confirm points
            return answer(A.AI_LANDMARKS), {"model": "stub", "input_tokens": 1}

        with self.assertRaises(SystemExit):
            calib_ai.propose(self.m, prior="none", drift=False, ask=stub)
        self.assertEqual(json.loads((self.data / "calibration_points.json").read_text()), mine)
        self.assertEqual(len(list(calib_ai.ai_dir(self.m).glob("answer_*.json"))), 1, "the paid answer stays cached")


class ClaudeCli(unittest.TestCase):
    def test_result_of(self):
        ok = {"type": "result", "subtype": "success", "is_error": False, "structured_output": {"a": 1}}
        out = "\n".join([json.dumps({"type": "system"}), "not json", json.dumps(ok)])
        self.assertEqual(claude_cli.result_of(out)["structured_output"], {"a": 1})
        for bad in ("", json.dumps({**ok, "is_error": True}), json.dumps({**ok, "subtype": "error_max_turns"}),
                    json.dumps({**ok, "structured_output": None})):
            with self.assertRaises(claude_cli.ClaudeError):
                claude_cli.result_of(bad)

    def test_user_message(self):
        msg = claude_cli.user_message([{"text": "hi"}, {"jpeg": b"\xff\xd8x"}])
        c = msg["message"]["content"]
        self.assertEqual(msg["type"], "user")
        self.assertEqual(c[0], {"type": "text", "text": "hi"})
        self.assertEqual(c[1]["source"]["media_type"], "image/jpeg")
        self.assertEqual(c[1]["source"]["data"], "/9h4")

    def test_seed_credential(self):
        with tempfile.TemporaryDirectory() as d:
            seed, cfg = Path(d) / "seed.json", Path(d) / "cfg"
            seed.write_text('{"t": 1}')
            old = {k: os.environ.get(k) for k in ("PADEL_CLAUDE_SEED", "CLAUDE_CONFIG_DIR")}
            try:
                os.environ.pop("PADEL_CLAUDE_SEED", None)
                self.assertIsNone(claude_cli.seed_credential())                # on the host: nothing to do
                os.environ.update(PADEL_CLAUDE_SEED=str(seed), CLAUDE_CONFIG_DIR=str(cfg))
                self.assertIn("seeded", claude_cli.seed_credential())
                self.assertEqual((cfg / ".credentials.json").read_text(), '{"t": 1}')
                self.assertEqual((cfg / ".credentials.json").stat().st_mode & 0o777, 0o600)
                # with expiresAt: the container's refreshed (newer) copy is kept, a newer host copy wins
                cred = lambda t: json.dumps({"claudeAiOauth": {"accessToken": f"a{t}", "expiresAt": t}})  # noqa: E731
                seed.write_text(cred(100))
                self.assertIn("seeded", claude_cli.seed_credential())             # private copy had no expiresAt
                (cfg / ".credentials.json").write_text(cred(200))                  # the container CLI refreshed
                self.assertIn("kept", claude_cli.seed_credential())
                self.assertEqual(claude_cli.expires_at(cfg / ".credentials.json"), 200)
                seed.write_text(cred(300))                                         # the host refreshed later
                self.assertIn("seeded", claude_cli.seed_credential())
                self.assertEqual(claude_cli.expires_at(cfg / ".credentials.json"), 300)
            finally:
                for k, v in old.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


if __name__ == "__main__":
    unittest.main()
