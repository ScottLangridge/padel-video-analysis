"""Structure of the ball code: pipeline/ never imports tools/, the tracker parameters are one
read-only mapping with each key once, and the burned-in masks cut the boxes they describe."""
import ast
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import ball_params  # noqa: E402
from ball_camera import apply_masks  # noqa: E402


class Layout(unittest.TestCase):
    def test_pipeline_never_imports_tools(self):
        for f in sorted((ROOT / "pipeline").glob("*.py")):
            for node in ast.walk(ast.parse(f.read_text(), str(f))):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                         [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                for n in names:
                    self.assertFalse(n == "tools" or n.startswith("tools."), f"{f.name} imports {n}")

    def test_params_each_key_once_and_read_only(self):
        groups = [ball_params._DETECT, ball_params._SEED, ball_params._VERIFIER, ball_params._RALLY,
                  ball_params._EXPORT]
        self.assertEqual(sum(len(g) for g in groups), len(ball_params.P))
        with self.assertRaises(TypeError):
            ball_params.P["grid"] = 8


class Masks(unittest.TestCase):
    def test_boxes_as_fractions(self):
        h, w = 100, 200
        m = apply_masks(np.ones((h, w), np.uint8), [(0, 0.86, 0.14, 1), (0.875, 0, 1, 0.085)])
        ref = np.ones((h, w), np.uint8)
        ref[int(h * 0.86):, :int(w * 0.14)] = 0
        ref[:int(h * 0.085), int(w * 0.875):] = 0
        np.testing.assert_array_equal(m, ref)
        self.assertTrue(apply_masks(np.ones((4, 4), bool), []).all())


if __name__ == "__main__":
    unittest.main()
