"""Shared helpers for the Python tests in tests/pipeline/.

A test runs as a script (`python tests/pipeline/test_x.py`), so its own folder is on sys.path and
`from _lib import ROOT` works. Importing this module also puts pipeline/ on sys.path, so the test
can then import the stage modules directly. scripts/test.sh runs only test_*.py, so this file is
never run as a suite.

Exit-code convention (scripts/test.sh): 0 = passed, 77 = skipped (the inputs it needs are absent,
e.g. the gitignored work/ folder on a fresh clone), anything else = failed. A suite that runs but
skips one part prints a line that starts with "SKIP:"; test.sh then reports it as a partial skip.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "pipeline"
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

REAL_MATCH = "court7_2026-12-16"   # the real match: data/<id>/ and work/<id>/ are local only (gitignored)
TEMP_PREFIX = "zz-test-"            # temporary match folders that tests create under data/ and work/
SKIPPED = 77                        # exit code: the whole suite was skipped


def skip(why: str) -> int:
    """Report a skipped suite; `return skip(...)` from main() (or sys.exit it)."""
    print(f"SKIP: {why}")
    return SKIPPED


def skip_part(why: str) -> None:
    """Report one skipped part of a suite that otherwise runs."""
    print(f"  SKIP: {why}")


class Checks:
    """Counting assertions: check(cond, msg) records a failure without stopping the suite."""

    def __init__(self) -> None:
        self.fails = 0

    def __call__(self, cond, msg) -> None:
        if not cond:
            self.fails += 1
            print("  FAIL", msg)
