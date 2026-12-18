"""Size budget: Python modules <= 800 lines, JS files <= 500 lines, in pipeline/, tools/, web/js/, src/,
scripts/ (tracked and new files). The 2026-12-17 tidy-up split files of 2,000+ lines; this keeps new ones
from growing back.

Files over budget today are listed in tests/structure/allowlist.json "size" with their line count as a
ceiling: a listed file may not grow past it, and once it shrinks by more than SLACK lines (or under the
budget) its entry must be lowered or removed, so the list only shrinks.

Run: python3 tests/structure/test_size.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
import fitness as F  # noqa: E402

DIRS = ("pipeline", "tools", "web/js", "src", "scripts")
BUDGET = {".py": 800, ".js": 500, ".mjs": 500, ".cjs": 500}
SLACK = 20   # a listed file this many lines under its ceiling must have the ceiling lowered


def lines(rel: str) -> int:
    return len((F.ROOT / rel).read_text().splitlines())


def check_budget(rep: F.Report) -> None:
    """every source file is within its budget or its allowlisted ceiling"""
    allow = F.allowlist("size")
    files = F.source_files(DIRS, tuple(BUDGET))
    for f in files:
        n, budget = lines(f), BUDGET[Path(f).suffix]
        entry = allow.get(f)
        if entry is None:
            if n > budget:
                rep.fail(f"{f}: {n} lines, over the {budget}-line budget for {Path(f).suffix} files. Split it into "
                         "modules by responsibility (as the 2026-12-17 tidy-up did: a CLI over a package); do not "
                         f"add it to {F.ALLOWLIST_REL}")
            continue
        ceiling = entry["max_lines"]
        if n > ceiling:
            rep.fail(f"{f}: {n} lines, over its allowlisted ceiling of {ceiling} (budget {budget}). It may not grow: "
                     "move code out of it (split it) until it is back under the ceiling")
        elif n <= budget:
            rep.fail(f"{f}: {n} lines, now within the {budget}-line budget. Remove its entry from "
                     f"{F.ALLOWLIST_REL} \"size\"")
        elif n < ceiling - SLACK:
            rep.fail(f"{f}: {n} lines, well under its ceiling of {ceiling}. Lower \"max_lines\" to {n} in "
                     f"{F.ALLOWLIST_REL} \"size\" (the ceiling only goes down)")
    for f in allow:
        if f not in files:
            rep.fail(f"{F.ALLOWLIST_REL} \"size\" lists {f}, which no longer exists. Remove the entry")


if __name__ == "__main__":
    F.run("test_size", [check_budget])
