"""Image-space ball tracking independent of hitter assignments and 3D flight boundaries.

A path is a series of short arcs with occasional abrupt changes of velocity (racket,
glass, floor). Decode across the whole rally so evidence is used on both sides of
an occlusion. There is also a 'lost' state, so tracking can stop and restart without
drawing a trajectory from one unrelated observation to another.
"""

import math

import numpy as np


def _decode(rows, scale=1.0, fps=50.0):
    """Second-order dynamic program, keeping the best path into each directed edge.

    Positions are normalised to 1080p and velocity to pixels per 20 ms. Scores are
    heuristic log weights. A high verifier score alone is insufficient because
    shoes and rackets sometimes score highly for several consecutive frames.
    """
    dt = 50.0 / fps
    nodes = [(int(f), x / scale, y / scale, p) for f, x, y, p in rows.tolist()]
    states = []
    best = (0., None)
    restart = best
    start = 0
    for i, (f, x, y, p) in enumerate(nodes):
        while (f - nodes[start][0]) * dt > 16:
            start += 1
        if i and f != nodes[i - 1][0]:
            restart = best
        # A new run costs about four strong observations. The traceback entry
        # records a break so the output does not interpolate over a restart.
        reward = 3.4 * p - 1.65
        incoming = [(restart[0] - 4.8 + reward, None, None, 0, (i, True, restart[1]))]
        for j in range(start, i):
            g, u, v, _ = nodes[j]
            gap = (f - g) * dt
            if gap == 0:
                break
            vx, vy = (x-u)/gap, (y-v)/gap
            speed = math.hypot(vx, vy)
            if speed > 140:
                continue
            # Ballistic image motion changes smoothly, even across a skipped
            # frame. Centroid noise dominates slow motion, perspective fast motion.
            top, prev = -math.inf, None
            for score, ax, ay, span, link in states[j]:
                if score <= top:
                    break
                if ax is not None:
                    sigma = 1.65 + (.12 + .04 * speed) * (gap + span)
                    residual = math.hypot(vx - ax, vy - ay)
                    score -= min(4.0, .7 * math.log1p((residual/sigma)**2))
                if score > top:
                    top, prev = score, link
            # Suppress stationary blobs and implausibly fast transitions.
            top += reward - max(0., 1.4-speed) - max(0., (speed-45)/20)
            top -= .19 * max(0., gap-dt)
            if top > incoming[0][0]:
                incoming.append((top, vx, vy, gap, (i, False, prev)))
        incoming.sort(key=lambda edge: -edge[0])
        states.append(incoming[:8])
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
    dt = 50. / fps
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
    extra = np.column_stack((f[0]+times, pos[0]+times[:,None]*dt*velocity, .45**np.abs(times)))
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


def image_samples(rows, frames, scale=1., fps=50.):
    """Sample [frame, u, v, verifier] observations at the given source frames."""
    rows = rows[rows[:, 3] >= .44]
    rows = rows[np.argsort(rows[:, 0], kind="stable")]
    out = {k: np.full(len(frames), np.nan) for k in ("u", "v", "image_conf", "image_run")}
    for run_id, run in enumerate(_decode(rows, scale, fps)):
        # Slow, short paths often track a hand or a shoe.
        if np.ptp(run[:,1:3], axis=0).max() < 20 * scale and run[:,3].max() < .97:
            continue
        run = _extend(_extend(run, fps, scale)[::-1], fps, scale)[::-1]
        f, x, y, p = run.T
        mask = (frames >= f[0]) & (frames <= f[-1])
        t = frames[mask]
        xy, near = _interpolate(run, t, scale)
        confidence = np.interp(t, f, p) * .8**near
        # Predictions extending into a neighbouring run may never replace
        # observations. Run ids break the trail even when these edges touch.
        keep = ~(out["image_conf"][mask] >= confidence)
        idx = np.flatnonzero(mask)[keep]
        out["u"][idx], out["v"][idx] = xy[keep].T
        out["image_run"][idx] = run_id
        out["image_conf"][idx] = confidence[keep]
    return out
