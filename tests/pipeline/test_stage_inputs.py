"""run.py's stage inputs are complete: a stage whose code reads a file that is not one of its inputs
fails here.

* Code: orchestrator/code_deps.code_inputs derives a stage's code inputs from its scripts' imports (transitive, within
  pipeline/, function-level imports too). Checked on synthetic modules and on the real table.
* Data: every stage output (artefacts.ARTEFACTS), match_config.json and committed model file
  (pipeline/models/*, pipeline/*.json) that a stage's code reads must be an input or an output of
  that stage, or be listed in NOT_READ_BY_THE_STAGE with the reason. The reads are found statically:
  calls of artefacts.artefact / artefact_rel("<name>"), artefacts.overview / players_json, and
  calls of the library functions that read one of those (config.load reads match_config.json),
  followed through the library modules (LIBRARIES); file names in string constants for the models.

Run: python3 tests/pipeline/test_stage_inputs.py   (standard library only)
"""
import ast
import functools
import tempfile
import unittest
from pathlib import Path

from _lib import PIPELINE as PIPE, REAL_MATCH, ROOT  # noqa: E402  (also puts pipeline/ on sys.path)
import artefacts  # noqa: E402
from orchestrator import code_deps as CD  # noqa: E402
from orchestrator.common import rel  # noqa: E402
from orchestrator.stage_table import stages  # noqa: E402

# Modules of shared helpers: only the functions a stage calls count as its reads (their other
# functions serve other stages or CLIs). The same holds for another stage's script that a stage
# imports (a module with a __main__ block). Every other module in a stage's closure is the stage's
# own code, and every read in it counts.
LIBRARIES = {"artefacts.py", "config.py", "lineup_rules.py", "ball_config.py", "player_tracks.py",
             "match_cli.py", "jsonio.py", "media.py", "schema.py", "geometry.py", "model.py",
             "overrides.py", "validation.py", "score.py", "court.py", "end_types.py"}
MATCH_CONFIG = "match_config"

# Reads the static scan finds that are not inputs of the stage, with the reason.
NOT_READ_BY_THE_STAGE = {
    "rallies_local": {"match": "only `train` / `eval` read the fused rallies (labels)"},
    "fuse": {"rallies_local": "read only without annotations.json, and then it is an input"},
    "astra_endings": {MATCH_CONFIG: "Astra stages leave it out (stage_table.stages docstring)",
                      "ball": "only plan_redo (a manual redo) reads the flights"},
    "astra_annotate": {MATCH_CONFIG: "Astra stages leave it out (stage_table.stages docstring)"},
    "astra_overview": {MATCH_CONFIG: "Astra stages leave it out (stage_table.stages docstring)",
                       **{k: "the other subcommands of the shared scripts (plan, run, all)"
                          for k in ("players", "chunks", "annotations")}},
    "players": {"players": "its own output (the export step's resume check)"},
}
# Stages whose scripts the scan reads although run.py does not list their code (stage_table.stages docstring).
SCRIPTS = {"calibrate": ["pipeline/calibrate.py"], "players": ["pipeline/players.py"],
           "astra_overview": ["pipeline/astra_annotate.py", "pipeline/astra_merge.py"],
           "astra_annotate": ["pipeline/astra_annotate.py"], "astra_endings": ["pipeline/astra_endings.py"]}


def _aliases(tree) -> dict:
    """name in this module -> (module file, function name or None for the module itself)."""
    out = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                f = CD._module_file(a.name.split("."), PIPE)
                if f:
                    out[a.asname or a.name.split(".")[0]] = (f, None)
        elif isinstance(n, ast.ImportFrom) and not n.level and n.module:
            f = CD._module_file(n.module.split("."), PIPE)
            if f:
                for a in n.names:
                    out[a.asname or a.name] = (f, a.name)
    return out


@functools.lru_cache(maxsize=None)
def _parsed(f: Path):
    tree = ast.parse(f.read_text())
    funcs = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return tree, funcs, _aliases(tree)


def _call_reads(call: ast.Call, f: Path, stack) -> set:
    """What one call reads: artefact names and MATCH_CONFIG."""
    _, funcs, al = _parsed(f)
    fn = call.func
    if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id in al:
        target, name = al[fn.value.id][0], fn.attr
    elif isinstance(fn, ast.Name) and fn.id in al and al[fn.id][1]:
        target, name = al[fn.id]
    elif isinstance(fn, ast.Name) and fn.id in funcs:
        target, name = f, fn.id
    else:
        return set()
    if target.name == "artefacts.py" and name in ("artefact", "artefact_rel"):
        arg = call.args[1] if len(call.args) > 1 else None
        if isinstance(arg, ast.Constant) and arg.value in artefacts.ARTEFACTS:
            return {arg.value}
        return set()
    if target.name == "artefacts.py" and name == "overview":
        return {"overview"}
    if target.name == "artefacts.py" and name == "players_json":
        return {"players"}
    if target.name == "config.py" and name == "load":
        return {MATCH_CONFIG}
    if target.name in LIBRARIES or target == f:
        return _function_reads(target, name, stack)
    return set()


def _function_reads(f: Path, name: str, stack=()) -> set:
    key = (f, name)
    if key in stack:
        return set()
    funcs = _parsed(f)[1]
    if name not in funcs:
        return set()
    return set().union(*[_call_reads(c, f, stack + (key,)) for c in ast.walk(funcs[name])
                         if isinstance(c, ast.Call)])


def _is_cli(f: Path) -> bool:
    """Another stage's (or tool's) script: a stage that imports it uses some of its functions."""
    return 'if __name__ == "__main__"' in f.read_text()


def _model_files() -> dict:
    files = list((PIPE / "models").glob("*")) + list(PIPE.glob("*.json"))
    return {p.name: rel(p) for p in files if p.is_file()}


def stage_reads(scripts) -> dict:
    """{read: first file that reads it}. Calls count in the stage's own code; in LIBRARIES modules and
    in other stages' scripts only the functions the stage's code calls count. Model file names
    count anywhere in the closure."""
    out = {}
    models = _model_files()
    own = {(ROOT / s).resolve() for s in scripts}
    for f in CD.code_closure(*scripts):
        library = (f.parent == PIPE and f.name in LIBRARIES) or (f.resolve() not in own and _is_cli(f))
        tree = _parsed(f)[0]
        for n in ast.walk(tree):
            reads = set()
            if isinstance(n, ast.Call) and not library:
                reads = _call_reads(n, f, ())
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value in models:
                reads = {models[n.value]}
            for r in reads:
                out.setdefault(r, rel(f))
    return out


class CodeInputs(unittest.TestCase):
    def test_closure_follows_nested_and_relative_imports(self):
        with tempfile.TemporaryDirectory(dir=PIPE, prefix="zz_test_") as d:
            d = Path(d)
            pkg = d / "pkg"
            pkg.mkdir()
            (d / "entry.py").write_text("import json\n\ndef f():\n    import helper\n")
            (d / "helper.py").write_text("from pkg import inner\n")
            (pkg / "__init__.py").write_text("")
            (pkg / "inner.py").write_text("from . import deep\n")
            (pkg / "deep.py").write_text("x = 1\n")
            (d / "unused.py").write_text("")
            old = CD.PIPELINE_DIR
            CD.PIPELINE_DIR = d      # bare names resolve here, as pipeline/ for the real stages
            try:
                got = {p.relative_to(d).as_posix() for p in CD.code_closure.__wrapped__(rel(d / "entry.py"))}
            finally:
                CD.PIPELINE_DIR = old
            self.assertEqual(got, {"entry.py", "helper.py", "pkg/__init__.py", "pkg/inner.py", "pkg/deep.py"})

    def test_code_stages_list_their_whole_closure(self):
        for st in stages(REAL_MATCH):
            scripts = [i for i in st["inputs"] if i.startswith("pipeline/") and i.endswith(".py")]
            if not scripts:
                continue
            ins = set(st["inputs"])
            for s in scripts:
                missing = sorted(set(CD.code_inputs(s)) - ins)
                self.assertEqual(missing, [], f"{st['name']}: imported by {s} but not an input")


class DataInputs(unittest.TestCase):
    def test_reads_are_inputs(self):
        m = REAL_MATCH
        names = {MATCH_CONFIG: f"data/{m}/match_config.json",
                 **{k: artefacts.artefact_rel(m, k) for k in artefacts.ARTEFACTS}}
        for st in stages(m):
            scripts = SCRIPTS.get(st["name"]) or [i for i in st["inputs"]
                                                  if i.startswith("pipeline/") and i.endswith(".py")]
            if not scripts:
                continue      # proxy (ffmpeg only)
            have = set(st["inputs"]) | set(st["outputs"])
            allowed = NOT_READ_BY_THE_STAGE.get(st["name"], {})
            missing = {r: f for r, f in stage_reads(scripts).items()
                       if names.get(r, r) not in have and r not in allowed}
            with self.subTest(stage=st["name"]):
                self.assertEqual(missing, {}, f"{st['name']}: reads these (read -> by) but they are not inputs")

    def test_scan_finds_a_missing_input(self):
        """The check itself: drop players.json from ball's inputs and the scan must notice."""
        reads = stage_reads(["pipeline/ball.py"])
        self.assertIn("players", reads)
        self.assertIn(MATCH_CONFIG, reads)
        self.assertIn("pipeline/models/ball_verifier.pt", reads)

    def test_exemptions_are_still_read(self):
        for stage, ex in NOT_READ_BY_THE_STAGE.items():
            st = next(s for s in stages(REAL_MATCH) if s["name"] == stage)
            scripts = SCRIPTS.get(stage) or [i for i in st["inputs"] if i.startswith("pipeline/") and i.endswith(".py")]
            reads = stage_reads(scripts)
            for r in ex:
                self.assertIn(r, reads, f"NOT_READ_BY_THE_STAGE[{stage}][{r}] is no longer read: drop it")


if __name__ == "__main__":
    unittest.main()
