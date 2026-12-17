"""Every pipeline module a local stage's script imports (transitively, within pipeline/) is either
one of the stage's inputs in run.py (its scripts plus run.MOVED_CODE) or listed in NOT_INPUTS below.

A new module (a split, a new helper) fails this test until it is classified:
  * it holds code that used to live in one of the stage's listed inputs -> add it to
    run.MOVED_CODE[stage], so an edit to it still makes the stage stale;
  * otherwise -> add it to NOT_INPUTS[stage] (these were never inputs: meta/reviews/2026-12-17-tidy/
    PLAN.md, deferred P-17, decides whether they should become ones).
It also fails when a NOT_INPUTS entry is no longer imported, or is an input after all.

Run: python3 tests/pipeline/test_stage_inputs.py   (standard library only)
"""
import ast
import unittest
from pathlib import Path

from _lib import PIPELINE as PIPE, REAL_MATCH, ROOT  # noqa: E402  (also puts pipeline/ on sys.path)
import run as R  # noqa: E402

# Imported by the stage's scripts but deliberately not stage inputs (not inputs at 8ba2148, and no
# code moved into them from a listed input).
# Split out of config.py, which was never a stage input (config.py's CLI imports lineup_rules).
_CONFIG = {"config.py", "artefacts.py", "match_cli.py", "lineup_rules.py"}
NOT_INPUTS = {
    "activity": _CONFIG | {"geometry.py", "jsonio.py", "model.py", "overrides.py", "schema.py",
                           "score.py", "validation.py"},
    "rallies_local": _CONFIG | {"schema.py"},
    "astra_merge": _CONFIG - {"lineup_rules.py"} | {"astra.py", "astra_annotate.py", "media.py", "schema.py"},
    "ball": _CONFIG | {"ball_flight.py", "ball_verify.py", "geometry.py", "model.py", "overrides.py",
                       "score.py", "validation.py"},
    "shots": _CONFIG - {"lineup_rules.py"} | {"ball_flight.py", "court.py", "geometry.py", "model.py", "overrides.py",
                        "schema.py", "score.py", "validation.py"},
    # lineup_rules.py is an input of fuse, astra_merge and shots (MOVED_CODE: it holds their team rules)
    "fuse": _CONFIG - {"lineup_rules.py"},
}


def _module_file(parts, base=PIPE):
    for c in (base.joinpath(*parts).with_suffix(".py"), base.joinpath(*parts, "__init__.py")):
        if c.exists():
            return c
    return None


def imports_of(path: Path) -> set[Path]:
    """The pipeline/ files `path` imports (bare names resolve against pipeline/, as the stages
    run with pipeline/ on sys.path; relative imports against the package)."""
    out = set()
    for n in ast.walk(ast.parse(path.read_text())):
        if isinstance(n, ast.Import):
            mods = [(a.name.split("."), PIPE) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            base = PIPE
            if n.level:
                base = path.parent
                for _ in range(n.level - 1):
                    base = base.parent
            head = n.module.split(".") if n.module else []
            mods = [(head, base)] + [(head + [a.name], base) for a in n.names]
        else:
            continue
        for parts, base in mods:
            f = _module_file(parts, base) if parts else None
            if f is not None:
                out.add(f)
    return out


def closure(starts) -> set[Path]:
    seen, todo = set(), list(starts)
    while todo:
        p = todo.pop()
        if p not in seen:
            seen.add(p)
            todo += imports_of(p)
    return seen


def rel(p: Path) -> str:
    return str(p.relative_to(PIPE))


class StageInputs(unittest.TestCase):
    def test_imports_are_inputs_or_listed(self):
        checked = set()
        for st in R.stages(REAL_MATCH):
            scripts = [ROOT / i for i in st["inputs"]
                       if i.startswith("pipeline/") and i.endswith(".py") and "*" not in i]
            if not scripts:
                continue
            checked.add(st["name"])
            ins = {p.resolve() for p in R.expand(st["inputs"])}
            outside = {rel(p) for p in closure(s for s in scripts if s.exists()) if p.resolve() not in ins}
            listed = NOT_INPUTS.get(st["name"], set())
            self.assertEqual(sorted(outside - listed), [],
                             f"{st['name']}: imported but neither an input nor in NOT_INPUTS (see the docstring)")
            self.assertEqual(sorted(listed - outside), [],
                             f"{st['name']}: NOT_INPUTS entries that are not imported or are inputs")
        self.assertEqual(checked, set(NOT_INPUTS))

    def test_moved_code_files_exist(self):
        for stage, files in R.MOVED_CODE.items():
            for f in files:
                self.assertTrue((ROOT / f).is_file(), f"MOVED_CODE[{stage}]: {f}")


if __name__ == "__main__":
    unittest.main()
