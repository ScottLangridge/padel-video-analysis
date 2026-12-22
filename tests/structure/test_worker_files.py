"""One writer per worker file: the files of the unattended worker and of the run bookkeeping
(docs/WORKER.md) are each written by one module, through its path helper:

  work/<m>/job.json                 jobs/state.py        (job_path)
  work/_queue/worker.json           jobs/runner.py       (worker_file)
  work/_queue/rates.json            jobs/eta.py          (rates_file)
  work/_queue/requests.jsonl        jobs/requests.py     (request_log)
  work/<m>/astra_approval.json      orchestrator/astra_approval.py (astra_approval.path)
  work/<m>/progress/_run.json       orchestrator/run_record.py     (run_record.path)
  work/<m>/progress/<stage>.json    progress.py          (progress.path; the stage calls progress.report)

A write is jsonio.write_json / write_text / .write_text / open(..., "w" or "a") whose target is a call
of the helper or a local name assigned from one in the same function (as test_artefact_owners.py).
Request files (work/_queue/requests/) are written by any client through jobs/requests.submit (and by
the web app); not covered here.
Run: python3 tests/structure/test_worker_files.py
"""
import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
import fitness as F  # noqa: E402

ROOT = F.ROOT
OWNERS = {"job_path": "pipeline/jobs/state.py", "worker_file": "pipeline/jobs/runner.py",
          "rates_file": "pipeline/jobs/eta.py", "request_log": "pipeline/jobs/requests.py",
          "astra_approval.path": "pipeline/orchestrator/astra_approval.py",
          "run_record.path": "pipeline/orchestrator/run_record.py", "progress.path": "pipeline/progress.py"}
WRITERS = {"write_json", "write_text", "write_bytes"}


def helper(e: ast.AST, here: str) -> str | None:
    """The OWNERS key of a call expression `e`, else None (a bare path() call names its own module's file)."""
    if not isinstance(e, ast.Call):
        return None
    name = ast.unparse(e.func)
    if name in OWNERS:
        return name
    if name == "path":
        return next((k for k, f in OWNERS.items() if f == here and k.endswith(".path")), None)
    return None


def writes(f: str) -> list[tuple[int, str]]:
    tree = ast.parse((ROOT / f).read_text())
    out = []
    for scope in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))] + [tree]:
        names = {t.id: h for n in ast.walk(scope) if isinstance(n, ast.Assign) and (h := helper(n.value, f))
                 for t in n.targets if isinstance(t, ast.Name)}
        target = lambda e: helper(e, f) or (names.get(e.id) if isinstance(e, ast.Name) else None)   # noqa: E731
        for n in ast.walk(scope):
            if not isinstance(n, ast.Call):
                continue
            fn = n.func
            fname = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            h = target(n.args[0]) if fname in WRITERS and n.args else None
            if not h and fname in ("write_text", "write_bytes") and isinstance(fn, ast.Attribute):
                h = target(fn.value)
            if fname == "open" and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant) \
                    and any(c in str(n.args[1].value) for c in "wa"):
                h = h or target(n.args[0])
            if h:
                out.append((n.lineno, h))
    return sorted(set(out))


def check_writers(rep: F.Report) -> None:
    """each worker file is written only by its owner module"""
    seen = set()
    for f in F.source_files(("pipeline", "tools", "scripts"), (".py",)):
        for line, h in writes(f):
            seen.add(h)
            if OWNERS[h] != f:
                rep.fail(f"{f}:{line} writes the file of {h}(), which only {OWNERS[h]} writes (one writer per "
                         "file, docs/WORKER.md). Call the owner's function instead (e.g. jobs/state.save, "
                         "astra_approval.save, progress.report)")
    missing = set(OWNERS) - seen
    if missing:
        rep.fail(f"no write found for {sorted(missing)}: has the write pattern changed? Update writes() in this test")


if __name__ == "__main__":
    F.run("test_worker_files", [check_writers])
