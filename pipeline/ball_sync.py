"""Synchronise a source-rate image track with the actual browser proxy pictures.

An accurate seek plus CFR conversion may duplicate/drop a frame. At smash
speeds a single 20 ms error matters. Compare a few possible phases using
positive temporal contrast at the predicted ball centre. Then centre motion-blurred streaks
using peaks in a narrow ellipse along the trajectory.
"""
import os
from pathlib import Path

import cv2
import numpy as np

import config
from ball_cache import BallCache


def phases(scores, penalty=.65):
    """Best sequence of offsets, with a cost for changes of phase."""
    n = scores.shape[1]
    distance = np.abs(np.arange(n) - np.arange(n)[:, None])
    value = -.35 * distance[n // 2]
    back = []
    for row in scores:
        options = value[:, None] - penalty * distance
        back.append(options.argmax(axis=0))
        value = row + options.max(axis=0)
    state = value.argmax()
    out = []
    for prev in reversed(back):
        out.append(state - n // 2)
        state = prev[state]
    return np.array(out[::-1], dtype=int)


def _peaks(match, path, first, count, size):
    """Cache moving local maxima independent of the current trajectory."""
    cache = Path(BallCache(match).proxy_dir)
    name = cache / f"{first}_{count}_{path.stat().st_mtime_ns}.npy"
    if name.exists():
        return np.load(name)
    cap = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 2])
    peaks = []
    try:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(first))
        a = b = None
        for i in range(count):
            ok, frame = cap.read()
            if not ok or list(frame.shape[1::-1]) != size:
                return None
            c = cv2.extractChannel(frame, 1)
            if a is not None:
                d = cv2.blur(cv2.subtract(b, cv2.max(a, c)), (3, 3))
                mask = cv2.bitwise_and(cv2.compare(d, 18, cv2.CMP_GT),
                                       cv2.compare(d, cv2.dilate(d, None), cv2.CMP_EQ))
                points = cv2.findNonZero(mask)
                if points is not None:
                    x, y = points.reshape(-1, 2).T
                    peaks.append(np.column_stack((np.full(len(x), i-1), x, y, d[y, x])))
            a, b = b, c
    finally:
        cap.release()
    if not peaks:
        return None
    arr = np.concatenate(peaks).astype(np.int32)
    cache.mkdir(parents=True, exist_ok=True)
    tmp = name.with_suffix(f".{os.getpid()}.npy")
    np.save(tmp, arr)
    tmp.replace(name)
    return arr


def _evidence(peaks, xy):
    frame, x, y, contrast = peaks.T
    scores = np.zeros(xy.shape[:2])
    for j in range(xy.shape[1]):
        dx, dy = xy[frame, j].T - [x, y]
        weight = np.minimum(contrast/75., 1.) / (1 + (dx*dx + dy*dy)/12.)
        np.maximum.at(scores[:, j], frame, np.nan_to_num(weight))
    return scores


def _centre(peaks, xy):
    """Centroid of peaks along a blurred streak, in proxy pixels.

    A fast ball may be several diameters long. Permit correction along
    motion, with much less freedom across it to avoid court lines.
    """
    t, x, y, contrast = peaks.T
    velocity = (xy[np.minimum(t+1, len(xy)-1)] - xy[np.maximum(t-1, 0)]) / 2
    speed = np.linalg.norm(velocity, axis=1)
    direction = velocity / np.maximum(speed[:, None], .01)
    delta = np.column_stack((x, y)) - xy[t]
    along = np.sum(delta * direction, axis=1)
    across = np.sum(delta**2, axis=1) - along**2
    distance = across / 16 + (along / np.clip(speed * .35, 4, 25))**2
    use = (distance < 1.5) & (contrast >= 30)
    weight = contrast[use] * np.exp(-distance[use] / 2)
    total = np.bincount(t[use], weight, minlength=len(xy))
    for j in range(2):
        shift = np.bincount(t[use], weight * delta[use, j], minlength=len(xy))
        xy[:, j] += shift / np.maximum(1, total)
    return xy


# Why align() did not sync a window. The first three mean the whole ball.json is unsynced (export
# warns loudly); the last two are per window and expected now and then.
SKIP_NO_PROXY_CONFIG = "no video.proxy in match_config"
SKIP_NO_PROXY_FILE = "720p proxy file missing"
SKIP_FPS = "source fps is not twice the proxy fps"
SKIP_SHORT = "fewer than 5 samples"
SKIP_NO_PEAKS = "no motion peaks in the proxy (or a frame-size mismatch)"
MATCH_WIDE_SKIPS = (SKIP_NO_PROXY_CONFIG, SKIP_NO_PROXY_FILE, SKIP_FPS)


def align(match, sm, rec):
    """Shift and centre the image columns of sm (u, v, image_conf, image_run) onto the 720p proxy's
    pictures. Returns None when synced, else the reason it was skipped (a SKIP_* string; sm is
    then left as it was)."""
    video = config.load(match).get("video", {})
    proxy = config.media(match)["p720"]
    if not video.get("proxy"):
        return SKIP_NO_PROXY_CONFIG
    if not proxy.is_file():
        return SKIP_NO_PROXY_FILE
    if len(sm["t"]) < 5:
        return SKIP_SHORT
    src, dst = video["source"], video["proxy"]
    fps, rate = rec["fps"], dst["fps"]
    if fps != 2 * rate:
        return SKIP_FPS
    size = [dst[k] for k in ("width", "height")]
    scale = size / np.array([src[k] for k in ("width", "height")])
    times = sm["t"]
    ix = np.flatnonzero(np.rint(times * fps).astype(int) % 2 == 0)
    xy = np.column_stack((sm["u"], sm["v"])) * scale
    candidates = (ix[:, None] + np.arange(-2, 3)).clip(0, len(times)-1)
    peaks = _peaks(match, proxy, round(times[ix[0]]*rate), len(ix), size)
    if peaks is None:
        return SKIP_NO_PEAKS
    scores = _evidence(peaks, xy[candidates])
    shift = phases(scores)
    pick = np.arange(len(times)) + np.interp(np.arange(len(times)), ix, shift).round().astype(int)
    for k in ("u", "v", "image_conf", "image_run"):
        sm[k][:] = sm[k][pick.clip(0, len(times)-1)]

    centred = _centre(peaks, np.column_stack((sm["u"][ix], sm["v"][ix])) * scale)
    sm["u"][ix], sm["v"][ix] = (centred / scale).T
    return None
