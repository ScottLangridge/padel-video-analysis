"""The stages run in-process (the stage table's `fn`): the proxies and the calibration.

Standard library only.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import artefacts
import calib_status
import config as C
import media  # ffmpeg / ffprobe (standard library only)
import progress

from .common import PY, rel


def proxy_argv(src, outs: dict) -> list[str]:
    """ONE ffmpeg pass that decodes the source once and writes every proxy in `outs` (key -> path),
    each with its own media.PROXY_ARGS (same settings as one encode per proxy), reporting progress
    on stdout (`-progress pipe:1`: key=value lines, out_time_us among them)."""
    args = [a for k, out in outs.items() for a in (*media.PROXY_ARGS[k], out)]
    return media.ffmpeg_argv("-progress", "pipe:1", "-i", src, *args, log_flag="-v", nostats=True)


def _encode(cmd: list, m: str, duration: float) -> int:
    """Run an encode from proxy_argv, turning its -progress lines into progress.report (seconds)."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
    for line in p.stdout:
        t = progress.ffmpeg_out_time(line)
        if t is not None:
            progress.report(m, "proxy", min(t, duration), duration, "s")
    return p.wait()


def make_proxies(m: str, dry: bool = False) -> int:
    """360p10 (activity, Astra clips), 720p25 (the browser), 16 kHz mono wav (activity), the missing
    ones in one decode of the source (proxy_argv; until 2026-12-22 one full decode each). Each is
    written to a temp name and renamed when the pass succeeds, so an interrupted encode is never taken
    for a proxy. Progress: work/<m>/progress/proxy.json (pipeline/progress.py)."""
    src = C.video(m)
    md = C.media(m)
    todo = {k: md[k] for k in ("p360", "p720", "audio") if not md[k].exists()}
    if not todo:
        return 0
    info = None if dry else probe(src)
    tmp = {k: out.with_name(out.stem + ".part" + out.suffix) for k, out in todo.items()}
    silent = "audio" in todo and info is not None and not info["has_audio"]
    cmds = []
    if silent:
        # no sound track: a silent wav of the same length, so activity runs on motion alone
        print("  the video has no audio: writing a silent wav (activity uses motion only)")
        cmds.append(media.ffmpeg_argv("-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", info["duration"],
                                      "-c:a", "pcm_s16le", tmp["audio"], log_flag="-v", nostats=True))
    video_outs = {k: p for k, p in tmp.items() if not (silent and k == "audio")}
    if video_outs:
        cmds.append(proxy_argv(src, video_outs))
    for cmd in cmds:
        print("  $", " ".join(map(str, cmd)))
    if dry:
        return 0
    for out in todo.values():
        out.parent.mkdir(parents=True, exist_ok=True)
    for cmd in cmds:
        rc = _encode(cmd, m, info["duration"]) if "-progress" in cmd else subprocess.call(cmd)
        if rc != 0:
            for t in tmp.values():
                t.unlink(missing_ok=True)
            return rc
    for k, out in todo.items():
        tmp[k].rename(out)
    progress.report(m, "proxy", info["duration"], info["duration"], "s", force=True)
    return 0


def run_calibrate(m: str, dry: bool = False) -> int:
    """Guides (clicked points newer than the guides win; else a same-camera match) ->
    calibrate.py. Exit 2 with instructions when neither exists, or when the points are an AI proposal
    nobody has confirmed yet (the worker waits for the confirmation: docs/WORKER.md)."""
    guides, points = artefacts.artefact(m, "calibration_guides"), artefacts.artefact(m, "calibration_points")
    steps = []
    newer = points.exists() and (not guides.exists() or points.stat().st_mtime > guides.stat().st_mtime)
    if newer and calib_status.points_status(m) == calib_status.PROPOSED:
        print(f"  {rel(points)} is the AI's proposal (pipeline/calib_ai.py), not confirmed yet")
        print_calibration_help(m)
        return 2
    if newer:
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
    if dry:
        return 0
    print(f"  check the overlays in work/{m}/calib_check/ (overlay_background.jpg): the red and green "
          "court lines must sit on the painted lines")
    return quality_gate(m)


def quality_gate(m: str) -> int:
    """Unattended runs (the worker sets calib_status.GATE_ENV): a fit with quality problems stops the run
    here (exit calib_status.QUALITY_RC) before players, ball and Astra use it; a person checks it."""
    problems = calib_status.quality_problems(m)
    if problems:
        print(f"  calibration quality: {'; '.join(problems)}")
    if problems and os.environ.get(calib_status.GATE_ENV) == "1":
        print(f"  unattended run ({calib_status.GATE_ENV}=1): stopping before the stages that use the calibration")
        return calib_status.QUALITY_RC
    return 0


def print_calibration_help(m: str) -> None:
    print(f"""
Calibration needs the court landmarks once per camera position (docs/CALIBRATION.md "New match"):
  1. AI first pass: python3 pipeline/calib_ai.py propose --match {m}
     (one Claude call, ~1 min; the worker runs it by itself) writes data/{m}/calibration_points.json
     with "status": "proposed";
  2. a person confirms or refines it: `node src/server.js`, open http://localhost:3000/calibrate.html?match={m},
     drag / add / remove points and press Confirm points (or, without the AI pass, click the visible landmarks);
  * or by hand / as an agent: look at work/{m}/calib/background.jpg and write
    data/{m}/calibration_points.json = {{"image_size": [w, h], "points": {{"far_left_corner": [u, v], ...}}}}
    (names: pipeline/calib_setup.py LANDMARKS; >= 4, not all on one line; raw source pixels).
Then: python3 pipeline/run.py calibrate --match {m} (the worker continues by itself once the points are confirmed)""")


def probe(video: Path) -> dict:
    j = media.probe_json(video, "stream=codec_type,width,height,r_frame_rate:format=duration")
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    num, den = (int(x) for x in v["r_frame_rate"].split("/"))
    return {"width": int(v["width"]), "height": int(v["height"]), "fps": round(num / den, 3) if den else None,
            "duration": round(float(j["format"]["duration"]), 3),
            "has_audio": any(s["codec_type"] == "audio" for s in j["streams"])}
