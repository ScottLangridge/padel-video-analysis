"""Shared by the orchestrator modules: the stages' Python, repo-relative paths, glob expansion.

Standard library only.
"""
from __future__ import annotations

import glob
import os
import sys
from pathlib import Path

from artefacts import ROOT

# The stages' Python: $PYTHON (the Docker image; exported by scripts/lib/python.sh), else this checkout's .venv,
# else this interpreter
PY = os.environ.get("PYTHON") or (str(ROOT / ".venv" / "bin" / "python") if (ROOT / ".venv" / "bin" / "python").exists()
                                  else sys.executable)
SYS = sys.executable


def rel(p) -> str:
    p = Path(p)
    try:
        return str(p.resolve().relative_to(ROOT)) if p.is_absolute() else str(p)
    except ValueError:
        return str(p)


def expand(patterns) -> list[Path]:
    out = []
    for p in patterns:
        full = ROOT / p
        if glob.has_magic(str(p)):
            out += [Path(x) for x in sorted(glob.glob(str(full)))]
        elif full.exists():
            out.append(full)
    return out
