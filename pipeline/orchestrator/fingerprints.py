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
"outputs": fp}}}, under a per-match lock (match_lock: work/<m>/stage_state.lock).

Standard library only.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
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


def _valid_fp(fp) -> bool:
    return isinstance(fp, dict) and all(isinstance(v, list) and len(v) == 3 for v in fp.values())


def valid(rec) -> bool:
    """A record has every key explain() reads, in the shape fingerprint() writes."""
    return (isinstance(rec, dict) and isinstance(rec.get("how"), str) and isinstance(rec.get("at"), str)
            and _valid_fp(rec.get("inputs")) and _valid_fp(rec.get("outputs")))


def read(m: str) -> tuple[dict, str | None]:
    """(name -> record, problem): ({}, None) without a file; ({}, why) when it cannot be read. A
    single malformed record is the caller's to reject (valid())."""
    p = state_path(m)
    if not p.exists():
        return {}, None
    try:
        recs = json.loads(p.read_text()).get("stages")
    except (OSError, ValueError, AttributeError) as e:
        return {}, f"unreadable {p.name} ({type(e).__name__})"
    return (recs, None) if isinstance(recs, dict) else ({}, f"unreadable {p.name} (no stages)")


def load(m: str) -> dict:
    """name -> record of every stage with a recorded fingerprint ({} when there is none or it is unreadable)."""
    return read(m)[0]


def save(m: str, name: str, how: str, inputs: dict, outputs: dict, at: str | None = None) -> None:
    """Record one stage's fingerprints (read, update, atomic write: the other stages' records stay;
    callers hold match_lock, so no other run.py writes in between). `at`: keep an earlier time."""
    recs = load(m)
    recs[name] = {"how": how, "at": at or dt.datetime.now().isoformat(timespec="seconds"),
                  "inputs": inputs, "outputs": outputs}
    state_path(m).parent.mkdir(parents=True, exist_ok=True)
    jsonio.write_json(state_path(m), {"_doc": "written by pipeline/run.py only (orchestrator/fingerprints.py)",
                                      "stages": recs}, indent=1)


@contextlib.contextmanager
def match_lock(m: str):
    """One run.py that runs stages or records fingerprints per match at a time (`all`, `--stage`,
    `accept`): a second one exits at once instead of losing the other's records. `status` takes no
    lock (it only reads; the record is replaced atomically)."""
    p = state_path(m).with_suffix(".lock")
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(f"another run.py is running stages or `accept` on {m} ({p.name} is locked); "
                             "wait for it to finish") from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def lock_held(m: str) -> bool:
    """Is a run.py holding the match's lock right now (match_lock)? For callers that would rather wait
    than start a run.py that exits at once (the worker)."""
    p = state_path(m).with_suffix(".lock")
    if not p.exists():
        return False
    with open(p) as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False
