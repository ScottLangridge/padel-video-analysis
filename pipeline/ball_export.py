"""Export: rally records -> work/<match>/ball.json (padel-ball/2, docs/BALL.md "Output").

Per rally: the 25 Hz track (3D flights projected; the image columns u, v, image_conf, image_run
from the image track of ball_image, synchronised to the proxy by ball_sync), the hit and contact
events with their confidence, the flights with outcomes, and the rally quality.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter

import numpy as np

import ball_image
import jsonio
import ball_sync
from ball_cache import BallCache, load_calibration
from ball_camera import Camera
from ball_params import P
from ball_rally import flight_chain, flight_outcome

VERSION = "4.0"


def flight_quality(f: dict) -> float:
    """0..1 trust in a flight's fitted path: residual and amount of supporting detections."""
    if not f["n_inliers"]:
        return 0.0
    q = float(np.clip(1.5 - f["rms_px"] / 4.0, 0, 1) * min(1.0, f["n_inliers"] / 12.0))
    if f.get("ray_s", 0.0) > P["ray_max_s"]:
        q *= 0.3            # degenerate: long motion along the camera ray (bf.ray_aligned_s)
    if f.get("energy_gain", 0.0) > P["max_energy_gain"]:
        q *= 0.3            # unphysical: a bounce or rebound that speeds the ball up
    return q


def supported_inliers(frames, win=3, need=3) -> np.ndarray:
    """Inlier frames that have at least `need` inliers (themselves included) within +-win frames:
    isolated single matches are often clutter that the path happens to pass."""
    fr = np.sort(np.asarray(frames, float))
    if not len(fr):
        return fr
    lo = np.searchsorted(fr, fr - win, side="left")
    hi = np.searchsorted(fr, fr + win, side="right")
    return fr[(hi - lo) >= need]


def support_frames(f: dict) -> np.ndarray:
    """Supported inlier frames of a flight, without the inliers the verifier rejects (v3 records)."""
    fr = np.asarray(f["inliers"], float)
    vs = f.get("inlier_vs")
    if vs is not None and len(vs) == len(fr):
        fr = fr[np.asarray(vs, float) >= P["verif_support"]]
    return supported_inliers(fr)


def rally_end(rec: dict) -> float:
    return rec.get("end_s", rec["t1"] - 1.0)


def live_contacts(contacts: list, terminal: bool, t_end: float | None):
    """The contacts of a flight that belong to the point, and the time the ball goes dead (None for
    a flight that ends at the next hit). After the last hit the point is decided by the first
    contact past the net: an out bounce, a glass/fence contact or the net ends it at once; after a
    bounce in, the ball stays alive (back/side glass rebounds) until the next floor bounce. Later
    contacts (the ball bouncing around after the point, being caught) and anything after Astra's
    rally end are dropped."""
    if not terminal:
        return contacts, None
    keep, bounced_in = [], False
    lim = None if t_end is None else t_end + P["dead_pad"]
    for c in contacts:
        if lim is not None and c["t"] > lim:
            return keep, lim
        keep.append(c)
        if c.get("before_hit"):
            continue
        if c["type"] == "net":
            return keep, c["t"]
        if c["type"] == "bounce":
            if bounced_in or ("in" in c and not c["in"]):
                return keep, c["t"]
            if c.get("in"):
                bounced_in = True
        elif c["type"] == "wall" and c.get("after_net") and not bounced_in:
            return keep, c["t"]
    return keep, lim


def flight_events(f: dict, rec: dict) -> tuple:
    """(contacts, t_dead) of a flight record: the path's contacts (bf.outcome_of) that belong to
    the point (live_contacts), each with `conf` and `evidence`; plus the outcome and first-bounce
    flag. t_dead: end of the live ball for a terminal flight, else None."""
    ch = flight_chain(f)
    is_serve = f["shot_type"] == "serve"
    cs, outcome, first_in = flight_outcome(ch, f["side"], is_serve, float(ch.p0[0]) if is_serve else None,
                                           f["terminal"])
    ev = f.get("evidence")
    for c in cs:
        c["evidence"] = ev[c["k"] - 1] if ev is not None and c["k"] - 1 < len(ev) else None
        c["conf"] = _event_conf(f, c["t"], rec["fps"])
        if c["type"] in ("wall", "net") and ev is not None:
            # an unseen rebound inferred from a change of direction: trust it only as far as the
            # data needs it
            e = c["evidence"] if c["evidence"] is not None else 0.0
            c["conf"] = round(c["conf"] * float(np.clip(e / P["wall_ev0"], 0.25, 1.0)), 3)
    cs, t_dead = live_contacts(cs, f["terminal"], rally_end(rec) if f["terminal"] else None)
    return cs, t_dead, outcome, first_in


def no_contact_score(hs: dict | None) -> float | None:
    """0..1: how strongly the ball data says there was NO racket contact at a claimed hit (from
    hit_support). None when the test does not apply (first hit, after a terminal flight). Few
    detections on either side give a neutral-to-high score; a direction change the data needs
    gives ~0. Calibrated on data/<m>/labels/hits_audit.json (see docs/BALL.md)."""
    if hs is None:
        return None
    if hs["evidence"] is None:
        return HS_MODEL["few_obs"]
    e = max(0.0, hs["evidence"])
    return round(float(HS_MODEL["top"] / (1.0 + np.exp((np.log1p(e) - np.log1p(HS_MODEL["e50"])) / HS_MODEL["s"]))), 3)


# no_contact_score calibration (hits_audit.json, 103 decided labels; docs/BALL.md "Hit support"):
# tested hits with evidence < 10 were 3 phantoms / 1 real, 10..100: 0 / 3; few detections on a
# side: 19 / 35 phantoms (the overall rate is 32 / 103)
HS_MODEL = {"e50": 10.0, "s": 0.4, "top": 0.8, "few_obs": 0.5}


def rally_samples(rec: dict, cam: Camera, rate=25.0) -> dict:
    """Per-sample track of a rally on the t = k / rate grid: u, v (source px), x, y, z (court m),
    conf, observed (a detection within one source frame), flight index. NaN / -1 where no flight."""
    k0, k1 = int(np.ceil(rec["t0"] * rate)), int(np.floor(rec["t1"] * rate))
    t = np.arange(k0, k1) / rate
    out = {c: np.full(len(t), np.nan) for c in ("u", "v", "x", "y", "z", "conf")}
    out["observed"] = np.zeros(len(t), bool)
    out["flight"] = np.full(len(t), -1)
    fps = rec["fps"]
    for j, f in enumerate(rec["flights"]):
        t1 = f["t1"]
        if f["terminal"]:          # no track of the dead ball
            _, t_dead, _, _ = flight_events(f, rec)
            if t_dead is not None:
                t1 = min(t1, t_dead + P["dead_tail"])
        m = (t >= f["t0"]) & (t < t1)
        if not m.any():
            continue
        X = flight_chain(f).pos(t[m])
        uv = cam.project(X)
        fr = support_frames(f)
        dfr = (np.min(np.abs(t[m][:, None] * fps - fr[None]), axis=1) if len(fr) else np.full(m.sum(), 99.0))
        out["x"][m], out["y"][m], out["z"][m] = X[:, 0], X[:, 1], X[:, 2]
        out["u"][m], out["v"][m] = uv[:, 0], uv[:, 1]
        out["conf"][m] = flight_quality(f) * 0.85 ** np.maximum(dfr - 1, 0)
        out["observed"][m] = dfr <= 1.01
        out["flight"][m] = j
    out["t"] = t
    return out


def _event_conf(f: dict, t: float, fps: float) -> float:
    """Trust in a contact of flight f at time t: the flight's quality, lowered when no supported
    detection lies within 0.1 s on each side (the contact is then an extrapolation)."""
    fr = support_frames(f) / fps
    q = flight_quality(f)
    before = np.any((fr >= t - 0.1) & (fr < t))
    after = np.any((fr > t) & (fr <= t + 0.1))
    return round(q * (1.0 if before and after else 0.75 if before or after else 0.4), 3)


# ---------------------------------------------------------------------------
# Video overlay columns: the image track
# ---------------------------------------------------------------------------

def load_scored_candidates(cache: BallCache, rec: dict) -> np.ndarray | None:
    """[frame, u, v, verifier score] rows of a rally window's candidates, or None without both the
    candidate and the verifier cache."""
    cp, vp = cache.cands(rec["t0"], rec["t1"]), cache.verif(rec["t0"], rec["t1"])
    if not os.path.exists(cp) or not os.path.exists(vp):
        return None
    with np.load(cp) as z:
        candidates = z["cands"]
    scores = np.load(vp)
    if len(candidates) != len(scores):
        raise ValueError(f"{rec['id']}: verifier cache and candidate count differ")
    return np.column_stack((candidates[:, :3], scores))


NO_IMAGE_TRACK = "no candidate/verifier cache: image columns are the 3D projection"


def overlay_samples(match: str, rec: dict, cam: Camera, sm: dict) -> str | None:
    """Set the image-space columns of the rally samples sm (u, v, image_conf, image_run) from the
    image track, leaving the 3D estimates and events untouched. Returns None when the image track
    was built and synced to the proxy, else why not (NO_IMAGE_TRACK or a ball_sync.SKIP_*)."""
    # Without the candidate and verifier caches (e.g. `track --skip-verifier`) the image columns
    # keep the 3D projection and its confidence, with one run per physics flight.
    sm["image_conf"] = sm["conf"]
    sm["image_run"] = np.where(sm["flight"] < 0, np.nan, sm["flight"])
    rows = load_scored_candidates(BallCache(match), rec)
    if rows is None:
        return NO_IMAGE_TRACK
    fps = rec["fps"]
    frames = np.arange(round(rec["t0"] * fps), round(rec["t1"] * fps))
    if not len(frames):
        return NO_IMAGE_TRACK

    def side(uv):
        # Floor point beyond SIDE_X of the centre line, in front of the camera.
        X = cam.ground(uv)
        return (np.abs(X[:, 0]) > ball_image.SIDE_X) & (cam.depth(X) > 0)

    image = ball_image.image_samples(rows, frames, cam.size[1] / ball_image.DECODER_REF_HEIGHT, fps=fps,
                                     size=cam.size, side=side)
    image["t"] = frames / fps
    skipped = ball_sync.align(match, image, rec)
    idx = np.clip(np.rint(sm["t"] * fps).astype(int) - frames[0], 0, len(frames)-1)
    for k in ("u", "v", "image_conf", "image_run"):
        sm[k] = image[k][idx]
    return skipped


def report_overlay_skips(skips: Counter, n_rallies: int, out=sys.stderr) -> None:
    """Say how many rallies' image columns were not synced to the proxy, and why (B-12: this used
    to happen silently). A match-wide reason (no proxy, fps ratio) or a missing image track is a
    WARNING: the overlay of that ball.json is off by up to a frame from the proxy pictures. A few
    short or peak-less windows are normal and only noted."""
    for why, n in sorted(skips.items()):
        loud = why in ball_sync.MATCH_WIDE_SKIPS or why == NO_IMAGE_TRACK
        print(f"[ball] {'WARNING: ' if loud else ''}proxy sync skipped for {n} of {n_rallies} rallies: {why}",
              file=out, flush=True)


# ---------------------------------------------------------------------------
# ball.json
# ---------------------------------------------------------------------------

# track columns: (unit, scale); stored as int(round(value / scale)), null where unknown
TRACK_COLUMNS = {"u": ("px", 1), "v": ("px", 1), "x": ("m", 0.01), "y": ("m", 0.01), "z": ("m", 0.01),
                 "conf": ("", 0.01), "flight": ("", 1), "image_conf": ("", 0.01), "image_run": ("", 1)}


def _quantise(a, sc) -> list:
    return [None if not np.isfinite(v) else int(round(v / sc)) for v in a]


def track_span(sm: dict, rally_id: str, last_t1: float, rate_hz: float):
    """(span, new last_t1): the track group span of a rally's samples from last_t1 on (the padded
    windows of close rallies may overlap; the earlier rally keeps the overlap), or (None, last_t1)
    when nothing is left. 3D columns are null outside the flights."""
    keep = sm["t"] >= last_t1 - 1e-9
    if not keep.any():
        return None, last_t1
    i0 = int(np.argmax(keep))
    n = len(sm["t"]) - i0
    data = {k: _quantise(sm[k][i0:], sc) for k, (_, sc) in TRACK_COLUMNS.items() if k != "flight"}
    fl = sm["flight"][i0:]
    data["flight"] = [None if j < 0 else int(j) for j in fl]
    for k in ("x", "y", "z", "conf"):
        data[k] = [None if fl[i] < 0 else v for i, v in enumerate(data[k])]
    span = {"t0": round(float(sm["t"][i0]), 3), "n": int(n), "rally_id": rally_id, "data": {"ball": data}}
    return span, float(sm["t"][-1]) + 1.0 / rate_hz


def contact_row(c: dict) -> dict:
    """A live contact (flight_events) rounded for output: kind, time, position, velocities, conf."""
    return {"type": c["type"], "kind": c["kind"], "t": round(c["t"], 3),
            "pos": [round(float(v), 3) for v in c["pos"]],
            "v_in": [round(float(v), 2) for v in c["v_in"]],
            "v_out": [round(float(v), 2) for v in c["v_out"]],
            "conf": c["conf"], "evidence": c["evidence"],
            **{k: c[k] for k in ("wall", "in", "before_hit") if k in c}}


def _court_px(X, cam: Camera) -> dict:
    """court (x, y), z and px of a 3D point, rounded for output."""
    return {"court": [round(float(X[0]), 2), round(float(X[1]), 2)], "z": round(float(X[2]), 2),
            "px": [round(float(v), 1) for v in cam.project(X[None])[0]]}


def hit_event(f: dict, rec: dict, cam: Camera, fid: str) -> dict:
    """The racket contact that starts flight f (at the fitted start of its path)."""
    p0 = flight_chain(f).p0
    hs = f["hit_support"]
    return {"type": "hit", "t": round(f["t0"], 3), **_court_px(p0, cam),
            "player": f["hitter"], "shot_type": f["shot_type"],
            "conf": _event_conf(f, f["t0"], rec["fps"]), "rms_px": f["rms_px"],
            "ext": {"rally_id": rec["id"], "flight": fid, "t_astra": f["t_anchor"],
                    "no_contact_score": no_contact_score(hs), "hit_support": hs}}


def contact_event(c: dict, f: dict, rec: dict, cam: Camera, fid: str) -> dict:
    """A bounce / wall / net event from an output contact row c of flight f."""
    X = np.array(c["pos"])
    e = {"type": c["type"], "t": c["t"], **_court_px(X, cam),
         "conf": c["conf"], "v_in": c["v_in"], "v_out": c["v_out"],
         "rms_px": f["rms_px"], "ext": {"rally_id": rec["id"], "flight": fid, "kind": c["kind"]}}
    if c["evidence"] is not None:
        e["ext"]["evidence"] = c["evidence"]
    if c["type"] == "wall":
        e["wall"] = c["wall"]
    if "in" in c:
        e["in"] = c["in"]
    if c.get("before_hit"):
        e["ext"]["before_hit"] = True     # own-side bounce of the incoming ball
    return e


def flight_row(f: dict, rec: dict, fid: str, rows: list, t_dead, outcome, first_in) -> dict:
    """The flights[] entry of flight f (rows: its output contact rows)."""
    return {"id": fid, "rally_id": rec["id"], "index": f["index"], "hitter": f["hitter"],
            "shot_type": f["shot_type"], "side": f["side"], "t0": round(f["t0"], 3),
            "t1": round(f["t1"], 3), "t_astra": f["t_anchor"], "terminal": f["terminal"],
            "contacts": [c["kind"] for c in rows], "outcome": outcome,
            "t_dead": None if t_dead is None else round(float(t_dead), 3),
            "ray_s": f.get("ray_s"), "energy_gain": f.get("energy_gain"),
            "hit_support": f["hit_support"], "no_contact_score": no_contact_score(f["hit_support"]),
            "first_bounce_in": first_in, "quality": round(flight_quality(f), 3),
            "n_inliers": f["n_inliers"], "n_frames": f["n_frames"], "rms_px": f["rms_px"],
            "margin": f["margin"], "chain": f["chain"]}


def rally_row(rec: dict) -> dict:
    return {"id": rec["id"], "t0": rec["t0"], "t1": rec["t1"], "quality": rec["quality"],
            "flights": len(rec["flights"]), "timing_s": rec.get("timing_s")}


def export(match: str, rate_hz: float = 25.0) -> str:
    """Merge the rally checkpoints into work/<match>/ball.json (padel-ball/2, docs/BALL.md)."""
    cache = BallCache(match)
    cam = Camera(load_calibration(match))
    recs = []
    for p in cache.rally_files():
        with open(p) as fh:
            recs.append(json.load(fh))
    good = sorted((r for r in recs if "error" not in r), key=lambda r: r["t0"])
    group = {"rate_hz": rate_hz, "columns": {k: {"unit": u, "scale": sc} for k, (u, sc) in TRACK_COLUMNS.items()},
             "spans": [], "source": "cv"}
    events, flights, rallies = [], [], []
    last_t1 = -1e9
    skips = Counter()
    for r in good:
        sm = rally_samples(r, cam, rate_hz)
        why = overlay_samples(match, r, cam, sm)
        if why:
            skips[why] += 1
        span, last_t1 = track_span(sm, r["id"], last_t1, rate_hz)
        if span is not None:
            group["spans"].append(span)
        for j, f in enumerate(r["flights"]):
            fid = f"{r['id']}.{j}"
            cs, t_dead, outcome, first_in = flight_events(f, r)
            rows = [contact_row(c) for c in cs]
            events.append(hit_event(f, r, cam, fid))
            events += [contact_event(c, f, r, cam, fid) for c in rows]
            flights.append(flight_row(f, r, fid, rows, t_dead, outcome, first_in))
        rallies.append(rally_row(r))
    for r in recs:
        if "error" in r:
            rallies.append({"id": r["id"], "error": r["error"], "quality": 0.0})
    events.sort(key=lambda e: e["t"])
    doc = {"schema": "padel-ball/2", "match_id": match, "version": VERSION, "group": group, "events": events,
           "flights": flights, "rallies": sorted(rallies, key=lambda r: r.get("t0", 0)),
           "windows": [{"t0": r["t0"], "t1": r["t1"]} for r in good]}
    jsonio.write_json(cache.out, doc, indent=None, separators=(",", ":"))
    report_overlay_skips(skips, len(good))
    return cache.out
