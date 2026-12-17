#!/usr/bin/env python3
"""Player tracking for a fixed-camera padel video: 4 identities over the full match.

Stages (cached in work/<match>/players/; `all` skips a stage whose output is newer than its input):

  detect      ffmpeg pipe (fps=5) -> two-tile YOLO person detection (OpenVINO) -> foot point ->
              court metres. One det/*.npz per 60 s chunk (resumable). pipeline/ball.py also reads
              these files: key "det", columns t, x0, y0, x1, y1, conf, court x, court y, truncated.
  appearance  background-subtracted colour descriptor per detection -> app/*.npz (same rows)
  tracklets   court-space tracker -> short, conservative tracklets (break rather than guess)
  identify    end periods -> seeds -> 4 identities (colour per half + per-period team layout +
              occupancy + motion), line-ups, changeovers -> identities.json
  export      dense 5 Hz series per player (+ interpolation of gaps <= 1 s) -> ../players.json
  check       check images (boxes, ids, court positions, minimap)

Usage
  .venv/bin/python pipeline/players.py all            [--match court7_2026-12-16] [--workers 2]
  .venv/bin/python pipeline/players.py identify       # naming a stage always reruns it
  .venv/bin/python pipeline/players.py detect --start 600 --dur 60      # benchmark slice
  .venv/bin/python pipeline/players.py check --times 1500,3000

See docs/PLAYERS.md for the method, parameters and failure modes. The code of each stage is in
pipeline/player_tracking/ (this file is the command line).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C  # noqa: E402
from player_tracking.appearance import stage_appearance  # noqa: E402
from player_tracking.check import stage_check  # noqa: E402
from player_tracking.common import RATE, Ctx  # noqa: E402,F401  (RATE: tests/pipeline/test_periods.py)
from player_tracking.detect import stage_detect  # noqa: E402
from player_tracking.export import stage_export  # noqa: E402
from player_tracking.identify import stage_identify  # noqa: E402
from player_tracking.periods import segment_periods  # noqa: E402,F401  (tests/pipeline/test_periods.py)
from player_tracking.tracklets import stage_tracklets  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["detect", "appearance", "tracklets", "identify", "export", "check", "all"])
    ap.add_argument("--match", help="default: the only data/<m>/match_config.json, or $PADEL_MATCH")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--start", type=float, help="detect: first second (benchmark slices)")
    ap.add_argument("--dur", type=float, help="detect: seconds to process")
    ap.add_argument("--times", type=str, help="check: comma-separated seconds")
    ap.add_argument("--force", action="store_true", help="recompute this stage even if cached")
    ap.add_argument("--partial", action="store_true", help="tracklets: use only chunks with appearance")
    a = ap.parse_args(argv)
    ctx = Ctx(a.match or C.default_match())
    st = a.stage
    if st in ("detect", "all"):
        stage_detect(ctx, a.workers, a.threads, a.start, a.dur, a.force and st == "detect")
    if st in ("appearance", "all"):
        stage_appearance(ctx, a.workers, a.force and st == "appearance")
    # 'all' reruns a stage when its input is newer than its output; naming a stage always runs it
    if st in ("tracklets", "all"):
        stage_tracklets(ctx, force=a.force or st == "tracklets", partial=a.partial)
    if st in ("identify", "all"):
        stage_identify(ctx, force=a.force or st == "identify")
    if st in ("export", "all"):
        stage_export(ctx, force=a.force or st == "export")
    if st in ("check", "all"):
        times = [(float(x), "t") for x in a.times.split(",")] if a.times else None
        stage_check(ctx, times)
    return 0


if __name__ == "__main__":
    sys.exit(main())
