"""Content fingerprints of a stage's files, and the per-match record of them.

A fingerprint maps each file (repo-relative: key()) to [size, mtime_ns, sha256 of the content]. Two
fingerprints differ on a file when its size or hash differs; the mtime is only the shortcut that
saves reading it: a file whose size and mtime_ns equal the recorded ones keeps the recorded hash
unread. That is the same trust the old mtime rule placed in modification times (a content change
always moves the mtime), so it never misses a change the mtime rule caught, and it keeps a status
call cheap when the inputs include multi-GB videos. A file whose mtime moved is read and hashed
(once per process: _sha256 is memoised on path, size and mtime), so a same-bytes rewrite, a git
checkout or a merge is recognised as unchanged.

The record is work/<m>/stage_state.json, written only by run.py (after a stage succeeds, and by
`run.py accept`): {"stages": {name: {"how": "run" | "accept", "at": iso time, "inputs": fp,
"outputs": fp}}}.

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import functools
import hashlib
import json
from pathlib import Path

import artefacts
import jsonio
from artefacts import ROOT


STATE_FILE = "stage_state.json"


def state_path(m: str) -> Path:
    return artefacts.work_dir(m) / STATE_FILE


@functools.lru_cache(maxsize=None)
def _sha256(path: str, size: int, mtime_ns: int) -> str:
    """The file's content hash; size and mtime_ns are the memo key (a changed file is read again)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def key(p: Path) -> str:
    """A file's name in a fingerprint: repo-relative as the stage table spells it, symlinks NOT
    resolved (a worktree with work/ linked to the main checkout names the files as the main one)."""
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return str(p)


def fingerprint(paths: list[Path], known: dict | None = None) -> dict[str, list]:
    """rel path -> [size, mtime_ns, sha256]. A file whose size and mtime_ns equal its entry in
    `known` (an earlier fingerprint) keeps that hash without being read (module docstring)."""
    out = {}
    for p in paths:
        st = p.stat()
        k = key(p)
        old = (known or {}).get(k)
        if old and old[0] == st.st_size and old[1] == st.st_mtime_ns:
            out[k] = old
        else:
            out[k] = [st.st_size, st.st_mtime_ns, _sha256(str(p), st.st_size, st.st_mtime_ns)]
    return out


def changed(old: dict, new: dict) -> list[str]:
    """The files whose content differs (size or hash), or that are in only one of the two."""
    return sorted(k for k in old.keys() | new.keys()
                  if k not in old or k not in new or (old[k][0], old[k][2]) != (new[k][0], new[k][2]))


def load(m: str) -> dict:
    """name -> record of every stage with a recorded fingerprint ({} when there is none)."""
    try:
        return json.loads(state_path(m).read_text()).get("stages") or {}
    except (OSError, ValueError, AttributeError):
        return {}


def save(m: str, name: str, how: str, inputs: dict, outputs: dict) -> None:
    """Record one stage's fingerprints (read, update, atomic write: the other stages' records stay)."""
    recs = load(m)
    recs[name] = {"how": how, "at": dt.datetime.now().isoformat(timespec="seconds"),
                  "inputs": inputs, "outputs": outputs}
    state_path(m).parent.mkdir(parents=True, exist_ok=True)
    jsonio.write_json(state_path(m), {"_doc": "written by pipeline/run.py only (orchestrator/fingerprints.py)",
                                      "stages": recs}, indent=1)
