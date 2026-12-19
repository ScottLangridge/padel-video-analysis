"""Tracked sources: the code in git is complete. The 2026-12-17 tidy-up found a module that the pipeline
imported but that had never been committed: the repo worked on one machine only.

* Python: every import in pipeline/, tools/, scripts/ and tests/ that resolves to a file in the repo
  (pipeline/ modules by bare name, `tools.x`, relative imports, a script's own folder) resolves to a file
  git tracks.
* JS: every relative import / require / new URL(..., import.meta.url) in web/js/, src/, scripts/ and tests/,
  and every /js/ and /css/ path in web/*.html, points at a file git tracks.
* Stage table: every repo file under pipeline/ that run.py lists as a stage input (models, the
  rallies_local model) is tracked.

Run: python3 tests/structure/test_tracked_sources.py
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
import fitness as F  # noqa: E402

sys.path.insert(0, str(F.PIPELINE))
from orchestrator.stage_table import stages  # noqa: E402

ROOT = F.ROOT
HTML_REF = re.compile(r"""(?:src|href)=["'](/(?:js|css)/[^"']+)["']""")


def fail_untracked(rep: F.Report, where: str, target: str) -> None:
    if (ROOT / target).exists():
        rep.fail(f"{where} uses {target}, which git does not track. Commit it (`git add {target}`), or the code "
                 "works on this machine only")
    else:
        rep.fail(f"{where} uses {target}, which does not exist. Fix the import or restore the file")


def check_python(rep: F.Report) -> None:
    """every in-repo Python import resolves to a tracked file"""
    tracked = F.tracked()
    n = 0
    for f in F.source_files(("pipeline", "tools", "scripts", "tests"), (".py",)):
        for line, parts, level in F.py_imports(ROOT / f):
            t = F.resolve_py(ROOT / f, parts, level)
            if t is None:
                continue
            n += 1
            if F.rel(t) not in tracked:
                fail_untracked(rep, f"{f}:{line}", F.rel(t))
    if n < 100:
        rep.fail(f"resolved only {n} in-repo Python imports: has the import layout changed? Update resolve_py()")


def check_js(rep: F.Report) -> None:
    """every relative JS import and every web/*.html script/style path points at a tracked file"""
    tracked = F.tracked()
    n = 0
    for f in F.source_files(("web/js", "src", "scripts", "tests"), F.JS_EXT):
        for line, spec in F.js_imports(ROOT / f):
            t = F.resolve_js(ROOT / f, spec)
            if t is None:
                continue
            n += 1
            if F.rel(t) not in tracked:
                fail_untracked(rep, f"{f}:{line}", F.rel(t))
    for f in F.source_files(("web",), (".html",)):
        src = (ROOT / f).read_text()
        for m in HTML_REF.finditer(src):
            n += 1
            t = "web" + m.group(1).split("?")[0]
            if t not in tracked:
                fail_untracked(rep, f"{f}:{src.count(chr(10), 0, m.start()) + 1}", t)
    if n < 100:
        rep.fail(f"resolved only {n} relative JS imports: has the import syntax changed? Update fitness.js_imports()")


def check_stage_inputs(rep: F.Report) -> None:
    """every pipeline/ file the stage table lists as an input is tracked"""
    tracked = F.tracked()
    for st in stages("synthetic"):
        for p in st["inputs"]:
            if p.startswith("pipeline/") and not any(c in p for c in "*?[") and p not in tracked:
                fail_untracked(rep, f"pipeline/run.py stage {st['name']} (input)", p)


if __name__ == "__main__":
    F.run("test_tracked_sources", [check_python, check_js, check_stage_inputs])
