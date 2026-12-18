#!/usr/bin/env python3
"""Pipeline orchestrator. docs/PIPELINE.md ("Process a new match") is the guide.

  python3 pipeline/run.py new --video /path/match.mp4 [--match-id ID] [--title T]
        probe the video, write data/<id>/match_config.json, make the proxies and the calibration
        stills, try to reuse an earlier match's calibration (same camera), print the next steps
  python3 pipeline/run.py calibrate --match ID
        clicked landmarks (web/calibrate.html) or a same-camera match -> guides -> calibrate.py
  python3 pipeline/run.py all --match ID [--no-astra | --yes-astra] [--dry-run]
        every stage that is missing or stale, in order. Before any Astra stage: a cost estimate
        and --yes-astra or an interactive yes. --no-astra runs everything that needs no Astra
        (rallies from the local in-play score; no shots, servers or winners)
  python3 pipeline/run.py status --match ID [--json]     per-stage state; --json without --match: all
  python3 pipeline/run.py [--match ID] [--stage S ...] [--status] [--dry-run]
        the old interface: stale local stages (never Astra), or the named stages (always rerun)

Caching: a stage is `missing` when an output does not exist, `stale` when an input is newer than
its oldest output. Local stages rerun when stale; Astra stages only run when their output is
missing or incomplete (a stale Astra stage is reported, never re-paid implicitly: name it with
--stage). A stage's inputs are the data its code reads plus its code (its scripts and every
pipeline/ module they import, derived); calibrate, players and the Astra stages leave their code
out on purpose (stages() says why): rerun them on purpose with --stage.
Standard library only (the stages run in .venv/bin/python).
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import functools
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artefacts import ROOT  # noqa: E402  (the repo root, one definition)
import config as C  # noqa: E402
import artefacts  # noqa: E402
import astra_job  # noqa: E402  overview_usable (standard library only)
import match_cli  # noqa: E402
import media  # noqa: E402  ffmpeg / ffprobe (standard library only)

PY = str(ROOT / ".venv" / "bin" / "python") if (ROOT / ".venv" / "bin" / "python").exists() else sys.executable
SYS = sys.executable
MATCH_ID = re.compile(r"^[a-z0-9][a-z0-9_-]*$")      # same rule as src/server.js
PROMPTS_DIR = ROOT / "pipeline" / "prompts"          # prompt templates copied into every new match

# Astra cost recipe per call (meta/ASTRA.md, measured on court7). Cached answers cost nothing.
RECIPE = {
    "astra_overview": {"in": 54_000, "out": 1_100, "what": "overview, one call per <= 2700 s"},
    "astra_annotate": {"in": 49_000, "out": 3_000, "what": "chunks of ~157 s of play (fps 1, res 240, audio)"},
    "astra_endings": {"in": 61_000, "out": 1_400, "what": "rally endings, ~9.75 rallies per call (4 fps)"},
}
OVERVIEW_PART_S = 2700.0      # the overview is asked in parts of at most this long
CHUNK_PLAY_S = 157.0          # court7: 30 chunks over 4700 s of play segments (8 s overlaps)
RALLY_EVERY_S = 24.5          # court7: 195 rallies over 4790 s of match
ENDINGS_PER_CALL = 9.75
PLAY_FRACTION = 0.89          # court7: match (warm-up end -> match end) / video length
CACHED_SHARE = 0.23           # court7: share of the input tokens billed at the cached rate
API_PRICE = {"in": 8e-6, "cached": 0.4e-6, "out": 40e-6}   # $/token, gpt-6.3-astra list price


# ============================================================================ stage table
# A stage's code inputs are derived, not hand-listed: its scripts plus every pipeline/ module they
# import, transitively (code_inputs). Its data inputs are listed in stages(); every stage output or
# match file its code reads must be there (tests/pipeline/test_stage_inputs.py checks it).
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


def rel(p) -> str:
    p = Path(p)
    try:
        return str(p.resolve().relative_to(ROOT)) if p.is_absolute() else str(p)
    except ValueError:
        return str(p)


def stages(m: str) -> list[dict]:
    """name, kind (local | astra | needs_astra), inputs, outputs (repo-relative paths/globs, or
    absolute), cmds (run from the repo root) or fn, optional check(m) -> (state, why) | None for
    completeness beyond file existence.

    Inputs = the data the stage's code reads + its code (code_inputs: the scripts and their
    pipeline/ imports). Deliberately without code: calibrate and players (a code change must not
    silently re-calibrate, and players keeps per-chunk caches that would not be redone anyway;
    rerun them on purpose with --stage) and the Astra stages (their answers are cached by prompt;
    a stale Astra stage is only reported). The Astra stages also leave out match_config.json: it
    holds many facts their questions do not depend on (changeovers, phases), and a "stale" on a
    paid stage after each such edit would invite a needless re-ask."""
    d, w = f"data/{m}", f"work/{m}"
    mc = f"{d}/match_config.json"
    a = lambda name: artefacts.artefact_rel(m, name)        # shared stage outputs (artefacts.ARTEFACTS)
    src = rel(C.video(m)) if C.video(m) else "<video.source.path>"
    md = {k: rel(v) for k, v in C.media(m).items()}
    act, cand = (rel(p) for p in C.activity_paths(m))
    ann = a("annotations")
    astra_inputs = [ann, a("overview"), a("chunks"), a("endings"), a("adjudication")]
    have_ann = (ROOT / ann).exists()
    table = [
        {"name": "proxy", "kind": "local", "inputs": [src], "outputs": [md["p360"], md["p720"], md["audio"]],
         "fn": make_proxies},
        # not its script: a code change must not silently re-calibrate (and so invalidate players, ball)
        {"name": "calibrate", "kind": "local", "inputs": [a("calibration_guides"), a("calibration_points")],
         "outputs": [a("calibration")], "fn": run_calibrate},
        {"name": "activity", "kind": "local",
         "inputs": [md["p360"], md["audio"], a("calibration"), mc, *code_inputs("pipeline/activity.py")],
         "outputs": [act, cand], "cmds": [[PY, "pipeline/activity.py", "--match", m]]},
        {"name": "astra_overview", "kind": "astra", "inputs": [md["p360"]],
         "outputs": [a("overview")],
         "prep": [], "todo": None,
         "pay": [[PY, "pipeline/astra_annotate.py", "overview", "--match", m]],
         "post": [[PY, "pipeline/astra_merge.py", "overview", "--match", m]]},
        # match_config: `detect` and the warm-up end; overview: the P1..P4 naming. `all` redoes each
        # step only when its own cache is older than the step before it, so the export (naming,
        # line-ups) is then named on its own: it reruns whenever this stage is stale for any input
        {"name": "players", "kind": "local", "inputs": [src, a("calibration"), mc, a("overview")],
         "outputs": [a("players")], "cmds": [[PY, "pipeline/players.py", "all", "--match", m],
                                             [PY, "pipeline/players.py", "export", "--match", m]]},
        {"name": "rallies_local", "kind": "local",
         "inputs": [act, a("players"), mc, a("overview"), "pipeline/rallies_local_model.json",
                    *code_inputs("pipeline/rallies_local.py")],
         "outputs": [a("rallies_local")], "cmds": [[PY, "pipeline/rallies_local.py", "--match", m]]},
        {"name": "astra_annotate", "kind": "astra", "inputs": [act, a("overview"), a("players")],
         "outputs": [a("chunks")], "check": chunks_complete,
         "prep": [[PY, "pipeline/astra_annotate.py", "plan", "--match", m]],
         "todo": [PY, "pipeline/astra_annotate.py", "todo", "--match", m],
         "pay": [[PY, "pipeline/astra_annotate.py", "run", "--match", m]], "post": []},
        {"name": "astra_merge", "kind": "needs_astra",
         "inputs": [f"{w}/astra/chunk_*.json", f"{w}/astra/overview_*.json", a("chunks"), a("overview"),
                    a("players"), mc,
                    *code_inputs("pipeline/astra_merge.py")],
         "outputs": [ann], "cmds": [[PY, "pipeline/astra_merge.py", "annotations", "--match", m]]},   # overview.json belongs to astra_overview (its post step)
        {"name": "ball", "kind": "needs_astra",
         "inputs": [src, md["p720"], a("calibration"), ann, a("players"), mc,
                    "pipeline/models/ball_verifier.pt", *code_inputs("pipeline/ball.py")],
         "outputs": [a("ball")],
         "cmds": [[PY, "pipeline/ball.py", "track", "--match", m], [PY, "pipeline/ball.py", "export", "--match", m]]},
        # pose (yolo11n-pose, per-rally cache, redone only for hits the ball stage moved), then the rules
        {"name": "shots", "kind": "needs_astra",
         "inputs": [src, a("ball"), a("players"), a("overview"), a("calibration"), mc,
                    f"{w}/shots/pose/*.json",   # the pose cache (also written by its own pose step)
                    *code_inputs("pipeline/shots.py")],
         "outputs": [a("shots")],
         "cmds": [[PY, "pipeline/shots.py", "pose", "--match", m], [PY, "pipeline/shots.py", "run", "--match", m]]},
        {"name": "astra_endings", "kind": "astra", "inputs": [ann, src, a("calibration"), a("players"), a("overview")],
         "outputs": [a("endings")],
         "prep": [[PY, "pipeline/astra_endings.py", c, "--match", m] for c in ("plan", "build")],
         "todo": [PY, "pipeline/astra_endings.py", "todo", "--match", m],
         "pay": [[PY, "pipeline/astra_endings.py", "run", "--match", m]],
         "post": [[PY, "pipeline/astra_endings.py", "merge", "--match", m]]},
        {"name": "fuse", "kind": "local",
         "inputs": (astra_inputs if have_ann else [a("rallies_local"), a("overview")]) + [
             a("calibration"), mc, a("players"), a("ball"), a("shots"), *code_inputs("pipeline/fuse.py")],
         "outputs": [a("match"), a("tracks"), a("fuse_report")],
         "cmds": [[SYS, "pipeline/fuse.py", "--match", m]]},
    ]
    return [dict(st, match=m) for st in table]


def expand(patterns) -> list[Path]:
    out = []
    for p in patterns:
        full = ROOT / p
        if glob.has_magic(str(p)):
            out += [Path(x) for x in sorted(glob.glob(str(full)))]
        elif full.exists():
            out.append(full)
    return out


def status(st: dict, m: str) -> tuple[str, str]:
    """('fresh' | 'stale' | 'missing' | 'incomplete', reason)."""
    globbed = [p for p in st["outputs"] if any(c in p for c in "*?[")]
    plain = [p for p in st["outputs"] if p not in globbed]
    missing = [p for p in plain if not (ROOT / p).exists()]
    outs = expand(st["outputs"])
    if missing or not outs:
        return "missing", f"no {', '.join(missing) or st['outputs'][0]}"
    if st.get("check"):
        c = st["check"](m)
        if c:
            return c
    ins = expand(st["inputs"])
    if not ins:
        return "fresh", "no inputs found (cannot check)"
    newest_in = max(ins, key=lambda p: p.stat().st_mtime)
    oldest_out = min(outs, key=lambda p: p.stat().st_mtime)
    if newest_in.stat().st_mtime > oldest_out.stat().st_mtime:
        return "stale", f"{rel(newest_in)} is newer than {rel(oldest_out)}"
    return "fresh", "outputs newer than inputs"


# ============================================================================ Astra bookkeeping
def _answers(m: str, prefix: str) -> list[dict]:
    out = []
    for p in sorted((artefacts.work_dir(m) / "astra").glob(f"{prefix}*.json")):
        try:
            out.append(json.loads(p.read_text()))
        except (OSError, ValueError):
            pass
    return out


def unanswered_chunks(m: str) -> list[dict] | None:
    """Planned chunks without an answer for their window (any version), or None without a plan.
    Window match as in astra_annotate.answer_path (start and duration).

    Deliberately NOT astra_annotate's rule (answer_path / answer_status over astra_job.AnswerIndex):
    that one matches the window within 1e-6 s per prompt version, checks the recorded near team and
    the delivery (frames seen), while this one rounds to 1 ms, accepts any version, and counts any
    answer whose status is "ok" (or absent). The two can disagree on an incomplete or rejected
    answer; `status` and the cost estimate have always used this one. Kept as is (standard library
    only: astra_annotate needs pandas)."""
    p = artefacts.artefact(m, "chunks")
    if not p.exists():
        return None
    answered = {(round(r.get("offset_s", -1), 3), round(r["view"]["end"] - r["view"]["start"], 3))
                for r in _answers(m, "chunk_") if r.get("view") and r.get("status", "ok") == "ok"}
    return [c for c in json.loads(p.read_text())["chunks"]
            if (round(c["start_s"], 3), round(c["dur_s"], 3)) not in answered]


def chunks_complete(m: str):
    todo = unanswered_chunks(m)
    if todo:
        return "incomplete", f"{len(todo)} planned chunks have no answer yet"
    return None


def play_seconds(m: str) -> tuple[float, str]:
    ov = artefacts.overview(m)
    if ov and ov.get("play_segments"):
        return sum(s["end_s"] - s["start_s"] for s in ov["play_segments"]), "overview play segments"
    dur = float(C.load(m)["video"]["source"]["duration"])
    return dur * PLAY_FRACTION, f"{PLAY_FRACTION:.0%} of the video (no overview yet)"


def _estimate_overview(m: str) -> tuple[int, str]:
    dur = float(C.load(m)["video"]["source"]["duration"])
    n_parts = max(1, math.ceil(dur / OVERVIEW_PART_S))
    calls = max(0, n_parts - sum(map(astra_job.overview_usable, _answers(m, "overview_"))))
    return calls, f"{n_parts} part{'s' if n_parts > 1 else ''} of {dur / n_parts:.0f} s"


def _estimate_annotate(m: str) -> tuple[int, str]:
    todo = unanswered_chunks(m)
    if todo is not None:
        return len(todo), "chunks.json: planned chunks without an answer"
    play, how = play_seconds(m)
    return math.ceil(play / CHUNK_PLAY_S), f"{play:.0f} s of play ({how}) / {CHUNK_PLAY_S:g} s"


def _estimate_endings(m: str) -> tuple[int, str]:
    if artefacts.artefact(m, "endings").exists():
        return 0, "endings.json exists; the exact count is asked after planning"
    a = artefacts.artefact(m, "annotations")
    if a.exists():
        n = len(json.loads(a.read_text())["rallies"])
        how = "annotations.json"
    else:
        play, how0 = play_seconds(m)
        n, how = math.ceil(play / RALLY_EVERY_S), f"~1 per {RALLY_EVERY_S:g} s of play, {how0}"
    return math.ceil(n / ENDINGS_PER_CALL), f"{n} rallies ({how}), {ENDINGS_PER_CALL:g} per call"


ESTIMATORS = {"astra_overview": _estimate_overview, "astra_annotate": _estimate_annotate,
              "astra_endings": _estimate_endings}     # one per RECIPE stage


def astra_estimate(m: str, name: str) -> dict:
    """Calls still to make for one Astra stage, from what exists (plans, cached answers), else
    from the match length and the recipe."""
    r = RECIPE[name]
    calls, basis = ESTIMATORS[name](m)
    return {"stage": name, "calls": calls, "input_tokens": calls * r["in"], "output_tokens": calls * r["out"],
            "basis": basis, "what": r["what"]}


def fmt_tokens(n: float) -> str:
    return f"{n / 1e6:.2f}M" if n >= 1e6 else f"{n / 1e3:.0f}k"


def print_estimate(m: str, names: list[str]) -> dict:
    rows = [astra_estimate(m, n) for n in names]
    tot = {k: sum(r[k] for r in rows) for k in ("calls", "input_tokens", "output_tokens")}
    usd = tot["input_tokens"] * ((1 - CACHED_SHARE) * API_PRICE["in"] + CACHED_SHARE * API_PRICE["cached"]) \
        + tot["output_tokens"] * API_PRICE["out"]
    print(f"\nAstra cost estimate for {m} (recipe: meta/ASTRA.md; cached answers cost nothing):")
    for r in rows:
        print(f"  {r['stage']:15} {r['calls']:3d} calls  ~{fmt_tokens(r['input_tokens']):>6} in  "
              f"~{fmt_tokens(r['output_tokens']):>5} out   ({r['basis']})")
    print(f"  {'total':15} {tot['calls']:3d} calls  ~{fmt_tokens(tot['input_tokens']):>6} in  "
          f"~{fmt_tokens(tot['output_tokens']):>5} out   (~{CACHED_SHARE:.0%} of the input cached; "
          f"~${usd:.0f} at API list prices; ~3-5 min wall per call)")
    print("  Credits refresh every 5 h; a quota stop (exit 3) is safe: rerun `all` to resume.")
    return {"rows": rows, **tot, "usd_api_equivalent": round(usd, 1)}


def astra_usage(m: str) -> dict:
    """Totals over every paid answer cached for the match (work/<m>/astra/**/result.json)."""
    tot = {"calls": 0, "input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
    by_kind: dict = {}
    for p in (artefacts.work_dir(m) / "astra").glob("**/result.json"):
        try:
            r = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        u = r.get("usage") or {}
        kind = re.sub(r"[_ ].*", "", (r.get("tag") or r.get("purpose") or "other"))
        k = by_kind.setdefault(kind, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
        tot["calls"] += 1
        k["calls"] += 1
        for f in ("input_tokens", "cached_input_tokens", "output_tokens"):
            tot[f] += int(u.get(f) or 0)
            if f in k:
                k[f] += int(u.get(f) or 0)
    return {**tot, "by_kind": by_kind}


# ============================================================================ stage functions
def make_proxies(m: str, dry: bool = False) -> int:
    """360p10 (activity, Astra clips), 720p25 (the browser), 16 kHz mono wav (activity). Each is
    written to a temp name and renamed, so an interrupted encode is never taken for a proxy."""
    src = C.video(m)
    md = C.media(m)
    # yuv420p: the camera writes full-range yuvj420p, which browsers may refuse to decode
    vf = {"p360": "scale=-2:360,fps=10,format=yuv420p", "p720": "scale=-2:720,fps=25,format=yuv420p"}
    args = {"p360": ["-vf", vf["p360"], "-c:v", "libx264", "-crf", "28", "-preset", "veryfast",
                     "-c:a", "aac", "-ac", "1", "-b:a", "64k", "-movflags", "+faststart"],
            "p720": ["-vf", vf["p720"], "-c:v", "libx264", "-crf", "26", "-preset", "veryfast", "-g", "50",
                     "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart"],
            "audio": ["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"]}
    for k in ("p360", "p720", "audio"):
        out = md[k]
        if out.exists():
            continue
        tmp = out.with_name(out.stem + ".part" + out.suffix)
        cmd = media.ffmpeg_argv("-i", src, *args[k], tmp, log_flag="-v", nostats=True)
        if k == "audio" and not dry and not probe(src)["has_audio"]:
            # no sound track: a silent wav of the same length, so activity runs on motion alone
            print("  the video has no audio: writing a silent wav (activity uses motion only)")
            cmd = media.ffmpeg_argv("-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", probe(src)["duration"],
                                    "-c:a", "pcm_s16le", tmp, log_flag="-v", nostats=True)
        print("  $", " ".join(cmd))
        if dry:
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        rc = subprocess.call(cmd)
        if rc != 0:
            tmp.unlink(missing_ok=True)
            return rc
        tmp.rename(out)
    return 0


def run_calibrate(m: str, dry: bool = False) -> int:
    """Guides (clicked points newer than the guides win; else a same-camera match) ->
    calibrate.py. Exit 2 with instructions when neither exists."""
    guides, points = artefacts.artefact(m, "calibration_guides"), artefacts.artefact(m, "calibration_points")
    steps = []
    if points.exists() and (not guides.exists() or points.stat().st_mtime > guides.stat().st_mtime):
        steps.append([PY, "pipeline/calib_setup.py", "guides", "--match", m])
    elif points.exists():
        print(f"  {rel(points)} is older than {rel(guides)}: keeping the guides (touch the points file to use them)")
    elif not guides.exists():
        print(f"  no {rel(guides)}: trying an earlier match's calibration (same camera?)")
        if not dry and subprocess.call([PY, "pipeline/calib_setup.py", "reuse", "--match", m]) != 0:
            print_calibration_help(m)
            return 2
    steps.append([PY, "pipeline/calibrate.py", "--match", m, "--check-dir", f"work/{m}/calib_check"])
    for cmd in steps:
        print("  $", " ".join(cmd))
        if not dry and (rc := subprocess.call(cmd)) != 0:
            return rc
    if not dry:
        print(f"  check the overlays in work/{m}/calib_check/ (overlay_background.jpg): the red and green "
              "court lines must sit on the painted lines")
    return 0


def print_calibration_help(m: str) -> None:
    print(f"""
Calibration needs the court landmarks once per camera position. Either:
  * in the browser: `node src/server.js`, open http://localhost:3000/calibrate.html?match={m},
    click the visible landmarks on the background still and press Save; or
  * by hand / as an agent: look at work/{m}/calib/background.jpg and write
    data/{m}/calibration_points.json = {{"image_size": [w, h], "points": {{"far_left_corner": [u, v], ...}}}}
    (names: pipeline/calib_setup.py LANDMARKS; >= 4, not all on one line; raw source pixels).
Then: python3 pipeline/run.py calibrate --match {m}""")


# ============================================================================ new
COURT_FILE = re.compile(r"Court(\d+)_+(\d\d)-(\d\d)-(\d{4})_+(\d\d)-(\d\d)-(\d\d)_+(\d\d)-(\d\d)-(\d\d)", re.I)


def probe(video: Path) -> dict:
    j = media.probe_json(video, "stream=codec_type,width,height,r_frame_rate:format=duration")
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    num, den = (int(x) for x in v["r_frame_rate"].split("/"))
    return {"width": int(v["width"]), "height": int(v["height"]), "fps": round(num / den, 3) if den else None,
            "duration": round(float(j["format"]["duration"]), 3),
            "has_audio": any(s["codec_type"] == "audio" for s in j["streams"])}


def name_from_file(video: Path) -> dict:
    """Match id, title and recording times from the court system's file name
    (Court7___16-12-2026___20-00-46___21-30-17__...), else a slug of the file name."""
    mm = COURT_FILE.search(video.name)
    if mm:
        court, dd, mo, yy, h0, m0, s0, h1, m1, s1 = mm.groups()
        start = dt.datetime(int(yy), int(mo), int(dd), int(h0), int(m0), int(s0))
        return {"id": f"court{int(court)}_{yy}-{mo}-{dd}",
                "title": f"Court {int(court)}, {start:%a} {start.day} {start:%b %Y, %H:%M}",
                "recorded_at": start.isoformat(), "recorded_end": f"{yy}-{mo}-{dd}T{h1}:{m1}:{s1}"}
    slug = re.sub(r"[^a-z0-9]+", "_", video.stem.lower()).strip("_")[:40] or "match"
    return {"id": slug if MATCH_ID.match(slug) else f"m_{slug}", "title": video.stem,
            "recorded_at": None, "recorded_end": None}


def cmd_new(a) -> int:
    video = Path(a.video).expanduser().resolve()
    if not video.exists():
        raise SystemExit(f"new: {video} does not exist")
    info = probe(video)
    guess = name_from_file(video)
    m = a.match_id or guess["id"]
    if not MATCH_ID.match(m):
        raise SystemExit(f"new: match id {m!r} must match {MATCH_ID.pattern}")
    cfg_p = C.config_path(m)
    if cfg_p.exists() and not a.force:
        raise SystemExit(f"new: {rel(cfg_p)} exists (use --force to rewrite it, or `run.py all --match {m}`)")
    src_rel = rel(video)
    w = f"work/{m}/proxy"
    pw = lambda h: int(round(info["width"] * h / info["height"] / 2) * 2)
    cfg = {
        "match_id": m,
        "title": a.title or guess["title"],
        "recorded_at": guess["recorded_at"], "recorded_end": guess["recorded_end"],
        "video": {"source": {"path": src_rel, **{k: info[k] for k in ("width", "height", "fps", "duration")}},
                  "proxy": {"path": f"{w}/match_720p25.mp4", "width": pw(720), "height": 720, "fps": 25},
                  "proxy_360": {"path": f"{w}/match_360p10.mp4", "width": pw(360), "height": 360, "fps": 10}},
        "audio": {"path": f"{w}/audio_16k.wav", "rate": 16000},
        "activity_csv": f"work/{m}/activity.csv",
        "astra": {"source": f"{w}/match_360p10.mp4"},
        "players": {},
        "created": f"pipeline/run.py new, {dt.date.today().isoformat()}",
    }
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    C.save(m, cfg)
    print(f"[new] {m}: {info['width']}x{info['height']} @ {info['fps']} fps, {info['duration'] / 60:.1f} min"
          f"{'' if info['has_audio'] else ', NO AUDIO (activity will use motion only)'} -> {rel(cfg_p)}")
    pdir = artefacts.data_dir(m) / "astra" / "prompts"
    pdir.mkdir(parents=True, exist_ok=True)
    for f in sorted(PROMPTS_DIR.iterdir()):
        if not (pdir / f.name).exists():
            shutil.copy2(f, pdir / f.name)
    print(f"[new] Astra prompt templates -> {rel(pdir)}")
    if not a.no_proxy:
        print("[new] proxies (decode-bound: about 2x real time for a 1080p50 source)")
        if (rc := make_proxies(m)) != 0:
            return rc
    print("[new] calibration stills")
    if (rc := subprocess.call([PY, "pipeline/calib_setup.py", "stills", "--match", m])) != 0:
        return rc
    print("[new] same camera as an earlier match?")
    reused = subprocess.call([PY, "pipeline/calib_setup.py", "reuse", "--match", m]) == 0
    print(f"\nNext steps for {m}:")
    if reused:
        print("  1. calibration guides were reused (same camera); `all` runs calibrate.py and checks them")
    else:
        print_calibration_help(m)
    print(f"  {'2. ' if reused else ''}python3 pipeline/run.py all --match {m} --no-astra   # free: players, rallies (no winners)")
    print(f"  {'   ' if reused else ''}python3 pipeline/run.py all --match {m}              # shows the Astra cost first")
    print(f"  {'   ' if reused else ''}python3 pipeline/run.py status --match {m}")
    return 0


# ============================================================================ all / legacy runner
def run_cmds(cmds: list, dry: bool) -> int:
    for cmd in cmds:
        print("  $", " ".join(cmd))
        if dry:
            continue
        rc = subprocess.call(cmd)
        if rc != 0:
            return rc
    return 0


def run_stage(st: dict, m: str, dry: bool) -> int:
    if "fn" in st:
        return st["fn"](m, dry)
    return run_cmds(st["cmds"], dry)


def astra_todo(st: dict, m: str) -> dict:
    """The paid calls the stage's own runner would make now, asked from the runner itself after its
    free planning commands (exact), or from the recipe when it cannot say (overview)."""
    est = astra_estimate(m, st["name"])
    if not st["todo"]:
        return {**est, "exact": False}
    try:
        out = subprocess.run(st["todo"], capture_output=True, text=True, timeout=600, check=True).stdout
        n = int(json.loads(out.strip().splitlines()[-1])["calls"])
    except (subprocess.SubprocessError, ValueError, KeyError, IndexError) as e:
        print(f"  could not count the calls exactly ({e}); using the recipe estimate")
        return {**est, "exact": False}
    r = RECIPE[st["name"]]
    return {**est, "calls": n, "input_tokens": n * r["in"], "output_tokens": n * r["out"],
            "basis": f"{n} calls the runner would make now (cached answers excluded)", "exact": True}


def confirm_stage(st: dict, m: str, yes: bool) -> bool:
    """Confirm one Astra stage's paid commands. Skipped only when the runner itself says it will
    make no call; any doubt (recipe estimate) asks."""
    e = astra_todo(st, m)
    print(f"  {st['name']}: {e['calls']} Astra calls, ~{fmt_tokens(e['input_tokens'])} in / "
          f"~{fmt_tokens(e['output_tokens'])} out ({e['basis']})")
    if e["exact"] and e["calls"] == 0:
        print("  every answer is cached: nothing to pay for")
        return True
    if yes:
        print("  --yes-astra given: going ahead.")
        return True
    if sys.stdin.isatty():
        return input(f"Spend Astra credits on {st['name']}? [y/N] ").strip().lower() in ("y", "yes")
    print("  Not confirmed: rerun with --yes-astra to spend the credits, or --no-astra to skip Astra.")
    return False


def run_astra_stage(st: dict, m: str, dry: bool, yes: bool) -> int:
    """Free planning first, then the exact count of paid calls is confirmed, then the paid
    commands, then the free merge."""
    rc = run_cmds(st["prep"], dry)
    if rc:
        return rc
    if dry:
        for cmd in st["pay"]:
            print("  $", " ".join(cmd), "   # paid: confirmed with the exact call count first")
        return run_cmds(st["post"], True)
    if not confirm_stage(st, m, yes):
        return 2
    return run_cmds(st["pay"], dry) or run_cmds(st["post"], dry)


# run modes: `all`, `all --no-astra`, and the old interface without a subcommand
MODE_ALL, MODE_NO_ASTRA, MODE_LEGACY = "all", "all_no_astra", "legacy"


def wanted(st: dict, state: str, named: list[str] | None, mode: str) -> bool:
    """mode: MODE_ALL | MODE_NO_ASTRA | MODE_LEGACY (stale local stages only, never Astra; the
    stages that need Astra only once annotations.json exists)."""
    if named:
        return st["name"] in named
    if st["kind"] == "astra":
        return mode == MODE_ALL and state in ("missing", "incomplete")
    if st["kind"] == "needs_astra" and (mode == MODE_NO_ASTRA or (
            mode == MODE_LEGACY and not artefacts.artefact(st["match"], "annotations").exists())):
        return False
    return state != "fresh"


def execute(m: str, named: list[str] | None, mode: str, dry: bool, yes_astra: bool) -> int:
    """Run the wanted stages in order. Each stage's state is read just before it runs, so a stage
    made stale by an earlier one in the same run is rerun too. Before the first Astra stage the
    whole run's estimate is printed; each Astra stage then runs its free planning, asks its runner
    how many paid calls it would make and confirms that number (--yes-astra or a terminal "y")."""
    os.chdir(ROOT)
    first = [(st, *status(st, m)) for st in stages(m)]
    astra_names = [st["name"] for st, state, _ in first if st["kind"] == "astra" and wanted(st, state, named, mode)]
    shown = False
    for name in [st["name"] for st, _, _ in first]:
        st = next(s for s in stages(m) if s["name"] == name)      # paths can depend on earlier outputs
        state, why = status(st, m)
        if not wanted(st, state, named, mode):
            if st["kind"] != "local" and state != "fresh":
                if mode == MODE_NO_ASTRA:
                    print(f"[{name}] skipped (--no-astra)")
                elif st["kind"] == "astra":
                    print(f"[{name}] {state} ({why}); Astra stage: name it with --stage {name} to rerun")
            continue
        if st["kind"] == "astra" and not shown:
            shown = True        # the whole run's estimate once, so the user sees the total up front
            print_estimate(m, astra_names)
            if not dry and not yes_astra and not sys.stdin.isatty():
                print("  Not confirmed: rerun with --yes-astra to spend the credits, or --no-astra to skip Astra.")
                return 2
        print(f"[{name}] running ({'requested' if named else why})")
        rc = run_astra_stage(st, m, dry, yes_astra) if st["kind"] == "astra" else run_stage(st, m, dry)
        if rc != 0:
            print(f"[{name}] failed with exit code {rc}")
            return rc
    if mode == MODE_NO_ASTRA and not dry:
        print(f"\nDone without Astra: {m} has rallies but no shots, winners or scores. "
              f"`run.py all --match {m}` adds them after showing the cost.")
    return 0


# ============================================================================ status
def file_info(p: Path) -> dict:
    if not p.exists():
        return {"path": rel(p), "exists": False}
    st = p.stat()
    return {"path": rel(p), "exists": True, "bytes": st.st_size,
            "mtime": dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")}


def coverage(m: str) -> dict:
    out = {}
    cfg = C.load(m)
    dur = (cfg.get("video") or {}).get("source", {}).get("duration")
    out["video_s"] = dur
    pj = artefacts.players_json(m)
    if pj:
        mt = pj.get("metrics") or {}
        out["players"] = {"tracked_to_s": round(pj["t0"] + pj["n"] / pj["rate_hz"], 1),
                          "pct_all4_with_interp_when_on_court": mt.get("pct_all4_with_interp_when_on_court"),
                          "per_player_coverage_pct": mt.get("per_player_coverage_when_on_court_pct")}
    bj = artefacts.artefact(m, "ball")
    if bj.exists():
        try:
            b = json.loads(bj.read_text())
            wins = b.get("windows") or []
            out["ball"] = {"windows": len(wins), "seconds": round(sum(x["t1"] - x["t0"] for x in wins), 1),
                           "events": len(b.get("events") or [])}
        except (OSError, ValueError, KeyError, TypeError):
            out["ball"] = {"error": "unreadable"}
    rl = artefacts.artefact(m, "rallies_local")
    if rl.exists():
        r = json.loads(rl.read_text())["rallies"]
        out["rallies_local"] = {"windows": len(r), "seconds": round(sum(x["end_s"] - x["start_s"] for x in r), 1)}
    ch = artefacts.artefact(m, "chunks")
    if ch.exists():
        n = len(json.loads(ch.read_text())["chunks"])
        out["astra_chunks"] = {"planned": n, "answered": n - len(unanswered_chunks(m) or [])}
    mj = artefacts.artefact(m, "match")
    if mj.exists():
        try:
            mm = json.loads(mj.read_text())
            rs = mm.get("rallies") or []
            fz = (mm.get("ext") or {}).get("fuse") or {}
            out["match"] = {"rallies": len(rs), "shots": len(mm.get("shots") or []),
                            "rallies_with_winner": sum(1 for r in rs if r.get("winner_team")),
                            "play_s": round(sum(s["t1"] - s["t0"] for s in mm.get("segments") or []
                                                if s.get("kind") == "play"), 1),
                            "astra": not any("no_astra" in ((r.get("ext") or {}).get("flags") or []) for r in rs),
                            "sets": [{"set": s["set"], "games": s["games"]} for s in
                                     (fz.get("score") or {}).get("sets") or []]}
        except (OSError, ValueError, KeyError, TypeError):
            out["match"] = {"error": "unreadable"}
    return out


def report_summary(m: str) -> list[str]:
    p = artefacts.artefact(m, "fuse_report")
    if not p.exists():
        return []
    lines = p.read_text().splitlines()
    try:
        i = lines.index("## Counts")
    except ValueError:
        return []
    out = []
    for ln in lines[i + 1:]:
        if ln.startswith("## "):
            break
        if ln.startswith("- "):
            out.append(ln[2:])
    return out


def guarded(fn, m: str):
    """One unreadable file must not take the whole status page down."""
    try:
        return fn(m)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
        return {"error": f"{type(e).__name__}: {e}"}


def status_doc(m: str) -> dict:
    sts = []
    for st in stages(m):
        state, why = status(st, m)
        sts.append({"name": st["name"], "kind": st["kind"], "state": state, "why": why,
                    "outputs": [file_info(p) for p in expand(st["outputs"])] or
                               [file_info(ROOT / p) for p in st["outputs"]]})
    cfg = C.load(m)
    return {"match": m, "title": cfg.get("title"), "generated": dt.datetime.now().isoformat(timespec="seconds"),
            "stages": sts, "coverage": guarded(coverage, m), "astra_usage": guarded(astra_usage, m),
            "fuse_report": {"path": artefacts.artefact_rel(m, "fuse_report"), "counts": guarded(report_summary, m)},
            "calibration": guarded(calibration_info, m)}


def calibration_info(m: str) -> dict:
    out = {"guides": artefacts.artefact(m, "calibration_guides").exists(),
           "points": artefacts.artefact(m, "calibration_points").exists(),
           "background": (artefacts.work_dir(m) / "calib" / "background.jpg").exists()}
    cal = artefacts.artefact(m, "calibration")
    if cal.exists():
        c = json.loads(cal.read_text())
        out.update(reprojection_error_px=c.get("reprojection_error_px"), confidence=c.get("confidence"),
                   drift_max_px=(c.get("ext") or {}).get("drift_max_px"))
    ru = artefacts.work_dir(m) / "calib" / "reuse.json"
    if ru.exists():
        r = json.loads(ru.read_text())
        ok = [t for t in r["tried"] if t["ok"]]
        out["reuse"] = ok[0]["why"] if ok else ("; ".join(t["why"] for t in r["tried"]) or "no earlier match")
    return out


def all_matches() -> list[dict]:
    out = []
    for p in sorted((ROOT / "data").glob("*/match_config.json")):
        m = p.parent.name
        cfg = C.load(m)
        out.append({"match": m, "title": cfg.get("title"), "has_match_json": (p.parent / "match.json").exists()})
    return out


def cmd_status(a) -> int:
    if a.json:
        doc = status_doc(a.match) if a.match else {"matches": all_matches()}
        print(json.dumps(doc))
        return 0
    m = match_cli.match_arg(a)
    for s in status_doc(m)["stages"]:
        print(f"{s['name']:15} {s['kind']:12} {s['state']:10} {s['why']}")
    u = astra_usage(m)
    print(f"Astra so far: {u['calls']} calls, {fmt_tokens(u['input_tokens'])} in "
          f"({fmt_tokens(u['cached_input_tokens'])} cached), {fmt_tokens(u['output_tokens'])} out")
    return 0


# ============================================================================ CLI
def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(line_buffering=True)     # keep our lines in order with the children's output
    sub = argv[0] if argv and argv[0] in ("new", "all", "status", "calibrate") else None
    ap = argparse.ArgumentParser(prog=f"run.py {sub or ''}".strip(), description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    if sub:
        argv = argv[1:]
    if sub == "new":
        ap.add_argument("--video", required=True)
        ap.add_argument("--match-id")
        ap.add_argument("--title")
        ap.add_argument("--force", action="store_true", help="rewrite an existing match_config.json")
        ap.add_argument("--no-proxy", action="store_true", help="leave the proxies to `all`")
        return cmd_new(ap.parse_args(argv))
    match_cli.add_match_arg(ap)
    if sub == "status":
        ap.add_argument("--json", action="store_true", help="machine-readable (GET /api/status)")
        return cmd_status(ap.parse_args(argv))
    ap.add_argument("--dry-run", action="store_true", help="print the commands only")
    if sub == "calibrate":
        a = ap.parse_args(argv)
        os.chdir(ROOT)
        return run_calibrate(match_cli.match_arg(a), a.dry_run)
    ap.add_argument("--stage", action="append", help="run this stage (repeatable); always reruns it")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--yes-astra", action="store_true", help="spend Astra credits without asking")
    if sub == "all":
        g.add_argument("--no-astra", action="store_true", help="skip every Astra stage and what needs it")
    else:
        ap.add_argument("--status", action="store_true", help="only report stage freshness")
    a = ap.parse_args(argv)
    m = match_cli.match_arg(a)
    if not C.config_path(m).exists():
        raise SystemExit(f"no {rel(C.config_path(m))}: run `run.py new --video ...` first")
    names = [s["name"] for s in stages(m)]
    for s in a.stage or []:
        if s not in names:
            ap.error(f"unknown stage {s!r}; stages: {', '.join(names)}")
    if not sub and a.status:
        a.json = False
        return cmd_status(a)
    mode = MODE_LEGACY if not sub else (MODE_NO_ASTRA if a.no_astra else MODE_ALL)
    kinds = {s["name"]: s["kind"] for s in stages(m)}
    if mode == MODE_NO_ASTRA and any(kinds[s] != "local" for s in a.stage or []):
        ap.error("--no-astra with an Astra stage in --stage: drop one of them")
    return execute(m, a.stage, mode, a.dry_run, a.yes_astra)


if __name__ == "__main__":
    sys.exit(main())
