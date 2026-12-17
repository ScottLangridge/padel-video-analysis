"""Rally tracking: fit every flight between the Astra hits of a rally, write one record per rally
(docs/BALL.md, Method §3 and "Hit support"). The flight model and fitter are ball_flight.py.

  track_all   candidates (if needed), verifier scores, then track_rally for every rally (parallel,
              resumable: a rally with a record in work/<match>/ball/rallies/ is skipped)
  hits_all    the hit-support test on existing records

Statement order inside track_rally matters beyond its data flow: the flight fitter draws from a
process-wide random generator (ball_flight.contact_grid), so the order of the fit_flight calls is
part of the result.
"""
from __future__ import annotations

import json
import os
import sys
import time

import cv2
import numpy as np

import ball_flight as bf
import config
from ball_cache import BallCache, find_video, load_calibration, load_person_boxes, load_rallies, players_path, window_tag
from ball_camera import Camera
from ball_detect import detect_all, load_window_cands
from ball_params import P
from ball_seeds import contact_candidates, seed_points, seed_segments

# hit height prior by Astra shot type: (mean z, sigma z) in metres
HIT_Z = {"serve": (0.9, 0.35), "smash": (2.4, 0.6), "bandeja": (2.2, 0.6), "lob": (0.9, 0.5),
         "off_the_glass": (1.0, 0.5)}
HIT_Z_DEFAULT = (1.1, 0.55)
MIN_FLIGHT_S = 0.25        # a flight shorter than this (anchor span or fitted hit times) is not fitted
SEED_MARGIN_S = 0.02       # a free hit time stays this far outside the neighbouring flights' seed detections
TERMINAL_END_PAD_S = 0.8   # a last flight may run this long past Astra's rally end
TERMINAL_NEXT_GAP_S = 0.4  # ... and must end this long before a next (serve) hit
CHAINED_START_SIGMA = (0.35, 0.35, 0.35)   # m: start prior when a flight starts at the previous flight's good end


class Players:
    """players.json (players stage, 5 Hz): court position and source-px bbox per player, interpolated."""

    def __init__(self, path: str):
        with open(path) as fh:
            d = json.load(fh)
        self.rate, self.t0, self.n = d["rate_hz"], d["t0"], d["n"]
        self.p = {}
        for pid, v in d["players"].items():
            self.p[pid] = {k: np.array([np.nan if a is None else a for a in v[k]], float)
                           for k in ("x", "y", "bx", "by", "bw", "bh")}

    def at(self, pid: str, t: float, max_gap=1.0):
        """{x, y, box (x1, y1, x2, y2)} at time t (linear interpolation between valid samples within
        max_gap s), or None."""
        P_ = self.p.get(pid)
        if P_ is None:
            return None
        i = (t - self.t0) * self.rate
        lo, hi = int(np.floor(i - max_gap * self.rate)), int(np.ceil(i + max_gap * self.rate))
        lo, hi = max(lo, 0), min(hi, self.n - 1)
        ks = np.arange(lo, hi + 1)
        ok = np.isfinite(P_["x"][ks])
        if not ok.any():
            return None
        ks = ks[ok]
        out = {k: float(np.interp(i, ks, P_[k][ks])) for k in ("x", "y", "bx", "by", "bw", "bh")}
        out["box"] = (out["bx"], out["by"], out["bx"] + out["bw"], out["by"] + out["bh"])
        return out


def flight_hypotheses(terminal: bool, opp: str) -> list:
    """Contact sequences to try for a flight towards side `opp` ("near"|"far")."""
    B = bf.BACK_FAR if opp == "far" else bf.BACK_NEAR
    F, L, R = bf.FLOOR, bf.LEFT, bf.RIGHT
    hyps = [(), (F,), (F, B), (F, L), (F, R), (F, B, L), (F, B, R), (F, L, B), (F, R, B), (B,), (L,), (R,)]
    if terminal:
        hyps += [(F, F), (F, B, F), (F, L, F), (F, R, F), (B, F), (L, F), (R, F), (bf.NET,), (bf.NET, F),
                 (F, F, F)]
    return hyps


def hit_prior(players: Players, hit: dict, t: float, side_hint: str | None):
    """(mean xyz, sigma xyz, side) for the ball at a racket contact."""
    zm, zs = HIT_Z.get(hit.get("shot_type"), HIT_Z_DEFAULT)
    p = players.at(hit.get("player"), t)
    if p is not None:
        side = bf.side_of(p["y"])
        return np.array([p["x"], p["y"], zm]), [0.9, 0.9, zs], side
    side = side_hint or "near"
    return np.array([0.0, -7.0 if side == "near" else 7.0, zm]), [3.0, 3.0, zs], side


# ---------------------------------------------------------------------------
# One rally
# ---------------------------------------------------------------------------

def flight_specs(hits: list, rally: dict, t1: float) -> list:
    """One spec per hit (sorted by time): anchor start ta (the hit), anchor end te (the next hit,
    or for a terminal flight the end of the point), and whether the flight is terminal."""
    specs = []
    for i, h in enumerate(hits):
        nxt = hits[i + 1] if i + 1 < len(hits) else None
        ta = h["t"]
        terminal = (nxt is None or nxt.get("shot_type") == "serve" or nxt["t"] - ta > P["flight_gap_terminal"])
        if terminal:
            lim = (nxt["t"] - TERMINAL_NEXT_GAP_S) if nxt is not None else rally["end_s"] + TERMINAL_END_PAD_S
            te = min(ta + P["flight_max_s"], lim, t1 - 0.02)
        else:
            te = nxt["t"]
        specs.append(dict(i=i, hit=h, nxt=None if terminal else nxt, ta=ta, te=te, terminal=terminal, segs=[]))
    return specs


def assign_seeds(specs: list, segs: list, W: "bf.WindowCands") -> None:
    """Each seed segment belongs to the flight whose anchor span covers most of it; segments that
    leave the court volume (people and balls of the neighbouring courts) do not seed flights. Sets
    spec["segs"], spec["seed"] (candidate indices) and spec["first"] / ["last"] (their time span)."""
    for s in segs:
        Xs = s.pos(np.linspace(s.t0, s.t1, 7))
        if np.any(np.abs(Xs[:, 0]) > bf.HW + 0.25) or np.any(np.abs(Xs[:, 1]) > bf.HL + 0.25):
            continue
        ov = [min(s.t1, sp["te"]) - max(s.t0, sp["ta"]) for sp in specs]
        if ov and max(ov) > 0:
            specs[int(np.argmax(ov))]["segs"].append(s)
    for sp in specs:
        idx = [s.idx for s in sp["segs"]]
        sp["seed"] = np.concatenate(idx) if idx else np.zeros(0, np.int64)
        st = W.t[sp["seed"]] if len(sp["seed"]) else np.zeros(0)
        sp["first"] = float(st.min()) if len(st) else np.inf
        sp["last"] = float(st.max()) if len(st) else -np.inf


def start_bounds(specs: list, k: int, prev: dict | None, dtm: float):
    """(T0, (lo, hi)): the start hit time of flight k and its search range: fixed to the previous
    flight's end hit when that flight ends here, else within dtm of the anchor and before the seeds."""
    sp = specs[k]
    ta = sp["ta"]
    if prev is not None:
        T0 = float(prev["res"].T[-1])
        return T0, (T0, T0)
    lo = ta - dtm
    if k > 0:
        lo = max(lo, specs[k - 1]["last"] + SEED_MARGIN_S)
    b0 = (lo, min(ta + dtm, sp["first"] - SEED_MARGIN_S))
    if b0[0] > b0[1]:
        b0 = (b0[1], b0[1])
    return float(np.clip(ta, *b0)), b0


def end_bounds(specs: list, k: int, dtm: float):
    """(T1, (lo, hi)): the end time of flight k and its search range (fixed for a terminal flight,
    else within dtm of the next hit, after this flight's seeds and before the next flight's)."""
    sp = specs[k]
    te = sp["te"]
    if sp["terminal"]:
        b1 = (te, te)
    else:
        nx = specs[k + 1] if k + 1 < len(specs) else None
        hi = te + dtm
        if nx is not None:
            hi = min(hi, nx["first"] - SEED_MARGIN_S)
        b1 = (max(te - dtm, sp["last"] + SEED_MARGIN_S), hi)
        if b1[0] > b1[1]:
            b1 = (b1[0], b1[0])
    return float(np.clip(te, *b1)), b1


def restart_bounds(specs: list, k: int, T0: float, dtm: float):
    """(T0, (lo, hi)) for a refit from the hitter: the start hit time free again around the anchor,
    the range widened to include the current T0."""
    sp = specs[k]
    ta = sp["ta"]
    lo = max(ta - dtm, specs[k - 1]["last"] + SEED_MARGIN_S) if k > 0 else ta - dtm
    b0 = (min(lo, T0), max(T0, min(ta + dtm, sp["first"] - SEED_MARGIN_S)))
    return float(np.clip(T0, *b0)), b0


def track_rally(rally: dict, cam: Camera, players: Players, match: str, pad=1.0, log=True,
                cache: BallCache | None = None) -> dict | None:
    """Fit every flight of one Astra rally. Returns the rally record (see docs/BALL.md)."""
    t_start = time.time()
    cache = cache or BallCache(match)
    dtm = bf.P2["hit_dt_max"]
    t0, t1 = round(rally["start_s"] - pad, 2), round(rally["end_s"] + pad, 2)
    C = load_window_cands(cache, t0, t1, cam)
    if C is None:
        return None
    C.mark_people(load_person_boxes(match, t0, t1))
    segs = seed_segments(C, cam)
    if not C.has_vs:
        print(f"[ball] {rally['id']}: no verifier scores (python pipeline/ball_verify.py score)", file=sys.stderr)
    W = bf.WindowCands(C.fr, C.uv, C.n, C.q, C.inp.astype(float), C.fps, C.vs)
    # (Cands is already sorted by frame, stable, so W's indices are C's indices)
    fitter = bf.Fitter(cam, W)
    hits = sorted(rally["hits"], key=lambda h: h["t"])
    specs = flight_specs(hits, rally, t1)
    assign_seeds(specs, segs, W)
    for sp in specs:
        fitter.trusted[sp["seed"]] = True
    flights = []
    prev = None                 # previous flight's spec + result, when it ends at this flight's hit
    for k, sp in enumerate(specs):
        h, ta, te, terminal = sp["hit"], sp["ta"], sp["te"], sp["terminal"]
        if te - ta < MIN_FLIGHT_S:
            prev = None
            continue
        T0, b0 = start_bounds(specs, k, prev, dtm)
        T1, b1 = end_bounds(specs, k, dtm)
        if T1 - T0 < MIN_FLIGHT_S:      # hit times squeezed together by the neighbouring flights
            prev = None
            continue
        sp_mean, sp_sig, side = hit_prior(players, h, ta, None)
        if prev is not None and prev["good_end"]:
            sp_mean, sp_sig = prev["end_pos"], list(CHAINED_START_SIGMA)
        end_prior = None
        if not terminal:
            em, es, _ = hit_prior(players, sp["nxt"], sp["nxt"]["t"], None)
            end_prior = (em, es)
        opp = "far" if side == "near" else "near"
        cc = contact_candidates(sp["segs"], T0 - 0.1, T1 + 0.1)
        is_serve = h.get("shot_type") == "serve"
        sx = sp_mean[0] if is_serve else None
        penalty = None
        if not terminal:
            # the point went on: an error outcome (net, out) contradicts the next hit
            def penalty(r, side=side, is_serve=is_serve, sx=sx):
                _, oc, _ = bf.outcome_of(r, side, is_serve, sx)
                return 0.0 if oc in ("in", "volleyed") else P["lam_error"] * fitter.miss_cost()

        def fit(T0, b0, start_prior):
            return fitter.fit_flight(T0, T1, terminal, start_prior, end_prior,
                                     flight_hypotheses(terminal, opp), sp["seed"], b0, b1,
                                     t_start_anchor=ta, t_end_anchor=None if terminal else te,
                                     contact_cands=cc, penalty_fn=penalty, seed_xyz=seed_points(sp["segs"]))

        best, allr = fit(T0, b0, (sp_mean, sp_sig))
        if prev is not None and (best is None or best.n_inl < max(5, 0.15 * best.n_frames)):
            # the start shared with the previous flight's end (hit time, maybe position) led nowhere:
            # that end was wrong. Start again from the hitter, with the hit time free
            print(f"[ball] {rally['id']} flight {sp['i']}: {0 if best is None else best.n_inl} inliers from the "
                  f"previous end; refit from the hitter", file=sys.stderr)
            sp_mean, sp_sig, side = hit_prior(players, h, ta, None)
            T0, b0 = restart_bounds(specs, k, T0, dtm)
            alt, allr2 = fit(T0, b0, (sp_mean, sp_sig))
            if alt is not None and (best is None or alt.n_inl > best.n_inl):
                best, allr = alt, allr2
        if best is None:
            prev = None
            continue
        # final fit in true reprojection error (quadratic drag, robust loss), re-associated once
        ep = end_prior
        chain, _ = bf.refine(cam, W, best, (sp_mean, sp_sig), ep)
        inl, _, _, _ = fitter.associate_fn(chain.pos, T0, best.T[-1], strict=True)
        chain, _ = bf.refine(cam, W, best, (sp_mean, sp_sig), ep, idx=inl, init=chain)
        # how much each contact is needed by the data (walls are often inferred, not seen)
        evidence = bf.contact_evidence(cam, W, chain, inl, (sp_mean, sp_sig), ep)
        flights.append(_flight_record(fitter, best, allr, chain, h, side, terminal, players, sp["i"], evidence))
        prev = None if terminal else _chained_end(flights[-1], best, chain, W.fps)
    hs = hit_support({"flights": flights}, fitter, W)
    for f, x in zip(flights, hs):
        f["hit_support"] = x
    rec = {"id": rally["id"], "t0": t0, "t1": t1, "end_s": rally["end_s"], "fps": C.fps, "n_cands": int(len(C.a)),
           "verifier": bool(C.has_vs),
           "n_segments": len(segs), "n_fits": fitter.n_fits, "flights": flights,
           "timing_s": round(time.time() - t_start, 1)}
    rec["quality"] = rally_quality(rec)
    if log:
        print(f"[ball] {rally['id']} {t0:.1f}-{t1:.1f}: {len(flights)} flights, quality {rec['quality']:.2f}, "
              f"{fitter.n_fits} fits, {rec['timing_s']} s", file=sys.stderr, flush=True)
    return rec


def _chained_end(fl: dict, best, chain, fps: float) -> dict:
    """What the next flight starts from when this non-terminal flight ends at its hit: the fit
    (its end time) and the end position, trusted (good_end) when at least 5 inliers lie in the last
    0.3 s and the residual is below 3 px."""
    Te = float(chain.T[-1])
    inl_t = np.array(fl["inliers"], float) / fps
    good = int(np.sum((inl_t > Te - 0.3) & (inl_t <= Te + 1e-6))) >= 5 and (fl["rms_px"] or 9) < 3.0
    return {"res": best, "end_pos": chain.P[-1], "good_end": good}


def _flight_record(fitter, best, allr, chain, hit, side, terminal, players, i, evidence=None) -> dict:
    is_serve = hit.get("shot_type") == "serve"
    sx = None
    if is_serve:
        p = players.at(hit.get("player"), hit["t"])
        sx = p["x"] if p else float(chain.p0[0])
    contacts, outcome, first_in = flight_outcome(chain, side, is_serve, sx, terminal)
    inl, res, _, nfr = fitter.associate_fn(chain.pos, chain.T[0], chain.T[-1], strict=True)
    W = fitter.C
    n_in = len(inl)
    second = allr[1].cost - best.cost if len(allr) > 1 else 99.0
    return {
        "index": i, "hitter": hit.get("player"), "shot_type": hit.get("shot_type"), "side": side,
        "t_anchor": hit["t"], "t0": float(chain.T[0]), "t1": float(chain.T[-1]), "terminal": bool(terminal),
        "kinds": list(chain.kinds), "chain": chain.to_dict(),
        "n_inliers": int(n_in), "n_frames": int(nfr),
        "rms_px": None if not n_in else round(float(np.sqrt(np.mean(res ** 2))), 2),
        "cost": round(best.cost, 1), "margin": round(float(second), 1), "n_inliers_linear": int(best.n_inl),
        # contacts / outcome: as fitted, with the server's x from players.json. Not read by export,
        # which derives them again from the chain (flight_events); kept in the checkpoint format.
        "contacts": [{"type": c["type"], "kind": c["kind"], "t": round(c["t"], 3),
                      "pos": [round(float(v), 3) for v in c["pos"]],
                      "v_in": [round(float(v), 2) for v in c["v_in"]], "v_out": [round(float(v), 2) for v in c["v_out"]],
                      **{k: c[k] for k in ("wall", "in", "before_hit") if k in c}}
                     for c in contacts],
        "outcome": outcome, "first_bounce_in": first_in, "obs_share": round(n_in / max(1, nfr), 3),
        "inliers": [int(W.fr[j]) for j in inl],
        "inlier_vs": [round(float(W.vs[j]), 2) for j in inl],
        "ray_s": round(bf.ray_aligned_s(fitter.cam, chain), 2),
        "energy_gain": round(bf.energy_gain(chain), 2),
        "evidence": None if evidence is None else [None if not np.isfinite(e) else round(e, 1) for e in evidence],
    }


def flight_outcome(chain, side, is_serve, server_x, terminal):
    """(contacts, outcome, first_in) of a fitted flight (ball_flight.outcome_of + terminal rule)."""
    contacts, outcome, first_in = bf.outcome_of(chain, side, is_serve, server_x)
    if outcome == "volleyed" and terminal:
        outcome = "unknown"
    return contacts, outcome, first_in


def rally_quality(rec: dict) -> float:
    """0..1: mean over flights of min(1, observed share / 0.4) x fit factor (rms)."""
    if not rec["flights"]:
        return 0.0
    qs = []
    for f in rec["flights"]:
        rms = f["rms_px"] if f["rms_px"] is not None else 9.0
        qs.append(min(1.0, f["obs_share"] / 0.4) * float(np.clip(1.5 - rms / 4.0, 0, 1)))
    return round(float(np.mean(qs)), 3)


def flight_chain(f: dict) -> "bf.Chain":
    """The fitted trajectory of a flight record."""
    return bf.Chain.from_dict(f["chain"])


# ---------------------------------------------------------------------------
# Hit support: does the ball data need the claimed racket contact?
# ---------------------------------------------------------------------------

def hit_support(rec: dict, fitter, W) -> list:
    """Per flight of a rally record: does the ball data need a racket contact at the flight's
    start (the claimed hit)? Tests ONE continuous flight against the two fitted flights across
    the hit, on the detections within hs_win of it:
      with:   the two flights joined, velocity free to jump at the hit (refined);
      without: the best of three no-hit paths (the incoming piece running on, the outgoing piece
              run backwards, or a floor bounce in place of the hit), refined on the same detections.
    evidence = cost(without) - cost(with) (refine cost units, ~ (px / sigma)^2 / 2 per detection).
    A real hit changes direction: evidence is large. A phantom (no contact; the ball flies on) or a
    claimed hit with no ball around scores low or has too few detections (`n_before` / `n_after`:
    verified detections on each side). Returns one dict per flight, or None (the rally's first
    hit, a hit after a terminal flight, or a flight without a fitted path)."""
    cam = fitter.cam
    fl = rec["flights"]
    out = [None] * len(fl)
    for j in range(1, len(fl)):
        fa, fb = fl[j - 1], fl[j]
        if fa["terminal"] or not fa.get("chain") or not fb.get("chain") or abs(fa["t1"] - fb["t0"]) > 1e-3:
            continue
        A, B = flight_chain(fa), flight_chain(fb)
        h = float(fb["t0"])
        ta = max(float(A.T[0]) + 0.02, h - P["hs_win"])
        tb = min(float(B.T[-1]) - 0.02, h + P["hs_win"])
        if tb - h < 0.06 or h - ta < 0.06:
            continue
        sa, sb = bf.sub_chain(A, ta, h), bf.sub_chain(B, h, tb)
        idx = set()
        for c, (u0, u1) in ((sa, (ta, h)), (sb, (h, tb))):     # each flight's own detections
            inl, _, _, _ = fitter.associate_fn(c.pos, u0, u1, strict=True)
            idx.update(int(i) for i in inl if W.vs[i] >= P["verif_support"])
        # the two fitted flights need not meet exactly at the hit (separate fits): the joined
        # chain starts from A's end and is refitted to both sides' detections before comparing
        ch = bf.join_at_hit(sa, sb)
        kh = len(sa.T) - 1
        variants = bf.no_hit_variants(ch, kh)
        # ... and the detections a continuous flight would pass through (one side's flight run on
        # across the hit): a phantom next to a lost flight is still testable
        for c in variants[:2]:
            inl, _, _, _ = fitter.associate_fn(c.pos, ta, tb, strict=True)
            idx.update(int(i) for i in inl if W.vs[i] >= P["verif_support"])
        idx = np.array(sorted(idx), np.int64)
        tt = W.t[idx] if len(idx) else np.zeros(0)
        nb, na = int(np.sum(tt < h - 0.02)), int(np.sum(tt > h + 0.02))
        r = {"n_before": nb, "n_after": na, "evidence": None}
        if nb >= P["hs_min_obs"] and na >= P["hs_min_obs"]:
            sp = (ch.p0, (2.0, 2.0, 2.0))
            try:
                ch, c_with = bf.refine(cam, W, None, sp, None, idx=idx, init=ch, max_nfev=80)
                variants = bf.no_hit_variants(ch, kh)
                c_wo = np.inf
                for v in variants:
                    v2, c = bf.refine(cam, W, None, sp, None, idx=idx, init=v, max_nfev=80)
                    # the bounce-instead-of-hit variant counts only if the bounce is physical
                    if all(bf.passive_contact_ok(v2, k) for k in range(1, len(v2.T) - 1)
                           if abs(v2.T[k] - h) < 0.2):
                        c_wo = min(c_wo, c)
                if np.isfinite(c_with):      # no physical no-hit path at all: capped
                    r["evidence"] = round(float(min(c_wo, c_with + 5000.0) - c_with), 1)
            except Exception:       # deliberately broad: a failed fit means "no evidence", not a lost rally
                pass
        out[j] = r
    return out


# ---------------------------------------------------------------------------
# Full match: every rally (parallel processes, resumable)
# ---------------------------------------------------------------------------

_W = {}          # per worker process: camera, players


def _track_job(args):
    match, rally = args
    cv2.setNumThreads(1)
    if "cam" not in _W:
        _W["cam"] = Camera(load_calibration(match))
        _W["players"] = Players(players_path(match))
    out = BallCache(match).rally(rally["id"])
    try:
        rec = track_rally(rally, _W["cam"], _W["players"], match)
    except Exception as e:          # one bad rally must not stop the run
        rec = {"id": rally["id"], "error": f"{type(e).__name__}: {e}"}
        print(f"[ball] {rally['id']} FAILED: {rec['error']}", file=sys.stderr, flush=True)
    if rec is None:
        rec = {"id": rally["id"], "error": "no candidates"}
    tmp = out + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(rec, fh)
    os.replace(tmp, out)            # atomic checkpoint
    return rally["id"], rec.get("timing_s")


def track_all(match: str, workers=6, ids=None, pad=1.0, verify=True) -> None:
    """Detect (if needed) and track every Astra rally; one checkpoint file per rally in
    work/<match>/ball/rallies/<id>.json. Resumable: rallies with a checkpoint are skipped (delete
    a record to fit that rally again)."""
    import multiprocessing as mp
    cache = BallCache(match)
    os.makedirs(cache.rallies_dir, exist_ok=True)
    rallies = load_rallies(match, ids)
    cal = load_calibration(match)
    wins = [(round(r["start_s"] - pad, 2), round(r["end_s"] + pad, 2)) for r in rallies]
    detect_all(find_video(match), cal, wins, cache, workers=workers, masks=config.burned_in_masks(match))
    if verify and wins:
        # The image path needs verifier scores even for existing 3D checkpoints.
        # Only score requested windows. Leave previously fitted flights untouched.
        import ball_verify
        ball_verify.score_all(match, workers=min(workers, 4),
                              only=[window_tag(a, b) for a, b in wins])
    todo = [(match, r) for r in rallies if not os.path.exists(cache.rally(r["id"]))]
    # longest first: better load balance
    todo.sort(key=lambda a: -(a[1]["end_s"] - a[1]["start_s"]) * max(1, len(a[1]["hits"])))
    print(f"[ball] tracking: {len(todo)} of {len(rallies)} rallies to do", file=sys.stderr, flush=True)
    t = time.time()
    with mp.get_context("fork").Pool(workers) as pool:
        for k, (rid, ts) in enumerate(pool.imap_unordered(_track_job, todo), 1):
            print(f"[ball] done {k}/{len(todo)} {rid} ({ts} s), elapsed {time.time() - t:.0f} s",
                  file=sys.stderr, flush=True)


def _hits_job(args):
    """hit_support for an existing rally record (adds `hit_support` to its flights, in place)."""
    match, rid = args
    cv2.setNumThreads(1)
    cache = BallCache(match)
    if "cam" not in _W:
        _W["cam"] = Camera(load_calibration(match))
    p = cache.rally(rid)
    with open(p) as fh:
        rec = json.load(fh)
    if "error" in rec:
        return rid, 0
    C = load_window_cands(cache, rec["t0"], rec["t1"], _W["cam"])
    C.mark_people(load_person_boxes(match, rec["t0"], rec["t1"]))
    W = bf.WindowCands(C.fr, C.uv, C.n, C.q, C.inp.astype(float), C.fps, C.vs)
    fitter = bf.Fitter(_W["cam"], W)
    hs = hit_support(rec, fitter, W)
    for f, x in zip(rec["flights"], hs):
        f["hit_support"] = x
    with open(p + ".tmp", "w") as fh:
        json.dump(rec, fh)
    os.replace(p + ".tmp", p)
    return rid, sum(x is not None for x in hs)


def hits_all(match: str, workers=6, ids=None) -> None:
    """Add the hit-support test (hit_support) to existing rally records (track runs it itself)."""
    import multiprocessing as mp
    rids = sorted(os.path.basename(p)[:-5] for p in BallCache(match).rally_files())
    if ids:
        rids = [r for r in rids if r in ids]
    t = time.time()
    with mp.get_context("fork").Pool(workers) as pool:
        for k, (rid, n) in enumerate(pool.imap_unordered(_hits_job, [(match, r) for r in rids]), 1):
            print(f"[ball] hits {k}/{len(rids)} {rid}: {n} tested, elapsed {time.time() - t:.0f} s",
                  file=sys.stderr, flush=True)
