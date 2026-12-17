#!/usr/bin/env python3
"""Astra-free rally segmentation (stage `rallies_local`): when is a point being played?

Per second, a logistic model scores "in play" from cheap local signals, then hysteresis turns the
scores into rally windows. No video model, no credits. fuse.py uses the windows as the rallies
when there is no Astra annotation (`run.py all --no-astra`); with Astra they are only reported.

Features per second (FEATURES), each also as a centred 5 s rolling mean:
  players.json (5 Hz, court metres): mean / max net displacement of the 4 players over 0.8, 2 and
    4 s windows, mean speed, mean and spread of |y|. During a point players oscillate around
    their positions (short-window displacement high, long-window low); between points they walk.
  activity.csv: court-region motion (all, near, far), audio onsets, onset peak, RMS level.
Every feature is standardised within the match (robust to camera and audio-gain differences), so
the model holds only weights. Missing tracks get the match median.

Model: pipeline/rallies_local_model.json, trained with `train` on a match whose rallies are known
(court7: the fused rallies from match.json). court7, 5 time blocks cross-validated: per-second
AUC 0.94; rally windows (IoU >= 0.3) precision 0.95, recall 0.92 over match play. The warm-up
looks like play: set `warmup_end_s` in match_config.json to drop windows before it.

Output work/<m>/rallies_local.json (padel-rallies-local/1):
  rallies [{id "L001", start_s, end_s, p_mean, p_max}], p (per-second score, 2 dp), params, model.

Usage:
  .venv/bin/python pipeline/rallies_local.py [--match M]
  .venv/bin/python pipeline/rallies_local.py train --match court7_2026-12-16
  .venv/bin/python pipeline/rallies_local.py eval --match court7_2026-12-16   # vs match.json rallies
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artefacts import ROOT  # noqa: E402  (the repo root, one definition)
import config as C  # noqa: E402
import artefacts  # noqa: E402
import match_cli  # noqa: E402
import jsonio  # noqa: E402
from player_tracks import PlayerTracks  # noqa: E402

SCHEMA = "padel-rallies-local/1"
MODEL_FILE = ROOT / "pipeline" / "rallies_local_model.json"
DISP_K = (2, 5, 10)          # samples at 5 Hz either side: 0.8 s, 2 s, 4 s windows
ROLL_S = 5                   # context: centred rolling mean over this many seconds
INTERP_MAX = 10              # samples: bridge track gaps up to 2 s before differencing
# hysteresis (chosen on court7 with cross-validated scores; rally-level F1 0.93)
P_HI, P_LO = 0.5, 0.3        # a window needs one second >= P_HI and extends while >= P_LO
MIN_S, MERGE_GAP_S = 4, 1    # drop windows shorter than MIN_S; merge gaps <= MERGE_GAP_S
ACTIVITY_COLS = ("motion", "motion_near", "motion_far", "onsets", "onset_peak", "rms_db")


def player_features(pj: dict, n_sec: int) -> pd.DataFrame:
    rate, n = pj["rate_hz"], pj["n"]
    t0 = float(pj.get("t0") or 0.0)
    tracks = PlayerTracks(pj)
    X, Y = [], []
    for p in tracks.ids():
        X.append(pd.Series(tracks.column(p, "x"), dtype=float).interpolate(limit=INTERP_MAX).to_numpy())
        Y.append(pd.Series(tracks.column(p, "y"), dtype=float).interpolate(limit=INTERP_MAX).to_numpy())
    X, Y = np.array(X), np.array(Y)
    out = {}
    with np.errstate(all="ignore"), _quiet():
        for k in DISP_K:
            dx = np.full_like(X, np.nan)
            dy = np.full_like(Y, np.nan)
            dx[:, k:-k] = X[:, 2 * k:] - X[:, :-2 * k]
            dy[:, k:-k] = Y[:, 2 * k:] - Y[:, :-2 * k]
            v = np.hypot(dx, dy) / (2 * k / rate)
            out[f"disp{k}_mean"] = np.nanmean(v, 0)
            out[f"disp{k}_max"] = np.nanmax(v, 0)
        sp = np.hypot(np.diff(X, prepend=np.nan), np.diff(Y, prepend=np.nan)) * rate
        out["speed_mean"] = np.nanmean(sp, 0)
        ay = np.abs(Y)
        out["absy_mean"] = np.nanmean(ay, 0)
        out["absy_std"] = np.nanstd(ay, 0)
    # 5 Hz -> 1 Hz (second s = samples whose time falls in [s, s + 1))
    sec = np.floor(t0 + np.arange(n) / rate).astype(int)
    df = pd.DataFrame(out)
    df["s"] = sec
    df = df[(df["s"] >= 0) & (df["s"] < n_sec)].groupby("s").mean()
    return df.reindex(range(n_sec))


class _quiet:
    """Silence numpy's 'mean of empty slice' warnings (all-NaN columns are expected)."""
    def __enter__(self):
        import warnings
        self._w = warnings.catch_warnings()
        self._w.__enter__()
        warnings.simplefilter("ignore", RuntimeWarning)

    def __exit__(self, *a):
        self._w.__exit__(*a)


def features(match: str) -> pd.DataFrame:
    act_p, _ = C.activity_paths(match)
    if not act_p.exists():
        raise SystemExit(f"rallies_local: no {act_p.relative_to(ROOT)} (run the activity stage)")
    act = pd.read_csv(act_p).set_index("t")
    n_sec = int(act.index.max()) + 1
    pj = artefacts.players_json(match)
    if not pj:
        raise SystemExit(f"rallies_local: no work/{match}/players.json (run the players stage)")
    F = player_features(pj, n_sec)
    for c in ACTIVITY_COLS:
        F[c] = act[c].reindex(range(n_sec)).to_numpy()
    base = list(F.columns)
    for c in base:
        F[c + "_r5"] = F[c].rolling(ROLL_S, center=True, min_periods=1).mean()
    return F


def standardise(F: pd.DataFrame, cols: list[str]) -> np.ndarray:
    """Per-match z-scores (median fill for missing values)."""
    A = F[cols].copy()
    A = A.fillna(A.median()).fillna(0.0)
    sd = A.std().replace(0, 1.0)
    return ((A - A.mean()) / sd).to_numpy()


def score(match: str, model: dict) -> np.ndarray:
    F = features(match)
    Z = standardise(F, model["features"])
    z = Z @ np.array(model["coef"]) + model["intercept"]
    return 1 / (1 + np.exp(-z))


def segment(p: np.ndarray, t_min: float = 0.0) -> list[tuple[int, int]]:
    """Hysteresis windows [a, b) in seconds."""
    out, i, n = [], 0, len(p)
    while i < n:
        if p[i] >= P_HI:
            a = i
            while a > 0 and p[a - 1] >= P_LO:
                a -= 1
            b = i
            while b < n and p[b] >= P_LO:
                b += 1
            out.append([a, b])
            i = b
        else:
            i += 1
    merged = []
    for s in out:
        if merged and s[0] - merged[-1][1] <= MERGE_GAP_S:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    return [(a, b) for a, b in merged if b - a >= MIN_S and a >= t_min]


def known_rallies(match: str) -> list[tuple[float, float]]:
    m = json.loads(artefacts.artefact(match, "match").read_text())
    return [(r["start_t"], r["end_t"]) for r in m["rallies"]]


def labels(match: str, n_sec: int) -> np.ndarray:
    y = np.zeros(n_sec, int)
    for a, b in known_rallies(match):
        y[int(a):int(np.ceil(b))] = 1
    return y


def play_range(match: str, n_sec: int) -> tuple[int, int]:
    """Seconds of match play (overview warm-up end / match end, else the whole video)."""
    ov = artefacts.overview(match) or {}
    a = C.warmup_end_s(match) or 0.0
    b = ov.get("match_end_s") or n_sec
    return int(np.ceil(a + 20)), int(min(n_sec, b - 10))


def window_scores(pred: list, ref: list, iou_min=0.3) -> dict:
    def iou(a, b):
        inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
        return inter / (max(a[1], b[1]) - min(a[0], b[0]))
    tp = sum(any(iou(s, r) >= iou_min for r in ref) for s in pred)
    rec = sum(any(iou(s, r) >= iou_min for s in pred) for r in ref)
    p, r = tp / max(1, len(pred)), rec / max(1, len(ref))
    return {"windows": len(pred), "reference": len(ref), "precision": round(p, 3), "recall": round(r, 3),
            "f1": round(2 * p * r / max(1e-9, p + r), 3)}


def train(match: str, c_reg: float = 0.3) -> dict:
    import warnings
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    warnings.filterwarnings("ignore", category=FutureWarning, module="sklearn")
    F = features(match)
    cols = list(F.columns)
    Z = standardise(F, cols)
    y = labels(match, len(F))
    a, b = play_range(match, len(F))
    sel = np.arange(a, b)
    P = np.zeros(len(F))
    for blk in np.array_split(sel, 5):
        tr = np.setdiff1d(sel, blk)
        P[blk] = LogisticRegression(C=c_reg, max_iter=3000).fit(Z[tr], y[tr]).predict_proba(Z[blk])[:, 1]
    ref = [(s, e) for s, e in known_rallies(match) if a <= s < b]
    cv = {"auc_per_second": round(float(roc_auc_score(y[sel], P[sel])), 3),
          **window_scores(segment(P[:b], a), ref)}
    clf = LogisticRegression(C=c_reg, max_iter=3000).fit(Z[sel], y[sel])
    model = {"schema": "padel-rallies-local-model/1", "features": cols,
             "coef": [round(float(c), 5) for c in clf.coef_[0]], "intercept": round(float(clf.intercept_[0]), 5),
             "trained_on": {"match": match, "seconds": [a, b], "labels": "data/<m>/match.json rallies (fused)",
                            "regularisation_C": c_reg},
             "cv_5_time_blocks": cv}
    jsonio.write_json(MODEL_FILE, model, newline=True)
    print(json.dumps(cv))
    return model


def compute(match: str) -> dict:
    """The rallies_local document (padel-rallies-local/1) for a match, without writing it."""
    model = json.loads(MODEL_FILE.read_text())
    p = score(match, model)
    t_min = C.warmup_end_s(match) or 0.0      # config warmup_end_s, else the Astra overview's
    if not t_min:
        print("rallies_local: warm-up end unknown: the warm-up becomes rallies; set warmup_end_s "
              "(seconds) in match_config.json to drop them")
    wins = segment(p, t_min)
    rallies = [{"id": f"L{i:03d}", "start_s": float(a), "end_s": float(b),
                "p_mean": round(float(p[a:b].mean()), 3), "p_max": round(float(p[a:b].max()), 3)}
               for i, (a, b) in enumerate(wins, start=1)]
    return {"schema": SCHEMA, "match": match,
            "source": "pipeline/rallies_local.py: logistic in-play score per second (players.json + activity.csv), hysteresis",
            "model": {"file": str(MODEL_FILE.relative_to(ROOT)), "trained_on": model["trained_on"]["match"],
                      "cv_5_time_blocks": model.get("cv_5_time_blocks")},
            "params": {"p_hi": P_HI, "p_lo": P_LO, "min_s": MIN_S, "merge_gap_s": MERGE_GAP_S,
                       "warmup_end_s": t_min or None},
            "time_basis": "source seconds; windows on the 1 s grid",
            "rallies": rallies, "p": [round(float(x), 2) for x in p]}


def write(match: str, doc: dict) -> Path:
    """work/<m>/rallies_local.json (the stage output)."""
    out = artefacts.artefact(match, "rallies_local")
    out.parent.mkdir(parents=True, exist_ok=True)
    jsonio.write_json(out, doc, indent=None, separators=(",", ":"), newline=True)
    rallies = doc["rallies"]
    print(f"rallies_local: {len(rallies)} windows, {sum(r['end_s'] - r['start_s'] for r in rallies):.0f} s in play "
          f"-> {out.relative_to(ROOT)}")
    return out


def run(match: str) -> dict:
    """compute + write (the stage)."""
    doc = compute(match)
    write(match, doc)
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "train", "eval"])
    match_cli.add_match_arg(ap)
    a = ap.parse_args(argv)
    m = match_cli.match_arg(a)
    if a.cmd == "train":
        train(m)
    elif a.cmd == "eval":
        doc = run(m)      # NB: also rewrites work/<m>/rallies_local.json (kept as before)
        n = len(doc["p"])
        lo, hi = play_range(m, n)
        pred = [(r["start_s"], r["end_s"]) for r in doc["rallies"] if lo <= r["start_s"] < hi]
        ref = [(s, e) for s, e in known_rallies(m) if lo <= s < hi]
        print(json.dumps({"in_sample": window_scores(pred, ref)}))
    else:
        run(m)
    return 0


if __name__ == "__main__":
    sys.exit(main())
