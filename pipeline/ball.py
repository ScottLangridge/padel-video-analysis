#!/usr/bin/env python3
"""Ball tracking (stage `ball`): per-frame candidates -> trusted 3D seed segments -> flights between
Astra hits, each a piecewise 3D ballistic path (floor bounces, glass/fence/net contacts) fitted to
the 2D candidates through the calibrated camera; plus an image-space track for the video overlay.
Method, output format, accuracy: docs/BALL.md.

  1. Candidates, every source frame (ball_detect): symmetric 3-frame difference on the green
     channel, blobs on a 4x4 grid, quality prior; scored by a small CNN (ball_verify).
  2. Seed segments (ball_seeds): 2D tracklets grown and verified as short 3D projectile segments.
  3. Flights (ball_rally, ball_flight): hits (Astra, refined) split a rally; per flight, model
     selection over contact sequences, then a robust quadratic-drag refinement.
  4. Export (ball_export): 25 Hz track group, contact events, flights with outcomes, rally quality;
     the video overlay columns from the image track (ball_image, ball_sync).

Files: ball_cache.py (work/<match>/ball/ layout). Parameters: ball_params.py.

Usage
  python pipeline/ball.py track [--rallies r031 ...] [--workers 6] [--skip-verifier]
  python pipeline/ball.py hits [--rallies ...]
  python pipeline/ball.py export

Research tools (eye-check sheets, verifier training, labels, marker diagnosis): tools/ball/.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import match_cli  # noqa: E402
from ball_export import export  # noqa: E402
from ball_rally import hits_all, track_all  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["track", "hits", "export"])
    match_cli.add_match_arg(ap, help="default: the only match (config.default_match)")  # help text as before
    ap.add_argument("--rallies", nargs="*", help="Astra rally ids (default: all)")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--skip-verifier", action="store_true",
                    help="track without computing missing CNN scores (faster, physics-only fallback)")
    a = ap.parse_args(argv)
    a.match = match_cli.match_arg(a)
    if a.cmd == "track":
        track_all(a.match, a.workers, a.rallies, verify=not a.skip_verifier)
    elif a.cmd == "hits":
        hits_all(a.match, a.workers, a.rallies)
    else:
        print(export(a.match))


if __name__ == "__main__":
    main()
