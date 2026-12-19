"""The stage table: stages(m) lists every stage of a match with its kind, inputs, outputs and
commands. Its data inputs are listed here; every stage output or match file its code reads must be
there (tests/pipeline/test_stage_inputs.py checks it). Its code inputs are derived (code_deps).

Standard library only.
"""
from __future__ import annotations

import artefacts
import config as C
from artefacts import ROOT

from .astra_cost import chunks_complete
from .code_deps import code_inputs
from .common import PY, SYS, rel
from .local_stages import make_proxies, run_calibrate


def stages(m: str) -> list[dict]:
    """name, kind (local | astra | needs_astra), inputs, outputs (repo-relative paths/globs, or
    absolute), optional self_inputs (inputs the stage writes itself), cmds (run from the repo root)
    or fn, optional check(m) -> (state, why) | None for completeness beyond file existence.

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
         "self_inputs": [f"{w}/shots/pose/*.json"],    # fingerprinted after the run (staleness.record)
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
