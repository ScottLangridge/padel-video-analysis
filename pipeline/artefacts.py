"""Where the repo's files are: ROOT, the per-match data/ and work/ folders, and the table of stage
outputs other stages read (one owner each), with readers of the two such outputs several modules
consult (the Astra overview and players.json).

Standard library only. ROOT is a pathlib.Path; every module that needs the repo root imports it
from here.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def data_dir(match: str) -> Path:
    return ROOT / "data" / match


def work_dir(match: str) -> Path:
    return ROOT / "work" / match


# Stage outputs shared between stages: name -> repo-relative path ({m} = the match id). The
# producing stage is in the comment; run.py's stage table and fuse read their paths from here.
ARTEFACTS = {
    "calibration_guides": "data/{m}/calibration_guides.json",  # calib_setup (or the clicks)
    "calibration_points": "data/{m}/calibration_points.json",  # web/calibrate.html
    "calibration": "data/{m}/calibration.json",                # calibrate
    "overview": "data/{m}/astra/overview.json",                # astra_merge overview
    "chunks": "data/{m}/astra/chunks.json",                    # astra_annotate plan
    "annotations": "data/{m}/astra/annotations.json",          # astra_merge all
    "endings": "data/{m}/astra/endings.json",                  # astra_endings merge
    "adjudication": "data/{m}/astra/adjudication.json",        # astra_adjudicate merge
    "match": "data/{m}/match.json",                            # fuse
    "tracks": "data/{m}/tracks.json",                          # fuse
    "players": "work/{m}/players.json",                        # players
    "rallies_local": "work/{m}/rallies_local.json",            # rallies_local
    "ball": "work/{m}/ball.json",                              # ball
    "shots": "work/{m}/shots.json",                            # shots
    "fuse_report": "work/{m}/fuse_report.md",                  # fuse
}


def artefact_rel(match: str, name: str) -> str:
    """The repo-relative path of a stage output (ARTEFACTS), e.g. "work/<m>/players.json"."""
    return ARTEFACTS[name].format(m=match)


def artefact(match: str, name: str) -> Path:
    """The absolute path of a stage output (ARTEFACTS)."""
    return ROOT / artefact_rel(match, name)


def _read(p: Path) -> dict | None:
    return json.loads(p.read_text()) if p.exists() else None


def overview(match: str) -> dict | None:
    return _read(artefact(match, "overview"))


def players_json(match: str) -> dict | None:
    return _read(artefact(match, "players"))
