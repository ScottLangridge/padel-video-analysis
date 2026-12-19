"""Layering: who may import whom. Rules that hold today and that the architecture relies on
(AGENTS.md "Layout", docs/WEB.md "Module map"):

Python
* py-tools: nothing in pipeline/ imports from tools/ (research tools; the pipeline never imports them).
* py-stage-packages: a stage's internal code is imported only by its own CLI and its own modules:
  pipeline/fusion/ by fuse.py, pipeline/player_tracking/ by players.py, the ball_*.py modules by ball.py
  and the other ball_*.py modules (tools/ball/ may: it is the ball stage's research kit). Readers of
  another stage's output use its reader module (player_tracks.py for players.json), not its internals.
* py-stage-scripts: a script that run.py's stage table runs (pipeline/<x>.py in a stage's commands) is not
  imported by another pipeline/ or tools/ module: importing a stage's CLI is how one stage ends up
  writing another stage's artefact.

JS (web/js/)
* js-analyses-pure: web/js/analyses/** (pure plugins, run in a Web Worker) uses no `document`, `window`,
  `localStorage` or `fetch(`, and imports nothing from views/, viewer/ or ui/.
* js-tabs: a tab module (a views/*.js file that views/registry.js imports) is imported only by
  registry.js: tabs never import each other.
* js-tab-helpers: a tab's private helper (another views/*.js file) serves one tab only, and views/kit/
  never imports from views/ outside kit/. Code two tabs need goes in views/kit/.

Exceptions: tests/structure/allowlist.json "layering", key "<rule> <importer> -> <imported>".
Run: python3 tests/structure/test_layering.py
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
import fitness as F  # noqa: E402

sys.path.insert(0, str(F.PIPELINE))
from orchestrator.stage_table import stages  # noqa: E402

ROOT = F.ROOT
PY_DIRS = ("pipeline", "tools")
PACKAGES = {"pipeline/fusion/": ["pipeline/fuse.py"], "pipeline/player_tracking/": ["pipeline/players.py"]}
BALL_FAMILY = re.compile(r"^pipeline/ball(_[a-z]+)?\.py$")
ANALYSES, VIEWS = "web/js/analyses/", "web/js/views/"
IMPURE = re.compile(r"(?<![\w$.])(document|window|localStorage)\b(?!\s*:)|(?<![\w$.])fetch\s*\(")
SYNTH = "synthetic"   # any match id works: the stage table's scripts do not depend on the match


class Rules:
    def __init__(self, rep: F.Report) -> None:
        self.rep, self.allow, self.used = rep, F.allowlist("layering"), set()

    def violation(self, rule: str, importer: str, line: int, imported: str, fix: str, verb: str = "imports") -> None:
        key = f"{rule} {importer} -> {imported}"
        if key in self.allow:
            self.used.add(key)
            return
        at = f"{importer}:{line}" if line else importer
        self.rep.fail(f"[{rule}] {at} {verb} {imported}. {fix}")

    def stale(self, prefix: str) -> None:
        for key in self.allow:
            if key.startswith(prefix + " ") and key not in self.used:
                self.rep.fail(f"{F.ALLOWLIST_REL} \"layering\" lists \"{key}\", which no longer happens. Remove the entry")


def py_edges():
    """(importer rel, line, imported rel) for every in-repo import in pipeline/ and tools/."""
    for f in F.source_files(PY_DIRS, (".py",)):
        seen = set()
        for line, parts, level in F.py_imports(ROOT / f):
            if level == 0 and parts[0] == "tools" and f.startswith("pipeline/"):
                yield f, line, "tools/" + "/".join(parts[1:])        # resolved or not: never allowed
                continue
            t = F.resolve_py(ROOT / f, parts, level)
            if t is None:
                continue
            t = F.rel(t)
            if t != f and (t, line) not in seen:
                seen.add((t, line))
                yield f, line, t


def stage_scripts() -> set[str]:
    out = set()
    for st in stages(SYNTH):
        for key in ("cmds", "prep", "pay", "post"):
            for cmd in st.get(key) or []:
                out |= {c for c in cmd if isinstance(c, str) and re.fullmatch(r"pipeline/\w+\.py", c)}
        if st.get("todo"):
            out |= {c for c in st["todo"] if re.fullmatch(r"pipeline/\w+\.py", c)}
    return out


def check_python(rep: F.Report) -> None:
    """pipeline/ never imports tools/; stage packages and stage scripts are imported only by their owner"""
    rules = Rules(rep)
    scripts = stage_scripts()
    if len(scripts) < 5:
        rep.fail(f"found only {sorted(scripts)} as stage scripts in stage_table.stages(): has the stage table changed shape? "
                 "Update stage_scripts() in this test")
    for f, line, t in py_edges():
        if f.startswith("pipeline/") and t.startswith("tools/"):
            rules.violation("py-tools", f, line, t, "The pipeline never imports the research tools: move what both "
                            "need into a pipeline/ module, and have the tool import that")
            continue
        for pkg, owners in PACKAGES.items():
            if t.startswith(pkg) and not f.startswith(pkg) and f not in owners:
                rules.violation("py-stage-packages", f, line, t, f"{pkg} is the internal code of {owners[0]}: import "
                                "the stage's output through a reader module (e.g. player_tracks.py for players.json, "
                                "or a new one next to it), or move the shared helper to a library module")
        if BALL_FAMILY.match(t) and f.startswith("pipeline/") and not BALL_FAMILY.match(f):
            rules.violation("py-stage-packages", f, line, t, "The ball_*.py modules are the ball stage's internals: read "
                            "ball.json through a reader module, or move the shared helper to a library module "
                            "(court.py, geometry.py)")
        if t in scripts and t != f:
            rules.violation("py-stage-scripts", f, line, t, f"{t} is a stage script (run.py runs it): move what "
                            "you need from it into a library module both import, so no stage runs another "
                            "stage's code")
    rules.stale("py-tools"); rules.stale("py-stage-packages"); rules.stale("py-stage-scripts")


def js_edges(prefix: str):
    """(importer rel, line, imported rel) for relative imports of the JS files under `prefix`."""
    for f in F.source_files((prefix,), F.JS_EXT):
        for line, spec in F.js_imports(ROOT / f):
            t = F.resolve_js(ROOT / f, spec)
            if t is not None:
                yield f, line, F.rel(t)


def check_analyses(rep: F.Report) -> None:
    """web/js/analyses/** uses no DOM, window, storage or network and imports no views/, viewer/, ui/"""
    rules = Rules(rep)
    for f in F.source_files((ANALYSES,), F.JS_EXT):
        code = F.js_code((ROOT / f).read_text())
        for m in IMPURE.finditer(code):
            line = code.count("\n", 0, m.start()) + 1
            rules.violation("js-analyses-pure", f, line, m.group(1) or "fetch",
                            "Analyses are pure functions of the match model (they run in a Web Worker): take the "
                            "value as an argument from the caller (a view, or analyses/client.js for loading) instead",
                            verb="uses the global")
    for f, line, t in js_edges(ANALYSES):
        if t.startswith(("web/js/views/", "web/js/viewer/", "web/js/ui/")):
            rules.violation("js-analyses-pure", f, line, t, "Analyses may not depend on the UI layers: move the shared "
                            "helper into web/js/analyses/common/ (or a top-level web/js/ module) and import it from both")
    rules.stale("js-analyses-pure")


def check_views(rep: F.Report) -> None:
    """tab modules are imported only by views/registry.js; tab helpers serve one tab; kit/ imports only kit/"""
    rules = Rules(rep)
    registry = VIEWS + "registry.js"
    edges = list(js_edges("web/js/"))
    tabs = {t for f, _, t in edges if f == registry and t.startswith(VIEWS) and "/kit/" not in t}
    if len(tabs) < 5:
        rep.fail(f"found only {sorted(tabs)} as tabs imported by {registry}: has the registry changed shape? "
                 "Update check_views() in this test")
    in_views = lambda p: p.startswith(VIEWS) and "/" not in p[len(VIEWS):]   # noqa: E731
    helpers = {f for f in F.source_files((VIEWS,), F.JS_EXT) if in_views(f)} - tabs - {registry}
    for f, line, t in edges:
        if t in tabs and f != registry:
            rules.violation("js-tabs", f, line, t, "Tabs never import each other: move the shared code into "
                            "web/js/views/kit/ and import it from both tabs")
        if f.startswith(VIEWS + "kit/") and in_views(t):
            rules.violation("js-tab-helpers", f, line, t, "views/kit/ is shared by every tab and may not depend on "
                            "one tab's files: move the code it needs into views/kit/")
    # each helper is reached (through other helpers) from one tab at most
    graph = {}
    for f, _, t in edges:
        graph.setdefault(f, set()).add(t)
    users = {h: set() for h in helpers}
    for tab in tabs:
        todo, seen = [tab], set()
        while todo:
            for t in graph.get(todo.pop(), ()):
                if t in helpers and t not in seen:
                    seen.add(t); todo.append(t); users[t].add(tab)
    for h, us in sorted(users.items()):
        if len(us) > 1:
            rules.violation("js-tab-helpers", " + ".join(sorted(us)), 0, h, "A tab's helper module is shared by "
                            "several tabs: move it into web/js/views/kit/")
    rules.stale("js-tabs"); rules.stale("js-tab-helpers")


if __name__ == "__main__":
    F.run("test_layering", [check_python, check_analyses, check_views])
