"""Player tracking stages behind `pipeline/players.py` (docs/PLAYERS.md).

Modules, in dependency order (each imports only the ones before it):
  common      paths and per-match context (Ctx), calibrated geometry, detection tiles, cache freshness
  detect      stage `detect`: ffmpeg frames -> two-tile YOLO person boxes -> det/*.npz
  appearance  stage `appearance`: background-subtracted colour descriptors -> app/*.npz; `hellinger`
  tracklets   stage `tracklets`: conservative court-space tracker -> tracklets.npz
  periods     end periods (changeovers) without identities; pairings and line-ups
  identify    stage `identify`: tracklets -> 4 identities -> identities.json
  naming      P1..P4 names and colour words
  export      stage `export`: hidden feet, dense 5 Hz series, metrics -> players.json
  check       stage `check`: check images
"""
