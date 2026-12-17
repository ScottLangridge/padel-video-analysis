"""The viewer's own ball marker at given times, from Python (scripts/ball-marker.mjs, the code path
of scripts/ball-bench.mjs)."""
from __future__ import annotations

import json
import subprocess

from tools.ball import ROOT


def viewer_markers(match_dir, times, tracks=None) -> list[dict]:
    """[{t, point: [u, v] source px | None, conf, run}] for each time (s), from data/<m>/match.json
    in match_dir with its tracks.json, or with the sidecar `tracks` (tracks.json or ball.json)."""
    cmd = ["node", str(ROOT / "scripts" / "ball-marker.mjs"), str(match_dir)]
    if tracks is not None:
        cmd.append(str(tracks))
    p = subprocess.run(cmd, input=json.dumps(list(times)), capture_output=True, text=True, check=True, cwd=ROOT)
    return json.loads(p.stdout)
