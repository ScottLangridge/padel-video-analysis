"""Complexity: no Python function over the McCabe complexity limit in ruff.toml ([lint.mccabe]
max-complexity), except the functions over it today, each capped at its current complexity.

ruff's C901 rule computes the complexity (`ruff check . --select C901`, same files as the lint). It is not
in ruff.toml's `select`: the exceptions would then be per-file ignores, which exempt every function of a
file, present and future. Here they are per function (tests/structure/allowlist.json "complexity",
key "<file>::<function>", value {"max": <complexity>}): a listed function may not get more complex, and an
entry must be lowered or removed as soon as the function gets simpler, so the list only shrinks.

Run: python3 tests/structure/test_complexity.py   (skipped when ruff is not installed, like the lint suite)
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
import fitness as F  # noqa: E402

ROOT = F.ROOT
MSG = re.compile(r"^`(?P<name>[^`]+)` is too complex \((?P<n>\d+) > (?P<limit>\d+)\)$")


def ruff() -> str | None:
    main = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                          capture_output=True, text=True).stdout.strip()
    py = os.environ.get("PYTHON")   # next to $PYTHON first, as scripts/test.sh
    for p in (Path(py).parent / "ruff" if py else None, ROOT / ".venv/bin/ruff",
              Path(main).parent / ".venv/bin/ruff" if main else None):
        if p and p.is_file():
            return str(p)
    return shutil.which("ruff")


def limit() -> int:
    m = re.search(r"^\[lint\.mccabe\][^\[]*?^max-complexity\s*=\s*(\d+)", (ROOT / "ruff.toml").read_text(), re.M | re.S)
    return int(m.group(1)) if m else 0


def main() -> int:
    exe = ruff()
    if not exe:
        print("SKIP: ruff not installed (pip install -r requirements-dev.txt)")
        return 77
    rep = F.Report("test_complexity")
    lim = limit()
    if not lim:
        rep.fail("ruff.toml has no [lint.mccabe] max-complexity: restore it (this test reads the limit from there)")
        return rep.finish()
    out = subprocess.run([exe, "check", ".", "--select", "C901", "--output-format", "json", "--exit-zero"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    found = {}
    for d in json.loads(out):
        m = MSG.match(d["message"])
        if not m:
            rep.fail(f"unexpected ruff C901 message {d['message']!r}: update MSG in this test")
            continue
        key = f"{F.rel(Path(d['filename']))}::{m['name']}"
        found[key] = (max(int(m["n"]), found.get(key, (0,))[0]), d["location"]["row"])
    allow = F.allowlist("complexity")
    for key, (n, row) in sorted(found.items()):
        f, name = key.split("::")
        ceiling = allow.get(key, {}).get("max")
        if ceiling is None:
            rep.fail(f"{f}:{row} `{name}` has McCabe complexity {n}, over the limit of {lim} (ruff.toml "
                     "[lint.mccabe]). Split it into smaller functions (one per case or step); do not raise the "
                     "limit or allowlist new code")
        elif n > ceiling:
            rep.fail(f"{f}:{row} `{name}` has complexity {n}, over its allowlisted ceiling of {ceiling}. It may not "
                     "get more complex: move the new branches into a helper function")
        elif n < ceiling:
            rep.fail(f"{f}:{row} `{name}` is now complexity {n}, under its ceiling of {ceiling}. Lower \"max\" to "
                     f"{n} for \"{key}\" in {F.ALLOWLIST_REL} \"complexity\" (the ceiling only goes down)")
    for key in allow:
        if key not in found:
            rep.fail(f"{F.ALLOWLIST_REL} \"complexity\" lists \"{key}\", which is no longer over the limit of {lim} "
                     "(or no longer exists). Remove the entry")
    if not rep.fails:
        rep.ok(f"{len(found)} functions over complexity {lim}, each at or under its allowlisted ceiling")
    return rep.finish()


if __name__ == "__main__":
    sys.exit(main())
