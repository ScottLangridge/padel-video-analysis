"""The job record of a match, work/<m>/job.json: written by the worker only (atomic), read by the web
and `worker.py status`. Its fields are the status contract (docs/WORKER.md "Status").

  {"match", "state", "phase", "astra": bool, "needs": [{"id", "text", ...}], "wait_until", "error":
   {"stage", "rc", "message", "log"}, "confirmed": {item: time}, "video", "title", "retry_stage",
   "live": {"stage", "stage_started_at", "percent", "done", "total", "unit", "eta_s", "updated_at"},
   "log", "queued_at", "created_at", "updated_at", "history": [{"at", "state", "phase", "note"}],
   "notified"}

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json

import artefacts
import jsonio

from .contract import NEEDS, PHASE_LOCAL, PHASE_NEW, QUEUED, RUNNING, STATES, TEST_PREFIX, job_path

HISTORY = 30        # history entries kept


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def load(m: str) -> dict | None:
    try:
        j = json.loads(job_path(m).read_text())
    except (OSError, ValueError):
        return None
    return j if isinstance(j, dict) and j.get("state") in STATES else None


def save(job: dict) -> None:
    job["updated_at"] = now()
    p = job_path(job["match"])
    p.parent.mkdir(parents=True, exist_ok=True)
    jsonio.write_json(p, job, indent=1)


def all_jobs(prefix: str = "") -> list[dict]:
    """Every match's job record (work/*/job.json; only matches named prefix* when given, never a running
    test's without one), oldest queued first."""
    paths = [p for p in sorted(artefacts.ROOT.joinpath("work").glob(f"{prefix}*/job.json"))
             if prefix or not p.parent.name.startswith(TEST_PREFIX)]      # running tests' matches are theirs
    jobs = [j for j in (load(p.parent.name) for p in paths) if j]
    return sorted(jobs, key=lambda j: (j.get("queued_at") or "", j["match"]))


def new_job(m: str, *, astra: bool = True, video: str | None = None, title: str | None = None,
            has_config: bool = False) -> dict:
    t = now()
    return {"match": m, "state": QUEUED, "phase": PHASE_LOCAL if has_config else PHASE_NEW, "astra": astra,
            "needs": [], "wait_until": None, "error": None, "confirmed": {}, "video": video, "title": title,
            "retry_stage": None, "live": None, "log": None, "queued_at": t, "created_at": t, "updated_at": t,
            "history": [{"at": t, "state": QUEUED, "phase": PHASE_LOCAL if has_config else PHASE_NEW,
                         "note": "created"}],
            "notified": None}


def transition(job: dict, state: str, note: str = "", *, phase: str | None = None, needs: list | None = None,
               **fields) -> dict:
    """Move the job to `state` (and `phase`), with a history entry; needs (reason ids or dicts) only in
    needs_you; error and wait_until are cleared unless given. Returns the job (changed in place)."""
    assert state in STATES, state
    if phase is not None:
        job["phase"] = phase
    job["state"] = state
    job["needs"] = [n if isinstance(n, dict) else {"id": n, "text": NEEDS[n]} for n in (needs or [])]
    job["error"] = fields.pop("error", None)
    job["wait_until"] = fields.pop("wait_until", None)
    job.update(fields)
    if state == QUEUED and not job.get("queued_at"):
        job["queued_at"] = now()
    if state == RUNNING:
        job["notified"] = None      # the job works again: its next needs-you / done / failed is news
    else:
        job["live"] = None
    job["history"] = (job.get("history") or [])[-(HISTORY - 1):] + [
        {"at": now(), "state": state, "phase": job["phase"], "note": note}]
    return job


def need_ids(job: dict) -> list[str]:
    return [n["id"] for n in job.get("needs") or []]
