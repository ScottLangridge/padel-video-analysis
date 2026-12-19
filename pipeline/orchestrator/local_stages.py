"""The stages run in-process (the stage table's `fn`): the proxies and the calibration.

Standard library only.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import artefacts
import config as C
import media  # ffmpeg / ffprobe (standard library only)

from .common import PY, rel


def make_proxies(m: str, dry: bool = False) -> int:
    """360p10 (activity, Astra clips), 720p25 (the browser), 16 kHz mono wav (activity). Each is
    written to a temp name and renamed, so an interrupted encode is never taken for a proxy."""
    src = C.video(m)
    md = C.media(m)
    for k in ("p360", "p720", "audio"):
        out = md[k]
        if out.exists():
            continue
        tmp = out.with_name(out.stem + ".part" + out.suffix)
        cmd = media.ffmpeg_argv("-i", src, *media.PROXY_ARGS[k], tmp, log_flag="-v", nostats=True)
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


def probe(video: Path) -> dict:
    j = media.probe_json(video, "stream=codec_type,width,height,r_frame_rate:format=duration")
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    num, den = (int(x) for x in v["r_frame_rate"].split("/"))
    return {"width": int(v["width"]), "height": int(v["height"]), "fps": round(num / den, 3) if den else None,
            "duration": round(float(j["format"]["duration"]), 3),
            "has_audio": any(s["codec_type"] == "audio" for s in j["streams"])}
