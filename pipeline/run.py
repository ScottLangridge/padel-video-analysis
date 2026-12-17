#!/usr/bin/env python3
"""Pipeline orchestrator: runs the stages in order, skipping a stage whose outputs are newer than
its inputs (mtime caching). docs/PIPELINE.md describes every stage.

  python3 pipeline/run.py                     # every stage that is stale (Astra stages excepted)
  python3 pipeline/run.py --stage fuse        # one stage, even if it looks fresh
  python3 pipeline/run.py --stage players --stage fuse
  python3 pipeline/run.py --status            # what is fresh, stale or missing; runs nothing
  python3 pipeline/run.py --dry-run           # print the commands that would run

Astra stages (`astra_annotate`, `astra_endings`) are never run implicitly: they spend credits on chunks that are not
cached yet. Name them with --stage to run them. Every other stage only reads local files.
"""
from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MATCH = "court7_2026-12-16"
PY = str(ROOT / ".venv" / "bin" / "python") if (ROOT / ".venv" / "bin" / "python").exists() else sys.executable
SRC = "assets/Court7___16-12-2026___20-00-46___21-30-17__000__2L_1L_192.168.194.7__04a0b816.mp4"


def stages(m: str) -> list[dict]:
    """Stage table: name, inputs (paths/globs), outputs, commands (run in order from the repo root).
    Cheap stages list their own script as an input, so a code change reruns them. The expensive CV
    stages (players, ball) and Astra do not: they keep finer caches of their own (per chunk or
    window) and are rerun on purpose with --stage."""
    d, w = f"data/{m}", f"work/{m}"
    return [
        {"name": "proxy", "inputs": [SRC],
         "outputs": ["work/proxy/match_360p10.mp4", "work/proxy/match_720p25.mp4", "work/proxy/audio_16k.wav"],
         "cmds": [
             ["ffmpeg", "-n", "-i", SRC, "-vf", "scale=640:360,fps=10", "-c:v", "libx264", "-crf", "28",
              "-preset", "veryfast", "-c:a", "aac", "-ac", "1", "-b:a", "64k", "-movflags", "+faststart",
              "work/proxy/match_360p10.mp4"],
             ["ffmpeg", "-n", "-i", SRC, "-vf", "scale=1280:720,fps=25", "-c:v", "libx264", "-crf", "26",
              "-preset", "veryfast", "-g", "50", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
              "work/proxy/match_720p25.mp4"],
             ["ffmpeg", "-n", "-i", SRC, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
              "work/proxy/audio_16k.wav"]]},
        {"name": "activity", "inputs": ["work/proxy/match_360p10.mp4", "work/proxy/audio_16k.wav", "pipeline/activity.py"],
         "outputs": ["work/activity.csv", "work/rallies_candidates.csv"],
         "cmds": [[PY, "pipeline/activity.py"]]},
        {"name": "calibrate", "inputs": [f"{d}/calibration_guides.json", "pipeline/calibrate.py"],
         "outputs": [f"{d}/calibration.json"],
         "cmds": [[PY, "pipeline/calibrate.py", "--match", m]]},
        {"name": "players", "inputs": [SRC, f"{d}/calibration.json"],
         "outputs": [f"{w}/players.json"],
         "cmds": [[PY, "pipeline/players.py", "all"]]},
        {"name": "ball", "inputs": [SRC, f"{d}/calibration.json", "work/rallies_candidates.csv"],
         "outputs": [f"{w}/ball.json"],
         "cmds": [[PY, "pipeline/ball.py", "--match", m, "--rallies", "work/rallies_candidates.csv"],
                  [PY, "pipeline/ball.py", "--match", m, "--export"]]},
        {"name": "astra_annotate", "astra": True,
         "inputs": ["work/activity.csv"],
         "outputs": [f"{d}/astra/chunks.json"],
         "cmds": [[PY, "pipeline/astra_annotate.py", "plan"], [PY, "pipeline/astra_annotate.py", "run"]]},
        {"name": "astra_merge", "inputs": [f"{w}/astra/overview_*.json", f"{w}/astra/chunk_*.json",
                                           f"{d}/astra/chunks.json", "pipeline/astra_merge.py"],
         "outputs": [f"{d}/astra/overview.json", f"{d}/astra/annotations.json"],
         "cmds": [[PY, "pipeline/astra_merge.py", "all"]]},
        {"name": "astra_endings", "astra": True,
         "inputs": [f"{d}/astra/annotations.json"],
         "outputs": [f"{d}/astra/endings.json"],
         "cmds": [[PY, "pipeline/astra_endings.py", "plan", "--match", m],
                  [PY, "pipeline/astra_endings.py", "run", "--match", m],
                  [PY, "pipeline/astra_endings.py", "merge", "--match", m]]},
        {"name": "fuse", "inputs": [f"{d}/astra/annotations.json", f"{d}/astra/overview.json", f"{d}/astra/chunks.json",
                                    f"{d}/astra/endings.json", f"{d}/astra/adjudication.json", f"{d}/calibration.json", f"{d}/match_config.json",
                                    f"{w}/players.json", f"{w}/ball.json",
                                    "pipeline/fuse.py", "pipeline/score_model.py", "pipeline/model.py"],
         "outputs": [f"{d}/match.json", f"{d}/tracks.json", f"{w}/fuse_report.md"],
         "cmds": [[sys.executable, "pipeline/fuse.py", "--match", m]]},
    ]


def expand(patterns):
    out = []
    for p in patterns:
        out += [Path(x) for x in sorted(glob.glob(str(ROOT / p)))]
    return out


def status(st) -> tuple[str, str]:
    """('fresh'|'stale'|'missing', reason)."""
    outs = expand(st["outputs"])
    globbed = [p for p in st["outputs"] if any(c in p for c in "*?[")]
    plain = [p for p in st["outputs"] if p not in globbed]
    missing = [p for p in plain if not (ROOT / p).exists()]
    if missing or not outs:
        return "missing", f"no {', '.join(missing) or st['outputs'][0]}"
    ins = expand(st["inputs"])
    if not ins:
        return "fresh", "no inputs found (cannot check)"
    newest_in = max(ins, key=lambda p: p.stat().st_mtime)
    oldest_out = min(outs, key=lambda p: p.stat().st_mtime)
    if newest_in.stat().st_mtime > oldest_out.stat().st_mtime:
        return "stale", f"{newest_in.relative_to(ROOT)} is newer than {oldest_out.relative_to(ROOT)}"
    return "fresh", "outputs newer than inputs"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--match", default=MATCH)
    ap.add_argument("--stage", action="append", help="run this stage (repeatable); always reruns it")
    ap.add_argument("--status", action="store_true", help="only report stage freshness")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)     # keep our lines in order with the children's output
    table = stages(a.match)
    names = [s["name"] for s in table]
    for s in a.stage or []:
        if s not in names:
            ap.error(f"unknown stage {s!r}; stages: {', '.join(names)}")
    os.chdir(ROOT)
    for st in table:
        state, why = status(st)
        if a.status:
            print(f"{st['name']:15} {state:8} {why}")
            continue
        named = a.stage and st["name"] in a.stage
        if a.stage and not named:
            continue
        if not named and (state == "fresh" or st.get("astra")):
            if st.get("astra") and state != "fresh":
                print(f"[{st['name']}] {state} ({why}); Astra stage: run it with --stage {st['name']}")
            continue
        print(f"[{st['name']}] running ({'requested' if named else why})")
        for cmd in st["cmds"]:
            print("  $", " ".join(cmd))
            if a.dry_run:
                continue
            rc = subprocess.call(cmd)
            if rc != 0:
                print(f"[{st['name']}] failed with exit code {rc}")
                return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
