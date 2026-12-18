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
        assert sync.align("test", sm, dict(fps=50)) is None      # synced
    assert np.array_equal(sm["u"][::2], 30*(n[::2]+1))
    assert np.array_equal(sm["image_conf"][::2], (n[::2]+1)/20)
    assert np.array_equal(sm["x"], n)


def test_align_skip_reasons():
    """B-12: every skip says why, and export reports the count per reason (loud for match-wide ones)."""
    import io
    from collections import Counter
    import ball_export
    src = dict(width=1920, height=1080, fps=50)
    proxy = dict(width=1280, height=720, fps=25)
    n = np.arange(20)

    def sm():
        return dict(t=n/50, u=30.*n, v=np.full(len(n), 300.), image_run=n//10, image_conf=n/20.)

    here, nowhere = Path(__file__), Path(__file__).with_suffix(".missing")
    cases = [(dict(source=src), here, sm(), 50, None, sync.SKIP_NO_PROXY_CONFIG),
             (dict(source=src, proxy=proxy), nowhere, sm(), 50, None, sync.SKIP_NO_PROXY_FILE),
             (dict(source=src, proxy=proxy), here, {k: v[:4] for k, v in sm().items()}, 50, None, sync.SKIP_SHORT),
             (dict(source=src, proxy=proxy), here, sm(), 60, None, sync.SKIP_FPS),
             (dict(source=src, proxy=proxy), here, sm(), 50, None, sync.SKIP_NO_PEAKS)]
    for video, p720, s, fps, peaks, why in cases:
        before = {k: v.copy() for k, v in s.items()}
        with patch.object(sync.config, "load", return_value=dict(video=video)), \
             patch.object(sync.config, "media", return_value=dict(p720=p720)), \
             patch.object(sync, "_peaks", return_value=peaks):
            assert sync.align("test", s, dict(fps=fps)) == why
        assert all(np.array_equal(s[k], before[k]) for k in s)      # left as it was
    out = io.StringIO()
    ball_export.report_overlay_skips(Counter({sync.SKIP_NO_PROXY_FILE: 3, sync.SKIP_SHORT: 1}), 5, out=out)
    lines = out.getvalue().splitlines()
    assert lines == [f"[ball] WARNING: proxy sync skipped for 3 of 5 rallies: {sync.SKIP_NO_PROXY_FILE}",
                     f"[ball] proxy sync skipped for 1 of 5 rallies: {sync.SKIP_SHORT}"], lines


if __name__ == "__main__":
    test_phases()
    test_align()
    test_align_skip_reasons()
    print("ok: test_ball_sync")
