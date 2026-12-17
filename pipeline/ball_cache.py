"""Where the ball stage keeps its files: one owner for the cache layout of work/<match>/ball/.

  work/<match>/ball/cands/cands_<tag>.npz      candidates of a rally window (ball_detect)
  work/<match>/ball/verif/verif_<tag>.npy      verifier score per candidate row (ball_verify)
  work/<match>/ball/rallies/<rally id>.json    rally record, the checkpoint of `track` (ball_rally)
  work/<match>/ball/rallies_v2/<rally id>.json frozen records of the earlier tracker (verifier training)
  work/<match>/ball/verif_train/<rally id>.npz verifier training crops (tools/ball/verifier_train.py)
  work/<match>/ball/proxy/                     proxy motion peaks (ball_sync)
  work/<match>/ball.json                       the stage output (ball_export)

<tag> is window_tag(t0, t1) of the rally window (Astra rally +- pad). Inputs of other stages:
data/<match>/calibration.json, data/<match>/astra/annotations.json, work/<match>/players.json and
the person boxes work/<match>/players/det/*.npz.
"""
from __future__ import annotations

import glob
import json
import os

import numpy as np

import config
import artefacts
import media


def window_tag(t0: float, t1: float) -> str:
    return f"{t0:08.2f}_{t1:08.2f}"


def window_of(path: str) -> tuple[float, float]:
    """(t0, t1) of a window cache file cands_<tag>.npz / verif_<tag>.npy."""
    a, b = os.path.basename(path)[6:-4].split("_")
    return float(a), float(b)


class BallCache:
    """Paths of one match's ball files (str, like the os.path code that uses them). root: the
    work/<match>/ball folder (default from artefacts.work_dir; tests pass a temporary one)."""

    def __init__(self, match: str, root: str | None = None):
        self.match = match
        self.root = str(root) if root is not None else str(artefacts.work_dir(match) / "ball")
        self.cands_dir = os.path.join(self.root, "cands")
        self.verif_dir = os.path.join(self.root, "verif")
        self.rallies_dir = os.path.join(self.root, "rallies")
        self.proxy_dir = os.path.join(self.root, "proxy")
        self.out = os.path.join(os.path.dirname(self.root), "ball.json")

    def cands(self, t0: float, t1: float) -> str:
        return os.path.join(self.cands_dir, f"cands_{window_tag(t0, t1)}.npz")

    def verif(self, t0: float, t1: float) -> str:
        return os.path.join(self.verif_dir, f"verif_{window_tag(t0, t1)}.npy")

    def verif_for(self, cands_path: str) -> str:
        """The verifier score file of a candidate cache file."""
        return os.path.join(self.verif_dir, os.path.basename(cands_path).replace("cands_", "verif_").replace(".npz", ".npy"))

    def all_cands(self) -> list[str]:
        return sorted(glob.glob(os.path.join(self.cands_dir, "cands_*.npz")))

    def rally(self, rid: str) -> str:
        return os.path.join(self.rallies_dir, f"{rid}.json")

    def rally_files(self) -> list[str]:
        return sorted(glob.glob(os.path.join(self.rallies_dir, "*.json")))

    def records_v2(self, rid: str | None = None) -> str:
        d = os.path.join(self.root, "rallies_v2")
        return d if rid is None else os.path.join(d, f"{rid}.json")

    @property
    def verif_train_dir(self) -> str:
        return os.path.join(self.root, "verif_train")


def calibration_path(match: str) -> str:
    return str(artefacts.artefact(match, "calibration"))


def load_calibration(match: str) -> dict:
    with open(calibration_path(match)) as fh:
        return json.load(fh)


def annotations_path(match: str) -> str:
    return str(artefacts.artefact(match, "annotations"))


def players_path(match: str) -> str:
    return str(artefacts.artefact(match, "players"))


def load_rallies(match: str, ids=None) -> list:
    """Astra rallies with hits (annotations.json), optionally only the given ids."""
    with open(annotations_path(match)) as fh:
        rs = json.load(fh)["rallies"]
    return [r for r in rs if r.get("hits") and (not ids or r["id"] in ids)]


def find_video(match: str) -> str:
    """The match video: `video.source.path` of data/<match>/match_config.json (pipeline/config.py).
    Fails when it is not configured or missing: guessing between several videos is not safe."""
    p = config.video(match)
    if p is None:
        raise SystemExit(f"[ball] {config.config_path(match)}: no video.source.path (python pipeline/run.py new --video ...)")
    if not p.exists():
        raise SystemExit(f"[ball] video of {match} not found: {p}")
    return str(p)


def source_fps(match: str) -> float:
    """Frame rate of the match's source video, the clock every candidate frame index counts in:
    match_config `video.source.fps` (written by `run.py new` from ffprobe), else probed from the
    video itself. There is no default: a guessed rate would mis-time every candidate."""
    src = (config.load(match).get("video") or {}).get("source") or {}
    if src.get("fps"):
        return float(src["fps"])
    num, den = media.probe_csv(find_video(match), "stream=r_frame_rate")[0].split("/")
    return float(num) / float(den)


def load_person_boxes(match: str, t0: float, t1: float, paths=None) -> np.ndarray | None:
    """Person boxes [t, x1, y1, x2, y2] (source px) for [t0, t1] from the players stage's raw
    detection cache (work/<match>/players/det/*.npz, 5 Hz, columns t, x1, y1, x2, y2, conf, ...).
    An unreadable file is skipped."""
    paths = paths or sorted(glob.glob(str(artefacts.work_dir(match) / "players" / "det" / "*.npz")))
    rows = []
    for p in paths:
        try:
            d = np.load(p)["det"]
        except Exception:
            continue
        if len(d):
            d = d[(d[:, 0] >= t0 - 0.5) & (d[:, 0] <= t1 + 0.5)]
            rows.append(d[:, :5])
    rows = [r for r in rows if len(r)]
    return np.concatenate(rows) if rows else None
