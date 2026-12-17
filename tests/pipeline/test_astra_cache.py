"""Zero-credit gate for the Astra layer: cache keys, "already answered" decisions and the exact
calls the run loops would make. Nothing here can reach codex, and nothing is written to disk.

1. Keys. For every cached answer that a run loop can reach (the chunk, endings and adjudication
   tag files under work/<m>/astra/, the rejected chunk answer, and the two literal overview calls
   and the visual-QA calls that only `ask`'s own cache protects), the call path of the run loop is
   driven in dry mode with the cache lookup made to miss. The key it computes (or its legacy key)
   must be the stored one. Clip files are made to look missing, so the ffmpeg argv of every clip
   build is recorded too (ffmpeg is never run).
2. Commands. Every overview/plan/todo/status/run/merge/build/stills command of the Astra stages
   (and hits_audit sample/eval/fit) runs in-process with codex, ffmpeg and every file write
   stubbed. No call may be attempted, `todo` must be empty for every job, and the real tag,
   plan and output files must be untouched.

Snapshot mode, for refactors that must not change behaviour:
  --record PATH  save everything observed (keys, prompt texts, ask arguments, stdout, the content
                 each command would write, ffmpeg argv) to PATH (+ PATH.d/ with full texts)
  --check PATH   compare with a recorded snapshot; exit 1 on any difference
Timestamps and the repository root are normalised, so a worktree compares with the main checkout.

Needs work/court7_2026-12-16/astra/ (cached answers, gitignored); skips without it.
Run: .venv/bin/python tests/pipeline/test_astra_cache.py [--record PATH | --check PATH]
"""
from __future__ import annotations

import argparse
import builtins
import contextlib
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
MATCH = "court7_2026-12-16"
WORK = ROOT / "work" / MATCH / "astra"
DATA = ROOT / "data" / MATCH / "astra"
# In a git worktree work/ is a symlink to the main checkout's; astra._rel() resolves symlinks, so
# keys that hash a source path are only reproducible relative to the real root.
REAL_ROOT = (ROOT / "work").resolve().parent
VISUAL_QA = ROOT / "meta/reviews/2026-12-17-astra-visual-qa"

_TS = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d)?")


def norm(s: str) -> str:
    for r in sorted({str(ROOT), str(REAL_ROOT)}, key=len, reverse=True):
        s = s.replace(r, "<ROOT>")
    return _TS.sub("<TS>", s)


def sha(s: str | bytes) -> str:
    return hashlib.sha256(s.encode() if isinstance(s, str) else s).hexdigest()[:16]


# ----------------------------------------------------------------------------- sandbox
class Sandbox:
    """Patches file writes (kept in memory), subprocess (codex refused, ffmpeg recorded, ffprobe
    -count_frames faked) and astra's cache lookup (optionally forced to miss)."""

    def __init__(self, miss_cache: bool = False, force_missing=None):
        self.files: dict[str, str | bytes] = {}
        self.appends: dict[str, str] = {}
        self.deleted: set[str] = set()
        self.redirect: dict[str, str] = {}   # virtual path -> real file moved there (rename)
        self.forcing = True                  # force_missing applies (off for legacy-clip items)
        self.ops: list[list[str]] = []
        self.argv: list[list[str]] = []
        self.codex: list[list[str]] = []
        self.lookups: list[str] = []
        self.miss_cache = miss_cache
        self.force_missing = force_missing or (lambda p: False)
        self.count_frames = None
        self._undo = []

    @staticmethod
    def key(p) -> str:
        return os.path.abspath(os.fspath(p))

    def _patch(self, obj, name, new):
        self._undo.append((obj, name, getattr(obj, name)))
        setattr(obj, name, new)

    # virtual file system ------------------------------------------------------------
    def write(self, p, data):
        k = self.key(p)
        self.files[k] = data
        self.deleted.discard(k)
        self.ops.append(["write", norm(k)])

    def move(self, src, dst):
        s, d = self.key(src), self.key(dst)
        if s in self.files:      # write + rename (an atomic write) is logged as a write of the target
            self.files[d] = self.files.pop(s)
            self.ops.remove(["write", norm(s)])
            self.ops.append(["write", norm(d)])
        else:
            self.ops.append(["move", norm(s), norm(d)])
            self.redirect[d] = self.redirect.pop(s, s)
        self.deleted.add(s)
        self.deleted.discard(d)

    def delete(self, p):
        k = self.key(p)
        self.ops.append(["delete", norm(k)])
        self.files.pop(k, None)
        self.deleted.add(k)

    def open(self, orig, file, mode="r", *a, **kw):
        if isinstance(file, int):
            return orig(file, mode, *a, **kw)
        k = self.key(file)
        sb = self
        if any(c in mode for c in "wax+"):
            binary = "b" in mode

            class Sink(io.BytesIO if binary else io.StringIO):
                def close(self):
                    if not self.closed:
                        data = self.getvalue()
                        if "a" in mode:
                            sb.appends[k] = sb.appends.get(k, "" if not binary else b"") + data
                            sb.ops.append(["append", norm(k)])
                        else:
                            sb.write(k, data)
                    super().close()
            return Sink()
        if k in self.files:
            v = self.files[k]
            return io.BytesIO(v if isinstance(v, bytes) else v.encode()) if "b" in mode else \
                io.StringIO(v if isinstance(v, str) else v.decode())
        if k in self.deleted:
            raise FileNotFoundError(k)
        return orig(self.redirect.get(k, file), mode, *a, **kw)

    def run(self, args, *a, **kw):
        argv = [str(x) for x in args] if not isinstance(args, str) else [args]
        tool = Path(argv[0]).name
        if tool == "codex":
            self.codex.append([norm(x) for x in argv[:-1]])
            raise AssertionError("an Astra (codex) call was attempted")
        self.argv.append([norm(x) for x in argv])
        if tool == "ffprobe" and "-count_frames" in argv:
            return subprocess.CompletedProcess(argv, 0, f"{self.count_frames}\n", "")
        if tool == "ffprobe":
            return self._orig_run(args, *a, **kw)
        if tool == "ffmpeg":
            return subprocess.CompletedProcess(argv, 0, "" if kw.get("text") else b"", "" if kw.get("text") else b"")
        raise AssertionError(f"unexpected subprocess {argv[:3]}")

    def __enter__(self):
        import astra
        sb, P = self, pathlib.Path
        o = {n: getattr(P, n) for n in ("write_text", "write_bytes", "read_text", "read_bytes", "exists",
                                         "is_file", "open", "mkdir", "rename", "replace", "unlink", "touch")}
        orig_open = builtins.open

        def read_text(p, *a, **kw):
            k = sb.key(p)
            if k in sb.files:
                v = sb.files[k]
                return v if isinstance(v, str) else v.decode()
            if k in sb.deleted:
                raise FileNotFoundError(k)
            enc = kw.get("encoding") or (a[0] if a else None)
            with orig_open(sb.redirect.get(k, p), encoding=enc) as f:
                return f.read()

        def read_bytes(p):
            k = sb.key(p)
            if k in sb.files:
                v = sb.files[k]
                return v if isinstance(v, bytes) else v.encode()
            if k in sb.deleted:
                raise FileNotFoundError(k)
            with orig_open(sb.redirect.get(k, p), "rb") as f:
                return f.read()

        def exists(p, *a, **kw):
            k = sb.key(p)
            if k in sb.files or k in sb.redirect:
                return True
            if k in sb.deleted or (sb.forcing and sb.force_missing(k)):
                return False
            return o["exists"](p, *a, **kw)

        def is_file(p, *a, **kw):
            k = sb.key(p)
            if k in sb.files or k in sb.redirect:
                return True
            if k in sb.deleted or (sb.forcing and sb.force_missing(k)):
                return False
            return o["is_file"](p, *a, **kw)

        def mkdir(p, *a, **kw):
            if not o["exists"](p):
                sb.ops.append(["mkdir", norm(sb.key(p))])

        self._patch(P, "write_text", lambda p, data, *a, **kw: sb.write(p, data) or len(data))
        self._patch(P, "write_bytes", lambda p, data: sb.write(p, bytes(data)) or len(data))
        self._patch(P, "read_text", read_text)
        self._patch(P, "read_bytes", read_bytes)
        self._patch(P, "exists", exists)
        self._patch(P, "is_file", is_file)
        self._patch(P, "open", lambda p, mode="r", *a, **kw: sb.open(orig_open, p, mode, *a, **kw))
        self._patch(P, "mkdir", mkdir)
        self._patch(P, "rename", lambda p, t: sb.move(p, t) or P(t))
        self._patch(P, "replace", lambda p, t: sb.move(p, t) or P(t))
        self._patch(P, "unlink", lambda p, missing_ok=False: sb.delete(p))
        self._patch(P, "touch", lambda p, *a, **kw: sb.write(p, ""))
        self._patch(builtins, "open", lambda f, mode="r", *a, **kw: sb.open(orig_open, f, mode, *a, **kw))
        self._patch(os, "replace", lambda s, d, **kw: sb.move(s, d))
        self._patch(os, "rename", lambda s, d, **kw: sb.move(s, d))
        self._patch(os, "remove", lambda p, **kw: sb.delete(p))
        self._patch(os, "unlink", lambda p, **kw: sb.delete(p))
        for n in ("copy", "copy2", "copyfile", "move", "rmtree"):
            self._patch(shutil, n, lambda *a, _n=n, **kw: sb.ops.append([_n, *map(norm, map(str, a))]))
        self._orig_run = subprocess.run
        self._patch(subprocess, "run", self.run)
        orig_popen = subprocess.Popen

        def popen(args, *a, **kw):    # subprocess.run's own Popen: only the real ffprobe gets here
            if Path(str(args[0])).name != "ffprobe":
                raise AssertionError(f"unexpected subprocess.Popen {args[:3]}")
            return orig_popen(args, *a, **kw)
        self._patch(subprocess, "Popen", popen)
        for n in ("check_output", "check_call", "call"):
            self._patch(subprocess, n, lambda *a, _n=n, **kw: (_ for _ in ()).throw(
                AssertionError(f"unexpected subprocess.{_n} {a[:1]}")))
        orig_cached = astra._cached

        def cached(cdir, *a, **kw):
            sb.lookups.append(Path(cdir).name)
            return None if sb.miss_cache else orig_cached(cdir, *a, **kw)
        self._patch(astra, "_cached", cached)
        self._patch(astra, "_call", lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("astra._call reached: an Astra call was attempted")))
        self._patch(astra, "ROOT", REAL_ROOT)
        return self

    def __exit__(self, *exc):
        for obj, name, val in reversed(self._undo):
            setattr(obj, name, val)
        return False


class AskSpy:
    """Wraps astra.ask: records each call's arguments; with force_dry every call is a dry run."""

    def __init__(self, force_dry: bool):
        import astra
        self.astra, self.force_dry, self.calls = astra, force_dry, []

    def __enter__(self):
        self.orig = self.astra.ask

        def ask(match, task, schema, **kw):
            if self.force_dry:
                kw["dry_run"] = True
            rec = {"match": match, "task_sha": sha(task), "schema_sha": sha(json.dumps(schema, sort_keys=True)),
                   "kw": json.loads(json.dumps({k: norm(str(v)) if isinstance(v, Path) else v
                                                for k, v in kw.items() if k != "meta"})),
                   "meta": json.loads(norm(json.dumps(kw.get("meta")))), "_task": task}
            self.calls.append(rec)
            r = self.orig(match, task, schema, **kw)
            rec["result"] = {"key": r.get("key"), "cached": r.get("cached"), "dry_run": r.get("dry_run"),
                             "status": r.get("status")}
            return r
        self.astra.ask = ask
        return self

    def __exit__(self, *exc):
        self.astra.ask = self.orig
        return False


# ----------------------------------------------------------------------------- items (keys)
# One entry per cached answer: (label, stored tag file, thunk that runs the run loop's call path).
# Adapter layer: this is the only part that follows refactors of the stage modules' API.

def chunk_items():
    import astra_annotate as A
    m = A.Match(MATCH)
    chunks = json.loads((m.data / "chunks.json").read_text())["chunks"]
    out = []
    for c in chunks:
        for v in A.PROMPTS:
            p = A.answer_path(m, c, v)
            if p:
                out.append((f"chunk {c['id']} {v}", p, lambda c=c, v=v: A.run_chunk(m, c, v)))
    for p in sorted(WORK.glob("rejected/*/chunk_*.json")):
        r = json.loads(p.read_text())
        v = p.stem.rsplit("_", 1)[1]
        c = next(c for c in chunks if abs(c["start_s"] - r["offset_s"]) < 1e-6
                 and abs(c["dur_s"] - (r["view"]["end"] - r["view"]["start"])) < 1e-6)
        out.append((f"rejected chunk {c['id']} {v}", p, lambda c=c, v=v: A.run_chunk(m, c, v)))
    return out


def endings_items(sb):
    import astra_endings as E
    m = E.Match(MATCH)
    out = []
    for b in E.load_plan(m)["batches"]:
        for v in E.PROMPTS:
            if E.cached_result(m, b, v):
                def go(b=b, v=v):
                    sb.count_frames = b["frames"]
                    return E.run_batch(m, b, v)
                out.append((f"endings {b['id']} {v}", WORK / f"endings_{b['id']}_{v}.json", go))
    return out


def adjudication_items(sb):
    import astra_adjudicate as D
    m = D.Match(MATCH)
    out = []
    for _, rnd in sorted(D.ROUNDS.items()):
        for b in rnd.plan(m):
            if D.result(m, b, rnd.version):
                def go(b=b, rnd=rnd):
                    sb.count_frames = b["frames"]
                    return D.run_batch(m, b, rnd)
                out.append((f"adjudication {b['id']}", WORK / f"adjudication_{b['id']}_{rnd.version}.json", go))
    return out


def literal_items():
    """Calls protected only by ask()'s own cache: the court7 overview (sent as literal prompts,
    before the templates existed) and the visual-QA script (meta/reviews/.../run.py)."""
    import astra
    out = []
    schema = json.loads((DATA / "prompts/overview_schema.json").read_text())
    for k in (1, 2):
        tag = WORK / f"overview_{k}.json"
        r = json.loads(tag.read_text())
        v = r["view"]
        out.append((f"overview {k}", tag, lambda k=k, r=r, v=v: astra.ask(
            MATCH, (DATA / f"prompts/overview_{k}.txt").read_text(), schema, start=r["offset_s"],
            dur=v["end"], clip_height=240, fps=v["fps"], res=v["res"], modalities=tuple(v["modalities"]),
            effort=r["effort"], tag=f"overview_{k}")))
    cfg = {"1": ("astra_viewer_condensed.webm", "p1.txt", 27.04, 600, 51.7e6),
           "2": ("astra_viewer_vs_replay.webm", "p2.txt", 42.52, 480, 31.5e6)}
    for which, (clip, pf, dur, res, est) in cfg.items():
        tag, clip = WORK / f"visual_qa_{which}.json", ROOT / "work/qa" / clip
        if not (tag.exists() and clip.exists()):
            continue
        out.append((f"visual_qa {which}", tag, lambda pf=pf, dur=dur, res=res, est=est, clip=clip, which=which: astra.ask(
            MATCH, (VISUAL_QA / pf).read_text(), json.loads((VISUAL_QA / "schema.json").read_text()), start=0,
            dur=dur, fps=2, res=res, clip=clip, payload_est=est, tag=f"visual_qa_{which}")))
    return out


CLIP_DIRS = re.compile(r"/astra/(clips|endings/(clips|segments|png)|adjudication/(clips|segments|png))/")


def run_items() -> tuple[list[dict], list[str]]:
    """Drive every item's call path (dry run, cache forced to miss, clips forced to rebuild)."""
    records, failures = [], []
    with Sandbox(miss_cache=True, force_missing=lambda k: bool(CLIP_DIRS.search(k))) as sb:
        items = chunk_items() + endings_items(sb) + adjudication_items(sb) + literal_items()
        for label, tag, thunk in items:
            stored = json.loads(tag.read_text())["key"]
            sb.lookups, sb.argv, n_ops = [], [], len(sb.ops)
            sb.forcing = not label.startswith("overview")    # their clips have legacy names: renamed, not cut
            with AskSpy(force_dry=True) as spy, contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()):
                thunk()
            written = {op[1]: sha(norm(str(sb.files[sb.key(op[1].replace("<ROOT>", str(ROOT)))])))
                       for op in sb.ops[n_ops:] if op[0] == "write"}
            call = spy.calls[-1]
            hit = sb.lookups.index(stored) if stored in sb.lookups else None
            if hit is None:
                failures.append(f"{label}: stored key {stored} not among the computed keys {sb.lookups}")
            records.append({"label": label, "tag": norm(str(tag)), "stored_key": stored, "lookups": sb.lookups,
                            "match": ["key", "legacy_key"][hit] if hit is not None else None,
                            "ask": {k: v for k, v in call.items() if k != "_task"}, "_task": call["_task"],
                            "dry_run_stdout_sha": sha(norm(out.getvalue())), "argv": sb.argv,
                            "ops": sb.ops[n_ops:], "writes": written})
        if sb.codex:
            failures.append(f"codex invoked: {sb.codex}")
    return records, failures


# ----------------------------------------------------------------------------- commands
COMMANDS = [
    ("astra_annotate", ["overview"]), ("astra_annotate", ["overview", "--dry-run"]),
    ("astra_annotate", ["plan"]), ("astra_annotate", ["status"]), ("astra_annotate", ["todo"]),
    ("astra_annotate", ["todo", "--upgrade"]), ("astra_annotate", ["todo", "--version", "v2"]),
    ("astra_annotate", ["run"]), ("astra_annotate", ["run", "--only", "c01,c16"]),
    ("astra_merge", ["all"]),
    ("astra_endings", ["plan"]), ("astra_endings", ["plan-redo"]), ("astra_endings", ["build", "--only", "e01,e21"]),
    ("astra_endings", ["estimate"]), ("astra_endings", ["todo"]), ("astra_endings", ["status"]),
    ("astra_endings", ["merge"]), ("astra_endings", ["run"]), ("astra_endings", ["run", "--dry-run"]),
    ("astra_endings", ["stills", "--rallies", "r003,r057"]),
    ("astra_adjudicate", ["plan"]), ("astra_adjudicate", ["merge"]), ("astra_adjudicate", ["run"]),
    ("astra_adjudicate", ["run", "--dry-run"]), ("astra_adjudicate", ["plan", "--round", "2"]),
    ("astra_adjudicate", ["merge", "--round", "2"]), ("astra_adjudicate", ["run", "--round", "2"]),
    ("astra_adjudicate", ["run", "--round", "2", "--dry-run"]),
    ("hits_audit", ["sample"]), ("hits_audit", ["eval"]), ("hits_audit", ["fit"]),
    # fresh plans (their inputs made to look missing) and a redo plan: windows, packing, layout
    ("astra_endings", ["plan"], ("/astra/endings/plan.json",)),
    ("astra_endings", ["plan-redo", "--rallies", "r003,r057,r140,r186"]),
    ("astra_adjudicate", ["plan", "--round", "2"], ("/astra/adjudication/round2_targets.json",)),
]
TODO_EMPTY = {("astra_annotate", ("todo",)), ("astra_annotate", ("todo", "--version", "v2")),
              ("astra_endings", ("todo",))}


def run_command(mod: str, args: list[str], missing: tuple[str, ...] = ()) -> dict:
    import importlib
    module = importlib.import_module(mod)
    with Sandbox(force_missing=lambda k: k.endswith(missing) if missing else False) as sb, \
            AskSpy(force_dry=False) as spy:
        out, err = io.StringIO(), io.StringIO()
        old_argv, rc, exc = sys.argv, None, None
        sys.argv = [f"pipeline/{mod}.py", *args, "--match", MATCH]
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = module.main()
        except SystemExit as e:
            rc, exc = e.code, f"SystemExit({e.code!r})"
        except Exception as e:  # noqa: BLE001  (recorded and compared, not hidden)
            exc = f"{type(e).__name__}: {e}"
        finally:
            sys.argv = old_argv
    writes = {norm(k): norm(v if isinstance(v, str) else v.decode(errors="replace")) for k, v in sb.files.items()}
    return {"cmd": f"{mod} {' '.join(args)}" + (f" (missing {', '.join(missing)})" if missing else ""), "rc": rc, "exception": norm(exc) if exc else None,
            "stdout": norm(out.getvalue()), "stderr": norm(err.getvalue()),
            "writes": writes, "appends": {norm(k): norm(v) for k, v in sb.appends.items()},
            "ops": sb.ops, "argv": sb.argv, "codex": sb.codex,
            "asks": [{k: v for k, v in c.items() if k != "_task"} for c in spy.calls]}


def command_failures(r: dict, mod: str, args: list[str]) -> list[str]:
    f = []
    if r["codex"]:
        f.append(f"{r['cmd']}: codex invoked")
    for a in r["asks"]:
        res = a.get("result") or {}
        if not (res.get("cached") or res.get("dry_run")):
            f.append(f"{r['cmd']}: an uncached ask() call ({a['kw'].get('tag')})")
    if r["exception"]:
        f.append(f"{r['cmd']}: {r['exception']}")
    if args and args[0] == "run" and r["asks"] and "--dry-run" not in args:
        f.append(f"{r['cmd']}: run made {len(r['asks'])} ask() calls on a fully answered match")
    if (mod, tuple(args)) in TODO_EMPTY:
        t = json.loads(r["stdout"])
        if t["calls"] != 0:
            f.append(f"{r['cmd']}: todo is not empty: {t}")
    return f


# ----------------------------------------------------------------------------- snapshot
def mtimes() -> dict:
    out = {}
    for d in (WORK, WORK / "endings", WORK / "adjudication", DATA, WORK / "rejected"):
        for p in sorted(d.rglob("*") if d.name == "rejected" else d.iterdir()):
            if p.is_file():
                st = p.stat()
                out[str(p)] = (st.st_mtime_ns, st.st_size)
    return out


def flatten(snap: dict, side: Path | None) -> dict:
    """Big texts -> sha (full text in the side directory)."""
    flat = {"items": [], "commands": []}
    for it in snap["items"]:
        it = dict(it)
        task = it.pop("_task")
        it["task_sha"] = sha(task)
        if side:
            (side / "prompts").mkdir(parents=True, exist_ok=True)
            (side / "prompts" / f"{it['label'].replace(' ', '_')}.txt").write_text(task)
        flat["items"].append(it)
    for c in snap["commands"]:
        c = dict(c)
        name = c["cmd"].replace(" ", "_").replace(",", "+")
        if side:
            d = side / "commands" / name
            d.mkdir(parents=True, exist_ok=True)
            (d / "stdout.txt").write_text(c["stdout"])
            for k, v in c["writes"].items():
                (d / ("w_" + k.replace("/", "__"))).write_text(v)
        c["stdout"] = {"sha": sha(c["stdout"]), "head": c["stdout"][:300]}
        c["writes"] = {k: {"sha": sha(v), "len": len(v)} for k, v in c["writes"].items()}
        flat["commands"].append(c)
    return flat


def diff(a, b, path="") -> list[str]:
    if type(a) is not type(b):
        return [f"{path}: {str(a)[:200]!r} != {str(b)[:200]!r}"]
    if isinstance(a, dict):
        out = []
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                out.append(f"{path}/{k}: only in {'recorded' if k in a else 'current'}")
            else:
                out += diff(a[k], b[k], f"{path}/{k}")
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [f"{path}: length {len(a)} != {len(b)}"] + [x for i, (u, v) in enumerate(zip(a, b))
                                                              for x in diff(u, v, f"{path}[{i}]")][:5]
        return [x for i, (u, v) in enumerate(zip(a, b)) for x in diff(u, v, f"{path}[{i}]")]
    return [] if a == b else [f"{path}: {str(a)[:200]!r} != {str(b)[:200]!r}"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record")
    ap.add_argument("--check")
    a = ap.parse_args()
    if not WORK.exists() or not (ROOT / "work" / MATCH / "players.json").exists():
        print("SKIP: cached Astra answers (work/<m>/astra) missing")
        return 0
    before = mtimes()
    items, failures = run_items()
    cmds = []
    for mod, args, *missing in COMMANDS:
        r = run_command(mod, args, *missing)
        failures += command_failures(r, mod, args)
        cmds.append(r)
    if mtimes() != before:
        failures.append("files under work/<m>/astra or data/<m>/astra changed on disk")
    n_legacy = sum(1 for i in items if i["match"] == "legacy_key")
    print(f"{len(items)} cached answers re-keyed ({n_legacy} by the legacy key), {len(cmds)} commands")
    snap = {"items": items, "commands": cmds}
    if a.record:
        side = Path(a.record + ".d")
        shutil.rmtree(side, ignore_errors=True)
        Path(a.record).write_text(json.dumps(flatten(snap, side), indent=1))
        print("recorded", a.record)
    if a.check:
        side = Path(a.check + ".current.d")
        shutil.rmtree(side, ignore_errors=True)
        cur = flatten(snap, side)
        rec = json.loads(Path(a.check).read_text())
        d = diff(rec, cur)
        if d:
            failures += [f"snapshot differs ({len(d)}): first: " + "; ".join(d[:15])]
        else:
            print("snapshot identical:", a.check)
    for f in failures:
        print("FAIL:", f)
    if failures:
        return 1
    print("ok: test_astra_cache")
    return 0


if __name__ == "__main__":
    sys.exit(main())
