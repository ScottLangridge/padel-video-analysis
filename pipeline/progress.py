"""Stage progress: the one convention for "how far is the running stage" (docs/WORKER.md "Progress").

A stage that can count its work writes work/<m>/progress/<stage>.json while it runs (each file has one
writer: the stage named in it):

  {"stage": "players", "done": 12, "total": 60, "unit": "chunks", "updated_at": "2026-12-22T10:00:00"}

Stages that report today: proxy (seconds of source encoded, from ffmpeg -progress), players (detection
chunks), ball (rallies tracked). Every other stage is indeterminate (no file). Readers (the worker's
status, docs/WORKER.md) treat a file older than the stage's current run as absent.

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

import artefacts
import jsonio

DIR = "progress"
MIN_INTERVAL_S = 2.0        # report() writes at most this often per stage (the last call always writes)
_last: dict[tuple[str, str], float] = {}


def path(m: str, stage: str) -> Path:
    return artefacts.work_dir(m) / DIR / f"{stage}.json"


def report(m: str, stage: str, done: float, total: float, unit: str, *, force: bool = False) -> None:
    """Record that `done` of `total` `unit`s of the stage are done (throttled; force or done >= total
    always writes). Never raises: progress is a nicety, a full disk must not fail the stage."""
    now = time.monotonic()
    if not force and done < total and now - _last.get((m, stage), -1e9) < MIN_INTERVAL_S:
        return
    _last[(m, stage)] = now
    try:
        p = path(m, stage)
        p.parent.mkdir(parents=True, exist_ok=True)
        jsonio.write_json(p, {"stage": stage, "done": round(float(done), 3), "total": round(float(total), 3),
                              "unit": unit, "updated_at": dt.datetime.now().isoformat(timespec="seconds")},
                          indent=None)
    except OSError:
        pass


def read(m: str, stage: str) -> dict | None:
    """The stage's last progress record, or None (no file, unreadable)."""
    try:
        r = json.loads(path(m, stage).read_text())
    except (OSError, ValueError):
        return None
    return r if isinstance(r, dict) and r.get("total") else None


def ffmpeg_out_time(line: str) -> float | None:
    """Seconds of output written, from one line of `ffmpeg -progress` (out_time_us=..., else
    out_time_ms=..., which ffmpeg also gives in microseconds), else None ("N/A", other keys)."""
    key, _, val = line.strip().partition("=")
    if key in ("out_time_us", "out_time_ms"):
        try:
            return max(0.0, int(val) / 1e6)
        except ValueError:
            return None
    return None
