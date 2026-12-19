#!/usr/bin/env python3
"""Machine benchmark: how fast does THIS computer run the pipeline's heavy local stages?

Times the three hot loops on a short slice of an already-processed match, with the pipeline's own
code and default worker counts, then scales each to the full match:

  proxy    ffmpeg: the 720p25 + 360p10 proxies of SLICE_S seconds of the source (media.PROXY_ARGS)
  players  YOLO person detection (OpenVINO) on PLAYER_CHUNKS 60 s chunks (players.py detect defaults)
  ball     candidate detection + CNN verifier on BALL_RALLIES rally windows (ball.py track defaults)

Not covered (smaller or not CPU-bound): appearance/tracklets/identify, 3D flight fitting, shots,
fuse, Astra. So the estimate is a lower bound; compare machines by the ratio, not the hours.

Every output goes to a temporary directory: the match's own caches are only read.

  .venv/bin/python scripts/bench_machine.py [--match M] [--json out.json]   (default: the only match)
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "pipeline"))

import artefacts  # noqa: E402
import ball_config  # noqa: E402
import ball_detect  # noqa: E402
import ball_verify  # noqa: E402
import config as C  # noqa: E402
import match_cli  # noqa: E402
import media  # noqa: E402
from ball_cache import BallCache, find_video, load_calibration, load_rallies  # noqa: E402
from player_tracking.detect import CHUNK_S, detect_chunk  # noqa: E402

SLICE_START_S = 900.0     # inside the match: players on court, rallies running
SLICE_S = 120.0
PLAYER_CHUNKS = 2         # = players.py default --workers, so one parallel round
PLAYER_WORKERS, PLAYER_THREADS = 2, 2
BALL_RALLIES = 12
BALL_WORKERS = 6          # ball.py track default
VERIFY_WORKERS = 4        # ball_rally.track_all: min(workers, 4)
PAD_S = 1.0               # ball_rally.track_all window padding


def timed(fn):
    t = time.time()
    fn()
    return time.time() - t


def bench_proxy(m: str, tmp: Path) -> float:
    src = C.video(m)

    def run():
        for k in ("p360", "p720"):
            cmd = media.ffmpeg_argv("-ss", SLICE_START_S, "-t", SLICE_S, "-i", src, *media.PROXY_ARGS[k], tmp / f"{k}.mp4",
                                    log_flag="-v", nostats=True)
            subprocess.run([str(c) for c in cmd], check=True)
    return timed(run)


def _player_job(a):
    return detect_chunk(*a)


def bench_players(m: str, tmp: Path) -> float:
    jobs = [(m, SLICE_START_S + i * CHUNK_S, CHUNK_S, PLAYER_THREADS, str(tmp / f"det{i}.npz"))
            for i in range(PLAYER_CHUNKS)]

    def run():
        with mp.get_context("spawn").Pool(PLAYER_WORKERS) as pool:
            list(pool.imap_unordered(_player_job, jobs))
    return timed(run)


def _verify_job(a):
    return ball_verify.score_window(*a)


def bench_ball(m: str, tmp: Path) -> tuple[float, float]:
    rallies = load_rallies(m)
    start = next((i for i, r in enumerate(rallies) if r["start_s"] >= SLICE_START_S), None)
    if start is None:
        raise SystemExit(f"{m}: no rally starts after {SLICE_START_S:.0f} s (SLICE_START_S): this benchmark needs"
                         " a processed match of at least ~20 min")
    wins = [(round(r["start_s"] - PAD_S, 2), round(r["end_s"] + PAD_S, 2))
            for r in rallies[start:start + BALL_RALLIES]]
    cache = BallCache(m, root=str(tmp / "ball"))
    os.makedirs(cache.verif_dir, exist_ok=True)
    t_det = timed(lambda: ball_detect.detect_all(find_video(m), load_calibration(m), wins, cache,
                                                 workers=BALL_WORKERS, masks=ball_config.burned_in_masks(m)))

    def verify():
        with mp.get_context("spawn").Pool(VERIFY_WORKERS) as pool:
            list(pool.imap_unordered(_verify_job, [(m, f, cache.root) for f in cache.all_cands()]))
    return t_det, timed(verify)


def full_match_scale(m: str) -> dict:
    """Full-match units: source seconds, player chunks, ball windows (from the match's own caches)."""
    w = artefacts.work_dir(m)
    full = {"player_chunks": len(list((w / "players" / "det").glob("*.npz"))),
            "ball_windows": len(list((w / "ball" / "cands").glob("cands_*.npz")))}
    missing = [k for k in ("player_chunks", "ball_windows") if not full[k]]
    if missing:   # else the estimate would silently say 0 h for those stages
        raise SystemExit(f"{m}: no {' / '.join(missing)} in {w} (players/det/*.npz, ball/cands/cands_*.npz):"
                         f" run the pipeline on this match first (run.py all --match {m} --no-astra)")
    return {"duration_s": C.load(m)["video"]["source"]["duration"], **full}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    match_cli.add_match_arg(ap)
    ap.add_argument("--json", help="also write the results here")
    a = ap.parse_args(argv)
    m = match_cli.match_arg(a)
    full = full_match_scale(m)
    load = os.getloadavg()[0]
    print(f"{platform.node()}: {os.cpu_count()} logical CPUs, load {load:.1f} before the run", flush=True)
    with tempfile.TemporaryDirectory(prefix="padel-bench-") as d:
        tmp = Path(d)
        r = {"proxy_s": bench_proxy(m, tmp)}
        print(f"  proxy    {r['proxy_s']:6.1f} s for {SLICE_S:.0f} s of video", flush=True)
        r["players_s"] = bench_players(m, tmp)
        print(f"  players  {r['players_s']:6.1f} s for {PLAYER_CHUNKS} chunks", flush=True)
        r["ball_detect_s"], r["ball_verify_s"] = bench_ball(m, tmp)
        print(f"  ball     {r['ball_detect_s']:6.1f} s detect + {r['ball_verify_s']:.1f} s verify"
              f" for {BALL_RALLIES} rallies", flush=True)
    est = {"proxy_h": r["proxy_s"] / SLICE_S * full["duration_s"] / 3600,
           "players_h": r["players_s"] / PLAYER_CHUNKS * full["player_chunks"] / 3600,
           "ball_h": (r["ball_detect_s"] + r["ball_verify_s"]) / BALL_RALLIES * full["ball_windows"] / 3600}
    est["total_h"] = sum(est.values())
    print(f"\nFull {full['duration_s'] / 60:.0f}-min match, these stages only: "
          + ", ".join(f"{k[:-2]} {v:.1f} h" for k, v in est.items()))
    if a.json:
        Path(a.json).write_text(json.dumps({"host": platform.node(), "cpus": os.cpu_count(), "load_before": load,
                                            "seconds": r, "full_match": full, "estimate_hours": est}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
