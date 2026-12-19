"""One writer per artefact: every file a pipeline stage writes has exactly one owning stage.

* declared: in run.py's stage table (orchestrator/stage_table.stages(m), for every match in data/), no two stages declare the
  same output (globs compared with fnmatch both ways).
* covered: every shared stage output in artefacts.ARTEFACTS is declared by exactly one stage, or is listed
  in tests/structure/allowlist.json "artefacts" (written by a person, a web page or a script outside the
  stage table), with the reason.
* direct writes: a pipeline/ module that writes an ARTEFACTS file directly
  (jsonio.write_json / write_text / .write_text / open(..., "w") on artefacts.artefact(m, "<name>") or on a
  local variable assigned from it in the same function) belongs to the code of the stage that declares
  it: code_deps.code_closure of the scripts that stage runs.

Not covered (a static test cannot see it): writes through paths built another way (data_dir / "x.json"),
and which subcommand of a script shared by two stages writes what (astra_merge.py runs in astra_overview
and astra_merge). The declared outputs are what run.py's caching relies on.
Run: python3 tests/structure/test_artefact_owners.py
"""
import ast
import fnmatch
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
import fitness as F  # noqa: E402

sys.path.insert(0, str(F.PIPELINE))
import artefacts  # noqa: E402
from orchestrator.code_deps import code_closure  # noqa: E402
from orchestrator.stage_table import stages  # noqa: E402

ROOT = F.ROOT
WRITERS = {"write_json", "write_text", "write_bytes"}
SCRIPT = re.compile(r"pipeline/\w+\.py")


def matches() -> list[str]:
    return sorted(p.name for p in (ROOT / "data").iterdir() if p.is_dir() and not p.name.startswith("zz-test-"))


def norm(p: str) -> str:
    """A declared output as a comparable absolute path string (work/ may be a symlink in a worktree)."""
    q = Path(p) if Path(p).is_absolute() else ROOT / p
    head = q.parent if any(c in q.name for c in "*?[") else q
    try:
        return str(head.resolve() / q.name) if head is not q else str(q.resolve())
    except OSError:
        return str(q)


def overlap(a: str, b: str) -> bool:
    return a == b or fnmatch.fnmatch(a, b) or fnmatch.fnmatch(b, a)


def check_declared(rep: F.Report) -> None:
    """no two stages of run.py's stage table declare the same output"""
    for m in matches():
        outs = [(st["name"], o, norm(o)) for st in stages(m) for o in st["outputs"]]
        for i, (s1, o1, n1) in enumerate(outs):
            for s2, o2, n2 in outs[i + 1:]:
                if s1 != s2 and overlap(n1, n2):
                    rep.fail(f"{m}: stages {s1} and {s2} both declare {o1} / {o2} as an output (pipeline/run.py "
                             "stages()). One stage owns each file: keep it in the stage whose code writes it, and "
                             "list it as an input of the other")


def owners(m: str) -> dict:
    """ARTEFACTS name -> [stages that declare it] for match m."""
    out = {name: [] for name in artefacts.ARTEFACTS}
    for st in stages(m):
        decl = [norm(o) for o in st["outputs"]]
        for name in artefacts.ARTEFACTS:
            if any(overlap(norm(artefacts.artefact_rel(m, name)), d) for d in decl):
                out[name].append(st["name"])
    return out


def check_covered(rep: F.Report) -> None:
    """every artefacts.ARTEFACTS output is declared by exactly one stage (or allowlisted with a reason)"""
    allow = F.allowlist("artefacts")
    for m in matches():
        for name, sts in owners(m).items():
            if len(sts) > 1:
                rep.fail(f"{m}: artefact {name!r} is declared by stages {sts}. Keep it in one stage (the one whose "
                         "code writes it)")
            elif not sts and name not in allow:
                rep.fail(f"{m}: artefact {name!r} ({artefacts.ARTEFACTS[name]}) is declared by no stage in "
                         "pipeline/orchestrator/stage_table.py stages(). Add it to the outputs of the stage that writes it, or, if no "
                         f"stage writes it (a person or a web page does), list it in {F.ALLOWLIST_REL} \"artefacts\" "
                         "with the reason")
            elif sts and name in allow:
                rep.fail(f"{F.ALLOWLIST_REL} \"artefacts\" lists {name!r}, which stage {sts[0]} now declares. "
                         "Remove the entry")
    for name in allow:
        if name not in artefacts.ARTEFACTS:
            rep.fail(f"{F.ALLOWLIST_REL} \"artefacts\" lists {name!r}, which is not in artefacts.ARTEFACTS. Remove it")


def _artefact_name(node) -> str | None:
    """'<name>' if node is artefacts.artefact(<m>, "<name>") / artefact(...) / artefact_rel(...)."""
    if isinstance(node, ast.Call) and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
        fn = node.func
        attr = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else None
        if attr in ("artefact", "artefact_rel") and isinstance(node.args[1].value, str):
            return node.args[1].value
    return None


def direct_writes(path: Path) -> list[tuple[int, str]]:
    """(line, artefact name) of the direct writes in a module (see the module docstring)."""
    tree = ast.parse(path.read_text())
    out = []
    scopes = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))] + [tree]
    for scope in scopes:
        names = {}
        for n in ast.walk(scope):
            if isinstance(n, ast.Assign) and (a := _artefact_name(n.value)):
                for t in n.targets:
                    if isinstance(t, ast.Name):
                        names[t.id] = a
                    elif isinstance(t, ast.Attribute):
                        names[ast.unparse(t)] = a
        target = lambda e: _artefact_name(e) or names.get(ast.unparse(e))   # noqa: E731
        for n in ast.walk(scope):
            if not isinstance(n, ast.Call):
                continue
            fn = n.func
            fname = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            a = target(n.args[0]) if fname in WRITERS and n.args else None   # jsonio.write_json(p, ...)
            if not a and fname in ("write_text", "write_bytes") and isinstance(fn, ast.Attribute):
                a = target(fn.value)                                    # p.write_text(...)
            if fname == "open" and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant) \
                    and any(c in str(n.args[1].value) for c in "wa"):
                a = a or target(n.args[0])                              # open(p, "w")
            if a:
                out.append((n.lineno, a))
    return sorted(set(out))


def check_direct_writes(rep: F.Report) -> None:
    """a module that writes an artefact directly is in the code of the stage that declares it"""
    m = matches()[0]
    own = owners(m)
    closures = {}
    for st in stages(m):
        scripts = {c for key in ("cmds", "prep", "pay", "post") for cmd in st.get(key) or [] for c in cmd
                   if isinstance(c, str) and SCRIPT.fullmatch(c)}
        if st.get("fn"):
            scripts.add("pipeline/run.py")                              # in-process stages (proxy, calibrate)
        closures[st["name"]] = {F.rel(p) for p in code_closure(*sorted(scripts))}
    allow = F.allowlist("artefacts")
    n_writes = 0
    for f in F.source_files(("pipeline",), (".py",)):
        for line, name in direct_writes(ROOT / f):
            n_writes += 1
            sts = own.get(name, [])
            if not sts:
                if name not in allow:
                    rep.fail(f"{f}:{line} writes artefact {name!r}, which no stage declares. Declare it as an "
                             "output of the stage that runs this code (pipeline/orchestrator/stage_table.py stages())")
                continue
            if f not in closures[sts[0]]:
                rep.fail(f"{f}:{line} writes artefact {name!r}, owned by stage {sts[0]}, but {f} is not part of "
                         f"that stage's code. Only the owning stage writes it: move the write into {sts[0]}'s "
                         "scripts, or make this stage write its own file")
    if n_writes < 4:
        rep.fail(f"found only {n_writes} direct artefact writes in pipeline/: has the write pattern changed? "
                 "Update direct_writes() in this test")


if __name__ == "__main__":
    F.run("test_artefact_owners", [check_declared, check_covered, check_direct_writes])
