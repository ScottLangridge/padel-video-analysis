"""The `--match` option every stage CLI shares, and the default match when it is left out.

Standard library only.
"""
from __future__ import annotations

import argparse
import os

from artefacts import ROOT


def default_match() -> str:
    """$PADEL_MATCH, else the only data/<m>/match_config.json. Refuses to guess between several."""
    env = os.environ.get("PADEL_MATCH")
    if env:
        return env
    found = sorted(p.parent.name for p in (ROOT / "data").glob("*/match_config.json"))
    if len(found) == 1:
        return found[0]
    raise SystemExit(f"pass --match (or set PADEL_MATCH): match configs found: {found or 'none'}")


MATCH_HELP = "default: the only data/<m>/match_config.json, or $PADEL_MATCH"


def add_match_arg(ap: argparse.ArgumentParser, help: str | None = MATCH_HELP) -> None:
    """The `--match` option of a stage CLI (no parse-time default: see match_arg). `help` is the
    text that script has always shown."""
    ap.add_argument("--match", help=help)


def match_arg(a: argparse.Namespace) -> str:
    """The match a CLI works on: `--match`, else default_match() (resolved now, after parsing, so a
    second match config only matters when --match is left out)."""
    return a.match or default_match()
