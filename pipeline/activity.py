"""Cheap per-second activity signal for a padel match video.

Produces work/<match>/activity.csv (match_config `activity_csv`) with one row per second:
  t            second index (start of the 1 s window)
  rms_db       audio RMS level in dBFS
  onsets       count of sharp, high-frequency audio onsets (ball-hit candidates)
  onset_peak   strongest onset strength in the second (normalised)
  motion       fraction of court-ROI pixels that changed between frames (mean over the second)
  motion_near  same, near half of the court (camera side, below the net)
  motion_far   same, far half of the court (beyond the net)

Then prints a summary: activity per 5-minute block and candidate rally bursts,
and writes rallies_candidates.csv next to it.

Inputs: the 360p proxy and the 16 kHz wav (config.media), and the court region in proxy pixels:
match_config `activity.court_poly` + `activity.net_y` when set (the values a cached CSV was made
with), else projected from data/<m>/calibration.json (court floor + MARGIN_M, net line).

Usage:
  .venv/bin/python pipeline/activity.py [--match M]            # compute + summarise
  .venv/bin/python pipeline/activity.py [--match M] --summary  # summarise existing CSV only
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
import soundfile as sf
from scipy import signal

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artefacts import ROOT  # noqa: E402  (the repo root, one definition)
import config as C  # noqa: E402
import artefacts  # noqa: E402
import match_cli  # noqa: E402
import model  # noqa: E402

PROXY_W, PROXY_H = 640, 360    # the region is given in these coordinates (scaled to the video)
MARGIN_M = 0.6                 # court floor + this margin (players' feet and bodies at the lines)
# audio onsets: positive spectral flux in a bright band, peaks above a local median + MAD threshold
ONSET_BAND_HZ = (1500, 6000)   # ball pops are sharp and bright; voices and HVAC hum sit lower
ONSET_HOP, ONSET_NFFT = 160, 512   # samples (10 ms hop at 16 kHz)
AUDIO_CHUNK_S = 600            # process 10 min at a time to bound memory
ONSET_WIN_S = 3                # local median / MAD window
ONSET_K_MAD = 6                # threshold = median + this x MAD ...
ONSET_K_GLOBAL = 3             # ... and at least this x the global median flux
ONSET_MIN_GAP_S = 0.12         # min distance between two onsets
# motion: fraction of court pixels whose blurred grey level changed by more than this between frames
MOTION_DIFF = 18
PROGRESS_FRAMES = 6000         # progress line every this many frames (stderr)
# candidate rally bursts (summary): seconds with onsets and above-median motion
BURST_GAP_S = 3                # a gap longer than this ends a burst
BURST_MIN_S, BURST_MIN_HITS = 4, 3


def court_region(match: str) -> tuple[np.ndarray, int]:
    """(court polygon, net row) in 640x360 proxy pixels: the match_config override, else the
    calibrated court floor (+ MARGIN_M) and the net line through the plain homography."""
    ov = C.load(match).get("activity") or {}
    if ov.get("court_poly") and ov.get("net_y") is not None:
        return np.array(ov["court_poly"], np.int32), int(ov["net_y"])
    cal_p = artefacts.artefact(match, "calibration")
    if not cal_p.exists():
        raise SystemExit(f"activity: no {cal_p.relative_to(ROOT)}; calibrate first (run.py calibrate)")
    cal = json.loads(cal_p.read_text())
    w, h = cal["image_size"]
    H = cal["H_court_to_px"]
    hw, hl = 5.0 + MARGIN_M, 10.0 + MARGIN_M
    poly = [model.apply_h(H, x, y) for x, y in ((-hw, hl), (hw, hl), (hw, -hl), (-hw, -hl))]
    poly = np.array([[u * PROXY_W / w, v * PROXY_H / h] for u, v in poly])
    # points behind/below the camera project far away: clamp to a generous box (fillPoly clips)
    poly = np.clip(poly, -4 * PROXY_W, 4 * PROXY_H).round().astype(np.int32)
    net_y = int(round(model.apply_h(H, 0.0, 0.0)[1] * PROXY_H / h))
    return poly, net_y

# ---------------------------------------------------------------- audio


def audio_features(wav: Path) -> pd.DataFrame:
    y, sr = sf.read(wav, dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    n_sec = len(y) // sr

    # RMS per second
    frames = y[: n_sec * sr].reshape(n_sec, sr)
    rms = np.sqrt(np.mean(frames**2, axis=1) + 1e-12)
    rms_db = 20 * np.log10(rms)

    # Onsets: positive spectral flux in ONSET_BAND_HZ (ball pops are sharp,
    # broadband, bright; voices and HVAC hum sit lower), 10 ms hop.
    hop, nfft = ONSET_HOP, ONSET_NFFT
    sos = signal.butter(4, ONSET_BAND_HZ[0], "highpass", fs=sr, output="sos")
    yh = signal.sosfilt(sos, y).astype(np.float32)
    flux_parts = []
    chunk = sr * AUDIO_CHUNK_S
    prev_mag = None
    for start in range(0, len(yh), chunk):
        seg = yh[start : start + chunk + nfft]
        _, _, Z = signal.stft(seg, fs=sr, nperseg=nfft, noverlap=nfft - hop,
                              boundary=None, padded=False)
        mag = np.log1p(100 * np.abs(Z))
        freqs = np.fft.rfftfreq(nfft, 1 / sr)
        band = (freqs >= ONSET_BAND_HZ[0]) & (freqs <= ONSET_BAND_HZ[1])
        mag = mag[band]
        n_keep = min(mag.shape[1], chunk // hop)
        mag = mag[:, :n_keep]
        if prev_mag is not None:
            mag_prev = np.concatenate([prev_mag[:, None], mag[:, :-1]], axis=1)
        else:
            mag_prev = np.concatenate([mag[:, :1], mag[:, :-1]], axis=1)
        flux_parts.append(np.maximum(mag - mag_prev, 0).sum(axis=0))
        prev_mag = mag[:, -1]
    flux = np.concatenate(flux_parts)
    fps_env = sr / hop  # 100 Hz envelope

    # Adaptive threshold: local median + k * local MAD over ~3 s
    win = int(ONSET_WIN_S * fps_env) | 1
    med = pd.Series(flux).rolling(win, center=True, min_periods=1).median().to_numpy()
    mad = pd.Series(np.abs(flux - med)).rolling(win, center=True, min_periods=1).median().to_numpy()
    glob = np.median(flux)
    thresh = med + ONSET_K_MAD * (mad + 1e-6)
    thresh = np.maximum(thresh, glob * ONSET_K_GLOBAL)
    peaks, _ = signal.find_peaks(flux, height=thresh, distance=int(ONSET_MIN_GAP_S * fps_env))
    norm = np.percentile(flux, 99.9)
    onsets = np.zeros(n_sec, int)
    onset_peak = np.zeros(n_sec)
    for p in peaks:
        s = int(p / fps_env)
        if s < n_sec:
            onsets[s] += 1
            onset_peak[s] = max(onset_peak[s], flux[p] / norm)
    return pd.DataFrame({"t": np.arange(n_sec), "rms_db": rms_db.round(2),
                         "onsets": onsets, "onset_peak": onset_peak.round(3)})


# ---------------------------------------------------------------- motion


def motion_features(video: Path, n_sec: int, court_poly: np.ndarray, net_y_proxy: int) -> pd.DataFrame:
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 10
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    sx, sy = w / PROXY_W, h / PROXY_H
    poly = (court_poly * [sx, sy]).astype(np.int32)
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [poly], 1)
    net_y = int(net_y_proxy * sy)
    far = mask.copy(); far[net_y:] = 0
    near = mask.copy(); near[:net_y] = 0
    m_all, m_far, m_near = mask.astype(bool), far.astype(bool), near.astype(bool)

    acc = np.zeros((n_sec, 3)); cnt = np.zeros(n_sec)
    prev = None; i = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        g = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        if prev is not None:
            d = cv2.absdiff(g, prev) > MOTION_DIFF
            s = int(i / fps)
            if s < n_sec:
                acc[s] += (d[m_all].mean(), d[m_near].mean(), d[m_far].mean())
                cnt[s] += 1
        prev = g; i += 1
        if i % PROGRESS_FRAMES == 0:
            print(f"  motion: {i / fps / 60:.0f} min", file=sys.stderr)
    cap.release()
    acc /= np.maximum(cnt, 1)[:, None]
    return pd.DataFrame({"motion": acc[:, 0].round(5), "motion_near": acc[:, 1].round(5),
                         "motion_far": acc[:, 2].round(5)})


# ---------------------------------------------------------------- summary


def find_bursts(df: pd.DataFrame) -> pd.DataFrame:
    """Candidate rallies: runs of seconds with hits + movement, small gaps bridged."""
    mot_thr = df["motion"].quantile(0.5)
    active = (df["onsets"] > 0) & (df["motion"] > mot_thr)
    idx = np.flatnonzero(active.to_numpy())
    bursts = []
    if len(idx):
        start = prev = idx[0]
        for t in idx[1:]:
            if t - prev > BURST_GAP_S:
                bursts.append((start, prev)); start = t
            prev = t
        bursts.append((start, prev))
    rows = []
    for a, b in bursts:
        seg = df.iloc[a : b + 1]
        hits = int(seg["onsets"].sum())
        dur = b - a + 1
        if dur >= BURST_MIN_S and hits >= BURST_MIN_HITS:
            rows.append({"start": a, "end": b + 1, "dur": dur, "hits": hits,
                         "mean_motion": round(seg["motion"].mean(), 4)})
    return pd.DataFrame(rows)


def summarise(df: pd.DataFrame, rallies_csv: Path) -> None:
    df = df.copy()
    df["block"] = (df["t"] // 300) * 5
    g = df.groupby("block").agg(rms_db=("rms_db", "mean"), onsets=("onsets", "sum"),
                                motion=("motion", "mean"))
    bursts = find_bursts(df)
    bursts.to_csv(rallies_csv, index=False)
    if len(bursts):
        bursts["block"] = (bursts["start"] // 300) * 5
        g["rallies"] = bursts.groupby("block").size()
        g["rally_s"] = bursts.groupby("block")["dur"].sum()
    g = g.fillna(0)
    pd.set_option("display.width", 120)
    print("Per 5-minute block (minute offset):")
    print(g.round(3).to_string())
    print(f"\nTotal seconds: {len(df)}, total onsets: {df['onsets'].sum()}")
    print(f"Candidate rally bursts: {len(bursts)}; total {bursts['dur'].sum() if len(bursts) else 0} s; "
          f"median dur {bursts['dur'].median() if len(bursts) else 0} s; "
          f"median hits {bursts['hits'].median() if len(bursts) else 0}")
    print(f"Wrote {rallies_csv}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    match_cli.add_match_arg(ap)
    ap.add_argument("--summary", action="store_true", help="only summarise existing CSV")
    args = ap.parse_args(argv)
    match = match_cli.match_arg(args)
    out, rallies_csv = C.activity_paths(match)
    if not args.summary:
        media = C.media(match)
        poly, net_y = court_region(match)
        print("audio features...", file=sys.stderr)
        a = audio_features(media["audio"])
        print("motion features...", file=sys.stderr)
        m = motion_features(media["p360"], len(a), poly, net_y)
        df = pd.concat([a, m], axis=1)
        out.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(out, index=False)
        print(f"Wrote {out} ({len(df)} rows)", file=sys.stderr)
    df = pd.read_csv(out)
    summarise(df, rallies_csv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
