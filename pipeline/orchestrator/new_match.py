"""`run.py new`: a new match from a video file (match_config.json, prompt templates, proxies,
calibration stills, a same-camera calibration when one fits).

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
from pathlib import Path

import artefacts
import config as C
from artefacts import ROOT

from .common import PY, rel
from .local_stages import make_proxies, print_calibration_help, probe

MATCH_ID = re.compile(r"^[a-z0-9][a-z0-9_-]*$")      # same rule as src/server.js
PROMPTS_DIR = ROOT / "pipeline" / "prompts"          # prompt templates copied into every new match

COURT_FILE = re.compile(r"Court(\d+)_+(\d\d)-(\d\d)-(\d{4})_+(\d\d)-(\d\d)-(\d\d)_+(\d\d)-(\d\d)-(\d\d)", re.I)


def name_from_file(video: Path) -> dict:
    """Match id, title and recording times from the court system's file name
    (Court7___16-12-2026___20-00-46___21-30-17__... -> court7_2026-12-16_2000: court, date and start
    time, so two sessions on one court and day get two ids), else a slug of the file name. Matches
    made before the start time was in the id keep theirs (existing_match)."""
    mm = COURT_FILE.search(video.name)
    if mm:
        court, dd, mo, yy, h0, m0, s0, h1, m1, s1 = mm.groups()
        start = dt.datetime(int(yy), int(mo), int(dd), int(h0), int(m0), int(s0))
        return {"id": f"court{int(court)}_{yy}-{mo}-{dd}_{h0}{m0}",
                "title": f"Court {int(court)}, {start:%a} {start.day} {start:%b %Y, %H:%M}",
                "recorded_at": start.isoformat(), "recorded_end": f"{yy}-{mo}-{dd}T{h1}:{m1}:{s1}"}
    slug = re.sub(r"[^a-z0-9]+", "_", video.stem.lower()).strip("_")[:40] or "match"
    return {"id": slug if MATCH_ID.match(slug) else f"m_{slug}", "title": video.stem,
            "recorded_at": None, "recorded_end": None}


def existing_match(video: Path) -> str | None:
    """The id of a match whose match_config names this video as its source (so a video registered
    before the id rule changed keeps its id), else None."""
    for cfg_p in sorted((ROOT / "data").glob("*/match_config.json")):
        if source_of(cfg_p.parent.name) == video:
            return cfg_p.parent.name
    return None


def match_id_for(video: Path, match_id: str | None = None) -> str:
    """The id `new` gives this video: the one asked for, else an existing match's, else from the file name."""
    return match_id or existing_match(video) or name_from_file(video)["id"]


def cmd_new(a) -> int:
    video = Path(a.video).expanduser().resolve()
    if not video.exists():
        raise SystemExit(f"new: {video} does not exist")
    info = probe(video)
    guess = name_from_file(video)
    m = match_id_for(video, a.match_id)
    if not MATCH_ID.match(m):
        raise SystemExit(f"new: match id {m!r} must match {MATCH_ID.pattern}")
    cfg_p = C.config_path(m)
    resume = cfg_p.exists() and not a.force and getattr(a, "resume", False)
    if resume and source_of(m) != video:
        raise SystemExit(f"new --resume: {rel(cfg_p)} belongs to another video ({source_of(m)}); not touching it")
    if cfg_p.exists() and not a.force and not resume:
        raise SystemExit(f"new: {rel(cfg_p)} exists (use --force to rewrite it, or `run.py all --match {m}`)")
    if resume:
        print(f"[new] {m}: resuming an interrupted `new` of the same video: keeping {rel(cfg_p)}")
    else:
        write_config(m, video, info, guess, a.title)
    copy_prompts(m)
    if not a.no_proxy:
        print("[new] proxies (one decode of the source; progress in work/<m>/progress/proxy.json)")
        if (rc := make_proxies(m)) != 0:
            return rc
    print("[new] calibration stills")
    if (rc := subprocess.call([PY, "pipeline/calib_setup.py", "stills", "--match", m])) != 0:
        return rc
    if resume and (artefacts.artefact(m, "calibration_guides").exists()
                   or artefacts.artefact(m, "calibration_points").exists()):
        reused = artefacts.artefact(m, "calibration_guides").exists()
        print("[new] calibration guides or points exist already: no reuse attempt")
    else:
        print("[new] same camera as an earlier match?")
        reused = subprocess.call([PY, "pipeline/calib_setup.py", "reuse", "--match", m]) == 0
    print_next_steps(m, reused)
    return 0


def source_of(m: str) -> Path | None:
    """The source video named by match m's match_config (resolved), or None (none, unreadable)."""
    try:
        return (ROOT / C.load(m)["video"]["source"]["path"]).resolve()
    except (OSError, ValueError, KeyError, TypeError, SystemExit):
        return None


def write_config(m: str, video: Path, info: dict, guess: dict, title: str | None) -> None:
    cfg_p = C.config_path(m)
    src_rel = rel(video)
    w = f"work/{m}/proxy"
    pw = lambda h: int(round(info["width"] * h / info["height"] / 2) * 2)
    cfg = {
        "match_id": m,
        "title": title or guess["title"],
        "recorded_at": guess["recorded_at"], "recorded_end": guess["recorded_end"],
        "video": {"source": {"path": src_rel, **{k: info[k] for k in ("width", "height", "fps", "duration")}},
                  "proxy": {"path": f"{w}/match_720p25.mp4", "width": pw(720), "height": 720, "fps": 25},
                  "proxy_360": {"path": f"{w}/match_360p10.mp4", "width": pw(360), "height": 360, "fps": 10}},
        "audio": {"path": f"{w}/audio_16k.wav", "rate": 16000},
        "activity_csv": f"work/{m}/activity.csv",
        "astra": {"source": f"{w}/match_360p10.mp4"},
        "players": {},
        "created": f"pipeline/run.py new, {dt.date.today().isoformat()}",
    }
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    C.save(m, cfg)
    print(f"[new] {m}: {info['width']}x{info['height']} @ {info['fps']} fps, {info['duration'] / 60:.1f} min"
          f"{'' if info['has_audio'] else ', NO AUDIO (activity will use motion only)'} -> {rel(cfg_p)}")


def copy_prompts(m: str) -> None:
    pdir = artefacts.data_dir(m) / "astra" / "prompts"
    pdir.mkdir(parents=True, exist_ok=True)
    for f in sorted(PROMPTS_DIR.iterdir()):
        if not (pdir / f.name).exists():
            shutil.copy2(f, pdir / f.name)
    print(f"[new] Astra prompt templates -> {rel(pdir)}")


def print_next_steps(m: str, reused: bool) -> None:
    print(f"\nNext steps for {m}:")
    if reused:
        print("  1. calibration guides were reused (same camera); `all` runs calibrate.py and checks them")
    else:
        print_calibration_help(m)
    print(f"  {'2. ' if reused else ''}python3 pipeline/run.py all --match {m} --no-astra   # free: players, rallies (no winners)")
    print(f"  {'   ' if reused else ''}python3 pipeline/run.py all --match {m}              # shows the Astra cost first")
    print(f"  {'   ' if reused else ''}python3 pipeline/run.py status --match {m}")
