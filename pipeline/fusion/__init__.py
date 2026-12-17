"""Fusion: cached stage outputs -> data/<match>/match.json + tracks.json (padel-match/3).

The stage CLI is pipeline/fuse.py (docs/PIPELINE.md "fuse" has the reasoning). Standard library
only; the modules import their pipeline siblings (config, model, score_model) as top-level
modules, so pipeline/ must be on sys.path (fuse.py and the tests put it there).

  stage.py         fuse(match) -> FuseResult (the step sequence), write(result)
  inputs.py        the cached inputs (FuseInputs) and their samplers (Tracks, Ball, endings)
  sources.py       where the rallies come from: Astra annotations, or the local windows
  state.py         RallyWork (per-rally working state) and FuseStats (counters)
  rallies.py       2-3: rallies, sides, shots, hit events; post-point and phantom hits
  hitters.py       3: hitter per hit; rally summaries and hitter checks
  serve.py         4: serve geometry (server, deuce/ad side)
  evidence.py      5a: winner evidence per rally
  adjudication.py  5b: targeted Astra answers
  sets.py          phases and set windows
  score_fit.py     5c: the score model (EM calibration, formats, match outcome) and its results
  output.py        1, 6, 7: players, ball events, segments, tracks, the match document, the proxy link
  report.py        fuse_report.md
"""
from .stage import FuseResult, fuse, write  # noqa: F401
