"""Image-space ball tracking independent of hitter assignments and 3D flight boundaries.

A path is a series of short arcs with occasional abrupt changes of velocity (racket,
glass, floor). Decode across the whole rally so evidence is used on both sides of
an occlusion. There is also a 'lost' state, so tracking can stop and restart without
drawing a trajectory from one unrelated observation to another.
"""

import math

import numpy as np

# Units: positions in 1080p px (`scale` = image height / DECODER_REF_HEIGHT), time in 20 ms steps
# (one TUNED_FPS frame), so velocities are px per 20 ms. The overlay was tuned with these values.
# The video's own fps is always passed in (`fps`: the rally record's, i.e. the source video's);
# TUNED_FPS only converts its frames into the decoder's time unit.
DECODER_REF_HEIGHT = 1080
TUNED_FPS = 50.0          # the decoder's time unit is one frame at this rate (20 ms); not a video fps
VERIFIER_CUT = .44        # observations scoring below this are not used at all
# _decode: path score in heuristic log weights
REWARD_GAIN, REWARD_BIAS = 3.4, 1.65   # an observation adds REWARD_GAIN * score - REWARD_BIAS
RESTART_COST = 4.8        # a new run costs about four strong observations
MAX_GAP = 16              # longest gap (20 ms steps) bridged between two observations of a run
MAX_SPEED = 140           # fastest image motion between two observations (px per 20 ms)
SIGMA0, SIGMA_REL, SIGMA_SPEED = 1.65, .12, .04   # velocity residual sigma = SIGMA0 + (SIGMA_REL + SIGMA_SPEED * speed) * steps
RESIDUAL_WEIGHT, RESIDUAL_CAP = .7, 4.0          # cost of a velocity change: min(CAP, WEIGHT * log1p((residual / sigma)^2))
MIN_SPEED = 1.4           # below this image speed a blob is suppressed as stationary (cost MIN_SPEED - speed)
FAST_SPEED, FAST_SCALE = 45, 20   # above FAST_SPEED: cost (speed - FAST_SPEED) / FAST_SCALE
GAP_COST = .19            # per 20 ms step of gap beyond one frame
KEEP_EDGES = 8            # best incoming edges kept per observation
# image_samples
MIN_RUN_PTP = 20          # a run must move this far (1080p px) ...
STRONG_RUN = .97          # ... or have one observation scoring at least this; else a hand or a shoe
HOLD_CONF = .45           # confidence decay per frame of an extrapolated (held / extended / joined) point
NEAR_DECAY = .8           # interpolated confidence x NEAR_DECAY ** (frames to the nearest observation)
SIDE_RUN = 12             # observations at TUNED_FPS (about 0.25 s): shorter runs can be a neighbouring court's ball
SIDE_X = 20.0             # m: floor projections this far out of the centre line are neighbouring courts


def _decode(rows, scale, fps):
    """Second-order dynamic program, keeping the best path into each directed edge.

    Positions are normalised to 1080p and velocity to pixels per 20 ms. Scores are
    heuristic log weights. A high verifier score alone is insufficient because
    shoes and rackets sometimes score highly for several consecutive frames.
    """
    dt = TUNED_FPS / fps
    nodes = [(int(f), x / scale, y / scale, p) for f, x, y, p in rows.tolist()]
    states = []
    best = (0., None)
    restart = best
    start = 0
    for i, (f, x, y, p) in enumerate(nodes):
        while (f - nodes[start][0]) * dt > MAX_GAP:
            start += 1
        if i and f != nodes[i - 1][0]:
            restart = best
        # A new run costs about four strong observations. The traceback entry
        # records a break so the output does not interpolate over a restart.
        reward = REWARD_GAIN * p - REWARD_BIAS
        incoming = [(restart[0] - RESTART_COST + reward, None, None, 0, (i, True, restart[1]))]
        for j in range(start, i):
            g, u, v, _ = nodes[j]
            gap = (f - g) * dt
            if gap == 0:
                break
            vx, vy = (x-u)/gap, (y-v)/gap
            speed = math.hypot(vx, vy)
            if speed > MAX_SPEED:
                continue
            # Ballistic image motion changes smoothly, even across a skipped
            # frame. Centroid noise dominates slow motion, perspective fast motion.
            top, prev = -math.inf, None
            for score, ax, ay, span, link in states[j]:
                if score <= top:
                    break
                if ax is not None:
                    sigma = SIGMA0 + (SIGMA_REL + SIGMA_SPEED * speed) * (gap + span)
                    residual = math.hypot(vx - ax, vy - ay)
                    score -= min(RESIDUAL_CAP, RESIDUAL_WEIGHT * math.log1p((residual/sigma)**2))
                if score > top:
                    top, prev = score, link
            # Suppress stationary blobs and implausibly fast transitions.
            top += reward - max(0., MIN_SPEED-speed) - max(0., (speed-FAST_SPEED)/FAST_SCALE)
            top -= GAP_COST * max(0., gap-dt)
            if top > incoming[0][0]:
                incoming.append((top, vx, vy, gap, (i, False, prev)))
        incoming.sort(key=lambda edge: -edge[0])
        states.append(incoming[:KEEP_EDGES])
        if incoming[0][0] > best[0]:
            best = incoming[0][0], incoming[0][4]

    link = best[1]
    run = []
    while link:
        i, restart, link = link
        run.append(i)
        if restart:
            yield rows[run[::-1]]
            run = []



def _extend(edge, fps, scale):
    """Up to 60 ms of continuation at a cut, only with a consistent local tangent."""
    dt = TUNED_FPS / fps
    f, x, y, p = edge.T
    if len(edge) < 4 or abs(f[3] - f[0]) * dt > 5 or min(p[:3]) < .7:
        return edge
    t = (f[:4]-f[0]) * dt
    pos = edge[:4, 1:3]
    velocity = t @ (pos-pos[0]) / (t @ t)
    if np.max(np.linalg.norm(pos - pos[0] - t[:,None]*velocity, axis=1)) > 3 * scale:
        return edge
    distance = np.linalg.norm(velocity)/scale
    n = int(min(3., 40/max(.1, distance))/dt)
    if not n or distance < 1.5:
        return edge
    times = -np.sign(t[1])*np.arange(n, 0, -1)
    extra = np.column_stack((f[0]+times, pos[0]+times[:,None]*dt*velocity, HOLD_CONF**np.abs(times)))
    return np.vstack((extra, edge))


def _hold(edge, fps, scale, frames=3, reach=12., max_speed=None):
    """Up to `frames` of continuation where _extend gives up, e.g. a ball merging with a racket.

    The last local velocity carries the marker on for at most `reach` px (1080p), so a
    slow ball at a contact stays roughly where it vanished. Confidence .45 per frame: the
    viewer draws it as an uncertain ring. Also covers a one-frame proxy phase shift.
    max_speed (px per 20 ms, 1080p) optionally limits it to slow ends.
    """
    dt = TUNED_FPS / fps
    f, x, y, p = edge.T
    if len(edge) < 3 or frames < 1:
        return edge
    k = min(4, len(edge))
    span = abs(f[k-1] - f[0]) * dt
    if span <= 0 or span > 8:
        return edge
    velocity = (edge[k-1, 1:3] - edge[0, 1:3]) / (f[k-1] - f[0])
    if max_speed is not None and np.linalg.norm(velocity) / dt > max_speed * scale:
        return edge
    times = -np.sign(f[1] - f[0]) * np.arange(frames, 0, -1)
    step = times[:, None] * velocity
    norm = np.linalg.norm(step, axis=1)
    limit = reach * scale
    step *= np.minimum(1., limit / np.maximum(norm, 1e-9))[:, None]
    extra = np.column_stack((f[0] + times, edge[0, 1:3] + step, HOLD_CONF**np.abs(times)))
    return np.vstack((extra, edge))


def _interpolate(run, t, scale):
    """Bridge short gaps. Estimate an unseen contact from the two local tangents.

    If the ball changes direction behind the racket, a straight line between
    detections cuts the corner. Model motion on either side as constant velocity
    and solve for the contact time giving the observed total displacement.
    """
    f, x, y, p = run.T
    xy = np.column_stack((np.interp(t, f, x), np.interp(t, f, y)))
    j = np.searchsorted(f, t)
    near = np.minimum(t - f[np.maximum(0, j-1)], f[j] - t)
    idx = np.flatnonzero((near > 0) & (j > 1) & (j < len(f)-1))
    if not len(idx):
        return xy, near
    k = j[idx]
    velocity = np.diff(run[:, 1:3], axis=0) / np.diff(f)[:, None]
    before, mean, after = velocity[k-2], velocity[k-1], velocity[k]
    delta = before - after
    # Project the mean onto the line segment between the tangents.
    jump2 = np.sum(delta**2, axis=1)
    frac = (np.sum((mean - after)*delta, axis=1)/np.maximum(jump2, 1e-9)).clip(0, 1)
    residual = np.linalg.norm(mean - after - frac[:, None]*delta, axis=1)
    consistent = (residual < 3*scale + .1*np.sqrt(jump2)) & (jump2 > (5*scale)**2)
    # Piecewise linear correction, continuous and zero at both endpoints.
    dt = np.minimum((1-frac)*(t[idx]-f[k-1]), frac*(f[k]-t[idx]))
    # On a straight projected arc the speed can change considerably from
    # perspective alone. Use constant acceleration there, not an impact.
    span = f[k] - f[k-1]
    arc = .5 * (t[idx] - f[k-1]) * (f[k] - t[idx]) / (span + 1)
    smooth = np.sum(before*after, axis=1) > .9*np.linalg.norm(before, axis=1)*np.linalg.norm(after, axis=1)
    dt = np.where(smooth, arc, dt)
    xy[idx[consistent]] += delta[consistent] * dt[consistent, None]
    return xy, near


def _ends(run, fps, scale, hold):
    """Continue one end of a run: _extend on a consistent tangent, else _hold."""
    longer = _extend(run, fps, scale)
    if len(longer) > len(run) or hold is False:
        return longer
    return _hold(run, fps, scale, **(hold or {}))


def _tangent(edge):
    """Position and per-frame velocity at the first row of `edge` (up to 4 rows)."""
    k = min(4, len(edge))
    df = edge[k-1, 0] - edge[0, 0]
    return edge[0, 1:3], (edge[k-1, 1:3] - edge[0, 1:3]) / df if df else np.zeros(2)


def contact(a, b, scale=1., gap=6, tol=4.):
    """Where run a (earlier) and run b (later) meet, if they are one ball through a short gap.

    Extend a forward and b backward at constant velocity. The contact time tc in the gap
    minimises the distance between the two extrapolations; it is accepted only when they
    meet within `tol` px (1080p). Returns [tc, u, v] or None. A straight continuation
    (equal velocities) is accepted when the two lines coincide.
    """
    fa, fb = a[-1, 0], b[0, 0]
    if len(a) < 3 or len(b) < 3 or not 0 < fb - fa <= gap:
        return None
    pa, va = _tangent(a[::-1])
    pb, vb = _tangent(b)
    w = va - vb
    c = pa - pb - va*fa + vb*fb
    tc = -(c @ w) / (w @ w) if w @ w > 1e-9 else (fa + fb) / 2
    tc = min(max(tc, fa + .25), fb - .25)
    if np.linalg.norm(c + w*tc) > tol * scale:
        return None
    return np.array([tc, *(pa + va*(tc - fa))])


def _join(runs, scale, gap=6, tol=4.):
    """Merge consecutive runs that meet at a consistent contact point (see contact())."""
    runs = sorted(runs, key=lambda r: r[0, 0])
    out = []
    for run in runs:
        point = contact(out[-1], run, scale, gap, tol) if out else None
        if point is None:
            out.append(run)
        else:
            out[-1] = np.vstack((out[-1], [*point, HOLD_CONF], run))
    return out


def image_samples(rows, frames, scale=1., *, fps, hold=None, size=None, join=None, side=None):
    """Sample [frame, u, v, verifier] observations at the given source frames (fps: the frames'
    rate, the source video's; no default).

    hold: kwargs for _hold, or False. size: (width, height) of the source image; samples outside it are dropped
    (a ball above the top edge gets no marker). join: kwargs for _join, or False.
    side: optional function (N, 2) uv -> bool, True where an observation's floor projection
    lies far beyond our court's sidelines (see SIDE_RUN, SIDE_X)."""
    rows = rows[rows[:, 3] >= VERIFIER_CUT]
    rows = rows[np.argsort(rows[:, 0], kind="stable")]
    out = {k: np.full(len(frames), np.nan) for k in ("u", "v", "image_conf", "image_run")}
    # Slow, short paths often track a hand or a shoe.
    runs = [run for run in _decode(rows, scale, fps)
            if np.ptp(run[:,1:3], axis=0).max() >= MIN_RUN_PTP * scale or run[:,3].max() >= STRONG_RUN]
    # A brief run seen beyond our sidelines is a ball on a neighbouring court, usually
    # picked up while our ball is lost against the background (a lob at its apex).
    # Long runs there are our lobs: their floor projection lies far out too.
    if side is not None:
        runs = [run for run in runs
                if len(run) > SIDE_RUN * fps / TUNED_FPS or np.mean(side(run[:, 1:3])) <= .5]
    if join is not False:
        runs = _join(runs, scale, **(join or {}))
    for run_id, run in enumerate(runs):
        run = _ends(_ends(run, fps, scale, hold)[::-1], fps, scale, hold)[::-1]
        f, x, y, p = run.T
        mask = (frames >= f[0]) & (frames <= f[-1])
        t = frames[mask]
        xy, near = _interpolate(run, t, scale)
        confidence = np.interp(t, f, p) * NEAR_DECAY**near
        if size is not None:
            inside = ((xy >= 0) & (xy <= np.asarray(size, float) - 1)).all(axis=1)
            t, xy, confidence = t[inside], xy[inside], confidence[inside]
            mask[mask] = inside
        # Predictions extending into a neighbouring run may never replace
        # observations. Run ids break the trail even when these edges touch.
        keep = ~(out["image_conf"][mask] >= confidence)
        idx = np.flatnonzero(mask)[keep]
        out["u"][idx], out["v"][idx] = xy[keep].T
        out["image_run"][idx] = run_id
        out["image_conf"][idx] = confidence[keep]
    return out
