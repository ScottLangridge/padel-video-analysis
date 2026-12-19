"""A stage's code inputs are derived, not hand-listed: its scripts plus every pipeline/ module they
import, transitively (code_inputs).

Standard library only.
"""
from __future__ import annotations

import ast
import functools
from pathlib import Path

from artefacts import ROOT

from .common import rel

PIPELINE_DIR = ROOT / "pipeline"


def _module_file(parts: list[str], base: Path) -> Path | None:
    for c in (base.joinpath(*parts).with_suffix(".py"), base.joinpath(*parts, "__init__.py")):
        if c.is_file():
            return c
    return None


def imports_of(path: Path) -> set[Path]:
    """The pipeline/ files `path` imports, anywhere in the file (function-level imports too). Bare
    names resolve against pipeline/ (the stages run with it on sys.path), relative imports against
    the package; anything else (the standard library, numpy, ...) is ignored."""
    out = set()
    for n in ast.walk(ast.parse(path.read_text())):
        if isinstance(n, ast.Import):
            mods = [(a.name.split("."), PIPELINE_DIR) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            base = PIPELINE_DIR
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


@functools.lru_cache(maxsize=None)
def code_closure(*scripts: str) -> tuple[Path, ...]:
    """The scripts (repo-relative) and every pipeline/ module they import, transitively, sorted."""
    seen: set[Path] = set()
    todo = [ROOT / s for s in scripts]
    while todo:
        f = todo.pop()
        if f not in seen and f.is_file():
            seen.add(f)
            todo += imports_of(f)
    return tuple(sorted(seen))


def code_inputs(*scripts: str) -> list[str]:
    """code_closure as repo-relative paths, for a stage's inputs."""
    return [rel(f) for f in code_closure(*scripts)]
