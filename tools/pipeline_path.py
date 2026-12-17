"""Lets a tool import the pipeline modules, which import each other by bare name (`import config`).

Each tool module calls add_pipeline_to_path() itself, before its first pipeline import; importing
the tools/ packages changes nothing.
"""
import sys
from pathlib import Path

PIPELINE = str(Path(__file__).resolve().parents[1] / "pipeline")


def add_pipeline_to_path() -> None:
    """Put pipeline/ first on sys.path (once)."""
    if PIPELINE not in sys.path:
        sys.path.insert(0, PIPELINE)
