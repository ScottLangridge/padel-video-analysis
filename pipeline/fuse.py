#!/usr/bin/env python3
"""Fusion stage: cached stage outputs -> data/<match>/match.json + tracks.json (padel-match/3).

Deterministic and re-runnable. Reads only cached outputs, never calls Astra or a detector:

  data/<m>/astra/annotations.json   rallies, hits (hitter, type, serve result), end reasons, line-ups
  data/<m>/astra/overview.json      player appearance, warm-up end, changeovers, breaks
  data/<m>/astra/endings.json       targeted ending pass per rally (optional, may be partial)
  data/<m>/calibration.json         camera calibration (copied into match.calibration)
  work/<m>/players.json             player tracks, 5 Hz, court metres (optional, may be partial)
  work/<m>/ball.json                ball track group + contact events (optional, may be partial)

Steps (docs/PIPELINE.md "fuse" has the reasoning)
  1. players P1..P4: appearance from the overview (+ tracker colours in ext)
  2. rallies from Astra, with the line-up per rally (`rally.teams`: partners rotate in set 3) and
     the ends per rally (`rally.sides`: player tracks where they agree, else the overview)
  3. shots + hit events; the hitter's team from Astra (or, where two calls disagree, the ball and
     alternation), the player within the team from geometry; contact_court = the hitter's feet
  4. serve geometry: the server (deeper teammate) and the serve side (deuce/ad) per rally
  5. winner evidence per rally (chunk answer, endings pass, ball track), then the padel score
     model (score_model.py): an HMM per set over score states x service order, with missed points
     and non-points; source reliabilities calibrated by EM; scoring format chosen per set ->
     winner_team = posterior argmax, confidence = posterior, score_before from the Viterbi path
  6. ball: tracks group + bounce/wall/net events with `in` where the geometry decides it
  7. segments: warm-up, play (rally windows), dead, changeover/break (overview)
  8. validate, save, write work/<m>/fuse_report.md

Without Astra (no data/<m>/astra/annotations.json): the rallies are the windows of
work/<m>/rallies_local.json (pipeline/rallies_local.py), players and line-ups come from
players.json and match_config, and nothing is said about shots, servers or winners (`no_astra`
in ext.fuse; every rally flagged `no_astra`). The score model is not run.

The implementation is the pipeline/fusion/ package (one module per step; fusion/__init__.py
lists them). This file is the stage's command line.

Usage: python3 pipeline/fuse.py [--match M] [--no-endings] [--quiet]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C  # noqa: E402  (pipeline/config.py, stdlib only)
import fusion  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--match", help="default: the only data/<m>/match_config.json, or $PADEL_MATCH")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--no-endings", action="store_true", help="ignore data/<m>/astra/endings.json (A/B runs)")
    a = ap.parse_args(argv)
    match = a.match or C.default_match()
    text = fusion.write(fusion.fuse(match, use_endings=not a.no_endings))
    if not a.quiet:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
