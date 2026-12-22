"""The record of the current or last `run.py all` / `--stage` run of a match: which stage runs now, since
when, which stages finished, and how the run ended. work/<m>/progress/_run.json, written only by
execute (here); read by the worker for its status (docs/WORKER.md "Progress"). Dry runs write none.

  {"pid": 123, "mode": "all", "started_at": "...", "stage": "players", "stage_started_at": "...",
   "stages": [{"stage": "proxy", "started_at": "...", "ended_at": "...", "rc": 0}, ...],
   "finished_at": null | "...", "rc": null | 0, "failed_stage": null | "players",
   "needs_approval": null | {"stage", "calls", "input_tokens", "why"}}   (--use-approval: what was not covered)

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

import jsonio
import progress


def path(m: str) -> Path:
    return progress.path(m, "_run")


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def read(m: str) -> dict | None:
    try:
        r = json.loads(path(m).read_text())
    except (OSError, ValueError):
        return None
    return r if isinstance(r, dict) else None


class RunRecord:
    """start(stage) / end(stage, rc) / finish(rc); every call rewrites the file atomically. A no-op
    when `enabled` is False (dry runs)."""

    def __init__(self, m: str, mode: str, enabled: bool = True):
        self.m, self.enabled = m, enabled
        self.doc = {"pid": os.getpid(), "mode": mode, "started_at": _now(), "stage": None,
                    "stage_started_at": None, "stages": [], "finished_at": None, "rc": None, "failed_stage": None,
                    "needs_approval": None}
        self._write()

    def _write(self) -> None:
        if not self.enabled:
            return
        path(self.m).parent.mkdir(parents=True, exist_ok=True)
        jsonio.write_json(path(self.m), self.doc, indent=1)

    def start(self, stage: str) -> None:
        self.doc.update(stage=stage, stage_started_at=_now())
        self._write()

    def end(self, stage: str, rc: int) -> None:
        self.doc["stages"].append({"stage": stage, "started_at": self.doc["stage_started_at"], "ended_at": _now(),
                                   "rc": rc})
        self.doc.update(stage=None, stage_started_at=None, failed_stage=stage if rc else None)
        self._write()

    def needs_approval(self, stage: str | None, calls: int, input_tokens: int, why: str) -> None:
        self.doc["needs_approval"] = {"stage": stage, "calls": calls, "input_tokens": input_tokens, "why": why}
        self._write()

    def finish(self, rc: int) -> None:
        self.doc.update(finished_at=_now(), rc=rc)
        self._write()
