"""Synthetic timing errors and motion peaks for proxy alignment."""
from pathlib import Path
from unittest.mock import patch

import numpy as np

import _lib  # noqa: F401  (puts pipeline/ on sys.path)
import ball_sync as sync


def test_phases():
    scores = np.zeros((14, 5))
    scores[:6, 2] = 1.
    scores[7:, 3] = 1.
    scores[2] = [0, 0, 0, 1, 0]
    offsets = sync.phases(scores)
    assert not offsets[:6].any()  # isolated distraction
    assert (offsets[7:] == 1).all()  # sustained phase shift


def test_align():
    src = dict(width=1920, height=1080, fps=50)
    proxy = dict(width=1280, height=720, fps=25)
    video = dict(source=src, proxy=proxy)
    n = np.arange(20)
    sm = dict(t=n/50, u=30.*n, v=np.full(len(n), 300.),
              image_run=n//10, image_conf=n/20., x=n)
    peaks = np.array([[i, 40*i+20, 200, 120] for i in range(10)])
    with patch.object(sync.config, "load", return_value=dict(video=video)), \
         patch.object(sync.config, "media", return_value=dict(p720=Path(__file__))), \
         patch.object(sync, "_peaks", return_value=peaks):
        sync.align("test", sm, dict(fps=50))
    assert np.array_equal(sm["u"][::2], 30*(n[::2]+1))
    assert np.array_equal(sm["image_conf"][::2], (n[::2]+1)/20)
    assert np.array_equal(sm["x"], n)


if __name__ == "__main__":
    test_phases()
    test_align()
    print("ok: test_ball_sync")
