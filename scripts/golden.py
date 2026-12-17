#!/usr/bin/env python3
"""Golden regression check: prove that a refactor changes no outputs (docs/PIPELINE.md
"Golden regression check"). Driven by scripts/golden.sh.

  record   snapshot the inputs (work/golden/inputs/), recompute everything, keep the canonical
           outputs as the baseline (work/golden/baseline/)
  check    recompute with the current code from the SAME input snapshot into work/golden/current/
           and diff against the baseline; exit 0 iff identical

What is recomputed (deterministic, no Astra, no network, no detector):
  pipeline   a shadow repo root, work/golden/run/root/: the current pipeline/*.py copied, the input
             snapshot copied (large read-only media and caches symlinked file by file), and the
             stages run there exactly as run.py runs them, so the real data/ and work/<m>/ are
             never written:
               court7     astra_merge all, astra_endings merge, ball export, shots run,
                          rallies_local, fuse
               noastra    court7 without data/<m>/astra/ (no ball.json, shots.json):
                          rallies_local, fuse (the `run.py all --no-astra` path)
               synthetic  synth.py (default seed)
             each output is kept twice: pipeline/ (sorted-key JSON: semantic) and pipeline-raw/ (the
             bytes as written: key order and formatting significant; fuse_report.md byte for byte);
             then scripts/ball-bench.mjs on the shadow's fused match / tracks.json in every label
             mode (default, --validation, --random, --random --split test; each with and without
             --errors) and on its fresh ball.json (pipeline/bench/*.txt). The 720p proxy must be
             linked (ball_sync.align would skip the sync silently): checked. `ball.py track` is NOT
             covered (multi-hour, and contact_grid's shared default-argument RNG makes it depend on
             which worker ran which rally).
  model      pipeline/model.py on every match.json (committed snapshot and recomputed), with and
             without overrides.json: validate() issues, load_match_dict (normalised) and the
             Match.from_dict().to_dict() round trip
  web        scripts/golden-analyses.mjs on the same matches: the worker path's model, every
             jobs.js key (Insights included) and score.js tally / re-tally

Volatile fields stripped (STRIP): fuse provenance.generated_at (input mtimes), synth
provenance.generated_at / stages[].ran_at (wall clock), astra_endings `made` (wall clock), the
same timestamps in fuse_report.md and in the model / web dumps of match.json. Nothing is rounded:
outputs were bit-identical across runs (with random PYTHONHASHSEED).

Usage:  scripts/golden.sh record|check [--only pipeline,model,web] [-n N]
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# GOLDEN_REF: where inputs/ and baseline/ live (record writes them, check only reads them).
# GOLDEN_OUT: where run/ (shadow roots, scratch) and current/ go. Both default to <ROOT>/work/golden;
# a git worktree sets GOLDEN_REF to the main repo's work/golden and its own GOLDEN_OUT.
REF = Path(os.environ.get("GOLDEN_REF") or ROOT / "work" / "golden").resolve()
OUT = Path(os.environ.get("GOLDEN_OUT") or ROOT / "work" / "golden").resolve()
G = REF
INPUTS = REF / "inputs"
RUN = OUT / "run"
# Code copied into each shadow root (recursively, without __pycache__): everything the stages
# import or read relative to the repo root. tools/ only if it exists (pipeline must not import it).
CODE_DIRS = ["pipeline", "tools"]


def _main_repo() -> Path:
    """The main working tree (differs from ROOT in a git worktree): for the shared .venv."""
    try:
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                                capture_output=True, text=True, check=True).stdout.strip()
        return Path(common).parent
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ROOT


def _venv_python() -> str:
    for base in (ROOT, _main_repo()):
        p = base / ".venv" / "bin" / "python"
        if p.exists():
            return str(p)
    return sys.executable
M = "court7_2026-12-16"
PY = os.environ.get("GOLDEN_PY") or _venv_python()
SYS = shutil.which("python3") or sys.executable     # run.py runs fuse with the interpreter of `python3 run.py`
SECTIONS = ("pipeline", "model", "web")

# --------------------------------------------------------------------------- input snapshot
# Copied into work/golden/inputs/ at `record` (small, or written by a stage), relative to the repo.
COPY = [f"data/{M}", "data/synthetic", "work/activity.csv", "work/rallies_candidates.csv",
        f"work/{M}/players.json", f"work/{M}/astra/*.json", f"work/{M}/astra/endings/plan.json",
        f"work/{M}/ball/rallies", f"work/{M}/ball/verif", f"work/{M}/ball/proxy", f"work/{M}/shots/pose"]
# Symlinked file by file (large, read-only for these stages); their size + mtime are recorded and
# `check` warns when they changed since `record`.
LINK = ["assets/*.mp4", "work/proxy", f"work/{M}/proxy", f"work/{M}/ball/cands"]


def _expand(pat: str) -> list[Path]:
    return sorted(ROOT.glob(pat)) if any(c in pat for c in "*?[") else [ROOT / pat]


def _files(p: Path) -> list[Path]:
    return [p] if not p.is_dir() else sorted(x for x in p.rglob("*") if not x.is_dir())


def snapshot_inputs() -> None:
    if INPUTS.exists():
        shutil.rmtree(INPUTS)
    tree, links = INPUTS / "tree", {}
    for pat in COPY:
        for src in _expand(pat):
            if not src.exists():
                raise SystemExit(f"golden: input missing: {src.relative_to(ROOT)}")
            dst = tree / src.relative_to(ROOT)
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
    for pat in LINK:
        for src in _expand(pat):
            for f in _files(src):
                real = f.resolve()
                if not real.exists():
                    continue
                st = real.stat()
                links[str(f.relative_to(ROOT))] = {"target": str(real), "size": st.st_size, "mtime_ns": st.st_mtime_ns}
    (INPUTS / "links.json").write_text(json.dumps(links, indent=1, sort_keys=True))
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    (INPUTS / "meta.json").write_text(json.dumps({"recorded_at_head": head, "recorded": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=1))


def check_links() -> list[str]:
    links = json.loads((INPUTS / "links.json").read_text())
    bad = []
    for rel, v in links.items():
        p = Path(v["target"])
        if not p.exists():
            bad.append(f"{rel}: gone")
        else:
            st = p.stat()
            if (st.st_size, st.st_mtime_ns) != (v["size"], v["mtime_ns"]):
                bad.append(f"{rel}: changed since record")
    return bad


def build_root(root: Path, drop: tuple[str, ...] = ()) -> None:
    """A shadow repo root: current pipeline/ copied, the input snapshot copied, links made."""
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    for d in CODE_DIRS:
        if (ROOT / d).is_dir():
            shutil.copytree(ROOT / d, root / d, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(INPUTS / "tree", root, dirs_exist_ok=True)
    for rel, v in json.loads((INPUTS / "links.json").read_text()).items():
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists() and not dst.is_symlink():
            dst.symlink_to(v["target"])
    for rel in drop:
        p = root / rel
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()


# --------------------------------------------------------------------------- real-repo guard
def fingerprint(check: bool = False) -> dict:
    """What the golden run must not touch (size + mtime): data/ and the real work/<m>/ outputs and
    caches the shadow stages mirror. (Not git status: other work may change the tree meanwhile.)"""
    files = {}
    for base in ["data", f"work/{M}/ball/rallies", f"work/{M}/ball/proxy", f"work/{M}/ball/verif",
                 f"work/{M}/shots/pose", f"work/{M}/proxy", f"work/{M}/astra/endings/plan.json", "work/activity.csv"]:
        for f in _files(ROOT / base):
            if f.exists():
                s = f.lstat()
                files[str(f.relative_to(ROOT))] = (s.st_size, s.st_mtime_ns)
    for f in (ROOT / "work" / M).glob("*"):
        if f.is_file():
            s = f.lstat()
            files[str(f.relative_to(ROOT))] = (s.st_size, s.st_mtime_ns)
    for f in (ROOT / "work" / M / "astra").glob("*.json"):
        s = f.lstat()
        files[str(f.relative_to(ROOT))] = (s.st_size, s.st_mtime_ns)
    if check:      # check only reads the reference (possibly shared by several worktrees)
        for f in _files(INPUTS) + _files(REF / "baseline"):
            s = f.lstat()
            files[str(f)] = (s.st_size, s.st_mtime_ns)
    return files


# --------------------------------------------------------------------------- canonical form
def _del(obj, path: list):
    """Delete obj[path] where '*' matches every list item / dict value. Missing keys are fine."""
    if not path:
        return
    k, rest = path[0], path[1:]
    items = (obj if isinstance(obj, list) else obj.values() if isinstance(obj, dict) else []) if k == "*" else None
    if items is not None:
        for v in list(items):
            _del(v, rest)
    elif isinstance(obj, dict) and k in obj:
        if rest:
            _del(obj[k], rest)
        else:
            obj[k] = "<stripped>"


# (output file regex, JSON path): volatile fields, replaced by "<stripped>"
_MATCHLIKE = r"(^|/)(match|normalised|roundtrip)\.json$"   # match.json and the model section's dumps of it
STRIP = [
    (_MATCHLIKE, ["provenance", "generated_at"]),                  # fuse: input mtimes; synth: clock
    (_MATCHLIKE, ["provenance", "stages", "*", "ran_at"]),         # synth: clock (fuse: players.json's own)
    (r"^web/.*/model\.json$", ["rest", "provenance", "generated_at"]),          # the same, in the web dump
    (r"^web/.*/model\.json$", ["rest", "provenance", "stages", "*", "ran_at"]),
    (r"(^|/)endings\.json$", ["made"]),                              # astra_endings merge: clock
]
# The same fields in the byte-level copies (pipeline-raw/: key order and formatting kept)
RAW_STRIP = re.compile(rb'("(?:generated_at|ran_at|made)"\s*:\s*)"[^"]*"')
STRIP_TEXT = [(r"fuse_report\.md$", re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"))]


def canon_bytes(rel: str, raw: bytes) -> bytes:
    if rel.endswith(".json"):
        obj = json.loads(raw)
        for rx, path in STRIP:
            if re.search(rx, rel):
                _del(obj, path)
        return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    text = raw.decode()
    for rx, pat in STRIP_TEXT:
        if re.search(rx, rel):
            text = pat.sub("<stripped>", text)
    return text.encode()


def save(out: Path, rel: str, raw: bytes) -> None:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(canon_bytes(rel, raw))


# --------------------------------------------------------------------------- sections
def run(cmd: list[str], cwd: Path, log: list) -> None:
    env = {k: v for k, v in os.environ.items() if k != "PADEL_MATCH"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    t0 = time.time()
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    dt = time.time() - t0
    short = " ".join(Path(c).name if i == 0 else (os.path.relpath(c, ROOT) if c.startswith(str(ROOT)) else c) for i, c in enumerate(cmd))
    log.append(f"{dt:7.1f}s  {short}")
    print(f"    {dt:6.1f}s  {short}", flush=True)
    if p.returncode != 0:
        raise RuntimeError(f"{short} (in {cwd}) failed, exit {p.returncode}:\n{p.stdout[-3000:]}\n{p.stderr[-3000:]}")


PIPE_OUTPUTS = {
    "court7": [f"data/{M}/astra/overview.json", f"data/{M}/astra/annotations.json", f"data/{M}/astra/endings.json",
               f"work/{M}/ball.json", f"work/{M}/shots.json", f"work/{M}/rallies_local.json",
               f"data/{M}/match.json", f"data/{M}/tracks.json", f"work/{M}/fuse_report.md"],
    "noastra": [f"work/{M}/rallies_local.json", f"data/{M}/match.json", f"data/{M}/tracks.json",
                f"work/{M}/fuse_report.md"],
    "synthetic": ["data/synthetic/match.json", "data/synthetic/tracks.json"],
}


BENCH_MODES = [[], ["--errors"], ["--validation"], ["--validation", "--errors"], ["--random"], ["--random", "--errors"],
               ["--random", "--split", "test"], ["--random", "--split", "test", "--errors"]]


def section_bench(out: Path, root: Path, log: list) -> None:
    """scripts/ball-bench.mjs (docs/BALL_BENCH.md) on the shadow's fused match + tracks.json, every
    label mode, and on its fresh ball.json (default and --random). Text output kept byte for byte."""
    print("  pipeline: ball-bench on the recomputed outputs", flush=True)
    d = root / "data" / M
    runs = [(m, None) for m in BENCH_MODES] + [(m, root / "work" / M / "ball.json") for m in ([], ["--random"])]
    for mode, side in runs:
        cmd = ["node", "scripts/ball-bench.mjs", str(d)] + ([str(side)] if side else []) + mode
        t0 = time.time()
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        name = ("ball_json" if side else "tracks_json") + ("." + "_".join(x.lstrip("-") for x in mode) if mode else ".default")
        log.append(f"{time.time() - t0:7.1f}s  ball-bench {name}")
        if p.returncode != 0:
            raise RuntimeError(f"ball-bench {' '.join(mode)} failed, exit {p.returncode}:\n{p.stderr[-3000:]}")
        q = out / "pipeline" / "bench" / f"{name}.txt"
        q.parent.mkdir(parents=True, exist_ok=True)
        q.write_text(p.stdout)
    print(f"    {len(runs)} ball-bench runs", flush=True)


def require_p720(root: Path) -> None:
    """ball.py export -> ball_sync.align skips the proxy sync SILENTLY when the 720p proxy is
    missing: refuse to run without it (it is linked from the real file)."""
    cfg = json.loads((root / "data" / M / "match_config.json").read_text())
    rel = ((cfg.get("video") or {}).get("proxy") or {}).get("path") or f"work/{M}/proxy/match_720p25.mp4"
    p = root / rel
    if not p.is_file():
        raise RuntimeError(f"shadow has no 720p proxy {rel} (ball_sync.align would skip the sync silently)")
    links = json.loads((INPUTS / "links.json").read_text())
    if rel not in links or not Path(links[rel]["target"]).samefile(p.resolve()):
        raise RuntimeError(f"shadow 720p proxy {rel} is not the one recorded in inputs/links.json")


def section_pipeline(out: Path, log: list) -> dict:
    """Run the stages in shadow roots; returns {label: match folder} for the model/web sections."""
    roots = {"court7": RUN / "court7", "noastra": RUN / "noastra"}
    print("  pipeline: court7 (with Astra caches)", flush=True)
    r = roots["court7"]
    build_root(r)
    require_p720(r)
    for cmd in ([PY, "pipeline/astra_merge.py", "all", "--match", M],
                [PY, "pipeline/astra_endings.py", "merge", "--match", M],
                [PY, "pipeline/ball.py", "export", "--match", M],
                [PY, "pipeline/shots.py", "run", "--match", M],
                [PY, "pipeline/rallies_local.py", "--match", M],
                [SYS, "pipeline/fuse.py", "--match", M, "--quiet"],
                [SYS, "pipeline/synth.py"]):
        run(cmd, r, log)
    print("  pipeline: noastra (court7 without data/<m>/astra, ball.json, shots.json)", flush=True)
    n = roots["noastra"]
    build_root(n, drop=(f"data/{M}/astra", f"work/{M}/ball.json", f"work/{M}/shots.json"))
    for cmd in ([PY, "pipeline/rallies_local.py", "--match", M],
                [SYS, "pipeline/fuse.py", "--match", M, "--quiet"]):
        run(cmd, n, log)
    for label, rels in PIPE_OUTPUTS.items():
        base = roots["noastra"] if label == "noastra" else roots["court7"]
        for rel in rels:
            raw = (base / rel).read_bytes()
            save(out, f"pipeline/{label}/{rel}", raw)          # semantic: sorted keys
            p = out / "pipeline-raw" / label / rel           # bytes as written (key order significant)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(canon_bytes(rel, raw) if rel.endswith(".md") else RAW_STRIP.sub(rb'\1"<stripped>"', raw))
    section_bench(out, roots["court7"], log)
    return {"court7-fused": roots["court7"] / "data" / M, "noastra-fused": roots["noastra"] / "data" / M,
            "synthetic-fresh": roots["court7"] / "data" / "synthetic"}


def committed_matches() -> dict:
    return {"court7-committed": INPUTS / "tree" / "data" / M, "synthetic-committed": INPUTS / "tree" / "data" / "synthetic"}


def section_model(out: Path, matches: dict, log: list) -> None:
    print("  model: pipeline/model.py validate / normalise / round trip", flush=True)
    t0 = time.time()
    args = [f"{k}={v}" for k, v in matches.items()]
    p = subprocess.run([PY, str(Path(__file__)), "_model", str(out / "model"), *args], cwd=ROOT,
                       capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    log.append(f"{time.time() - t0:7.1f}s  model ({len(matches)} matches)")
    print(f"    {time.time() - t0:6.1f}s  model ({len(matches)} matches)", flush=True)
    if p.returncode != 0:
        raise RuntimeError(f"model section failed:\n{p.stdout[-3000:]}\n{p.stderr[-3000:]}")


def _hash_tracks(d: dict) -> dict:
    t = d.get("tracks")
    if t:
        d = dict(d, tracks={"__sha256": hashlib.sha256(json.dumps(t, sort_keys=True).encode()).hexdigest(),
                            "groups": {g: {"spans": len(v.get("spans", [])), "rate_hz": v.get("rate_hz")} for g, v in t.items()}})
    return d


def model_worker(outdir: str, specs: list[str]) -> None:
    """In a subprocess (so a broken import fails this section only): model.py on each match."""
    sys.path.insert(0, str(ROOT / "pipeline"))
    import model  # noqa: E402
    out = Path(outdir)
    for spec in specs:
        label, path = spec.split("=", 1)
        mj = Path(path) / "match.json"
        for ov in ([False, True] if (Path(path) / "overrides.json").exists() else [False]):
            tag = f"{label}{'.overrides' if ov else ''}"
            warns: list = []
            raw = model.load_match_dict(str(mj), overrides=ov, derive=False, warnings=warns)
            issues = [["warning", w] for w in warns] + [list(x) for x in model.validate(raw)]
            norm = model.load_match_dict(str(mj), overrides=ov, derive=True)
            rt = model.Match.from_dict(norm).to_dict()
            for name, obj in (("validate", {"issues": issues}), ("normalised", _hash_tracks(norm)),
                              ("roundtrip", _hash_tracks(rt))):
                p = out / tag / f"{name}.json"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(canon_bytes(p.name, json.dumps(obj, allow_nan=True).encode()))


def section_web(out: Path, matches: dict, log: list) -> None:
    print("  web: analyses (worker path), insights, score.js", flush=True)
    for label, d in matches.items():
        for ov in ([False, True] if (d / "overrides.json").exists() else [False]):
            tag = f"{label}{'.overrides' if ov else ''}"
            tmp = RUN / "web" / tag
            cmd = ["node", str(ROOT / "scripts" / "golden-analyses.mjs"), "--dir", str(d), "--id", d.name, "--out", str(tmp)]
            if not ov:
                cmd.append("--no-overrides")
            run(cmd, ROOT, log)
            for f in _files(tmp):
                save(out, f"web/{tag}/{f.relative_to(tmp)}", f.read_bytes())


def compute(out: Path, only: set) -> list:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    log: list = []
    matches = committed_matches()
    if "pipeline" in only:
        matches.update(section_pipeline(out, log))
    if "model" in only:
        section_model(out, matches, log)
    if "web" in only:
        section_web(out, matches, log)
    (out / "_sections.json").write_text(json.dumps(sorted(only)))
    return log


# --------------------------------------------------------------------------- diff
def _walk(a, b, path, out, limit):
    if len(out) >= limit:
        return
    if type(a) is not type(b) and not (isinstance(a, (int, float)) and isinstance(b, (int, float))
                                       and not isinstance(a, bool) and not isinstance(b, bool)):
        out.append((path, a, b))
    elif isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append((f"{path}.{k}", "<absent>", b[k]))
            elif k not in b:
                out.append((f"{path}.{k}", a[k], "<absent>"))
            else:
                _walk(a[k], b[k], f"{path}.{k}", out, limit)
            if len(out) >= limit:
                return
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append((f"{path}.length", len(a), len(b)))
        for i, (x, y) in enumerate(zip(a, b)):
            _walk(x, y, f"{path}[{i}]", out, limit)
            if len(out) >= limit:
                return
    elif a != b or repr(a) != repr(b):
        out.append((path, a, b))


def _short(v, n=90) -> str:
    s = json.dumps(v, sort_keys=True, ensure_ascii=False) if not isinstance(v, str) else v
    return s if len(s) <= n else s[:n - 3] + "..."


def diff_trees(base: Path, cur: Path, n_show: int, keep=None) -> int:
    fa = {str(p.relative_to(base)) for p in _files(base)} if base.exists() else set()
    fb = {str(p.relative_to(cur)) for p in _files(cur)}
    if keep:
        fa, fb = {x for x in fa if keep(x)}, {x for x in fb if keep(x)}
    same, changed = 0, 0
    per = Counter()
    for rel in sorted(fa | fb):
        sec = rel.split("/")[0] if "/" in rel else "-"
        per[sec, "files"] += 1
        if rel not in fb:
            print(f"  MISSING  {rel} (in the baseline only)")
            changed += 1
            per[sec, "changed"] += 1
            continue
        if rel not in fa:
            print(f"  EXTRA    {rel} (not in the baseline)")
            changed += 1
            per[sec, "changed"] += 1
            continue
        ra, rb = (base / rel).read_bytes(), (cur / rel).read_bytes()
        if ra == rb:
            same += 1
            continue
        changed += 1
        per[sec, "changed"] += 1
        if rel.startswith("pipeline-raw/"):
            i = next((k for k, (x, y) in enumerate(zip(ra, rb)) if x != y), min(len(ra), len(rb)))
            sem = rel.endswith(".json") and json.loads(ra) == json.loads(rb)
            print(f"  CHANGED  {rel}: bytes differ from offset {i} (sizes {len(ra)} -> {len(rb)})"
                  + ("; sorted-key JSON equal: key order / formatting only" if sem else ""))
            print(f"           baseline: ...{ra[max(0, i - 40):i + 60]!r}")
            print(f"           current:  ...{rb[max(0, i - 40):i + 60]!r}")
            continue
        if rel.endswith(".json"):
            a, b = json.loads(ra), json.loads(rb)
            diffs: list = []
            _walk(a, b, "$", diffs, 100000)
            groups = Counter(re.sub(r"\[\d+\]", "[*]", p) for p, _, _ in diffs)
            print(f"  CHANGED  {rel}: {len(diffs)} differing value(s)")
            for g, c in groups.most_common(8):
                print(f"           {c:6d} x {g}")
            for p, x, y in diffs[:n_show]:
                print(f"           {p}: {_short(x)}  ->  {_short(y)}")
        else:
            lines = list(difflib.unified_diff(ra.decode().splitlines(), rb.decode().splitlines(), "baseline", "current", n=0, lineterm=""))
            print(f"  CHANGED  {rel}: {sum(1 for x in lines if x[:1] in '+-' and x[:3] not in ('+++', '---'))} line(s)")
            for x in lines[2:2 + 2 * n_show]:
                print(f"           {x[:160]}")
    labels = {"pipeline": "pipeline (sorted-key JSON, bench text)", "pipeline-raw": "pipeline-raw (bytes, key order kept)",
              "model": "model", "web": "web"}
    for sec in sorted({s for s, _ in per} - {"-"}):
        n, c = per[sec, "files"], per[sec, "changed"]
        print(f"  {labels.get(sec, sec):40s} {n - c:4d}/{n} identical")
    print(f"  {same} identical, {changed} different file(s)")
    return changed


# --------------------------------------------------------------------------- main
def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "_model":
        model_worker(sys.argv[2], sys.argv[3:])
        return 0
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["record", "check"])
    ap.add_argument("--only", default=",".join(SECTIONS), help="comma list of pipeline,model,web (default: all)")
    ap.add_argument("-n", type=int, default=5, help="differences shown per changed file (default 5)")
    a = ap.parse_args()
    only = set(a.only.split(","))
    if not only <= set(SECTIONS):
        ap.error(f"--only: {only - set(SECTIONS)} not in {SECTIONS}")
    t0 = time.time()
    if a.mode == "record" and REF != (ROOT / "work" / "golden").resolve() and not os.environ.get("GOLDEN_FORCE_RECORD"):
        print(f"golden record: GOLDEN_REF={REF} is not this repo's work/golden; refusing to overwrite a shared "
              "baseline (set GOLDEN_FORCE_RECORD=1 to do it anyway)")
        return 2
    before = fingerprint(check=a.mode == "check")
    if a.mode == "record":
        print("golden record: snapshotting inputs -> work/golden/inputs/", flush=True)
        snapshot_inputs()
        out = G / "baseline"
    else:
        if not (G / "baseline").exists() or not INPUTS.exists():
            print("golden check: no baseline (run scripts/golden.sh record first)")
            return 2
        bad = check_links()
        if bad:
            print("golden check: WARNING: linked inputs changed since record (a difference may come from them):")
            for b in bad[:10]:
                print(f"  {b}")
        base_sections = set(json.loads((G / "baseline" / "_sections.json").read_text()))
        if not only <= base_sections:
            print(f"golden check: the baseline has only {sorted(base_sections)}")
            return 2
        out = OUT / "current"
        print(f"golden check: recomputing {','.join(sorted(only))} -> work/golden/current/", flush=True)
    status = 0
    try:
        compute(out, only)
    except RuntimeError as e:
        print(f"golden: FAILED: {e}")
        status = 1
    after = fingerprint(check=a.mode == "check")
    if before != after:
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        print("golden: ERROR: real data/ or work/ files changed during the run (by this run, or by other work):",
              changed[:20])
        return 3
    if status:
        return status
    print(f"golden {a.mode}: computed in {time.time() - t0:.0f} s")
    if a.mode == "record":
        print(f"golden record: baseline in {out.relative_to(ROOT)}/")
        return 0
    keep = None
    if only != base_sections:     # compare only what was recomputed
        def keep(rel: str) -> bool:
            sec, _, rest = rel.partition("/")
            if rel == "_sections.json":
                return False
            sec = "pipeline" if sec == "pipeline-raw" else sec
            return sec in only and ("pipeline" in only or "-committed" in rest.split("/")[0])
    n = diff_trees(G / "baseline", out, a.n, keep)
    print("golden check: IDENTICAL" if n == 0 else f"golden check: DIFFERENT ({n} file(s))")
    return 0 if n == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
