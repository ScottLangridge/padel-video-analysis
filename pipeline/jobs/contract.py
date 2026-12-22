"""The worker's contract (docs/WORKER.md): where requests and status live, and the vocabularies.

Standard library only.
"""
from __future__ import annotations

import os
from pathlib import Path

import artefacts
from artefacts import ROOT

def queue_dir() -> Path:
    """work/_queue (not a match: the worker's own folder); $PADEL_QUEUE_DIR overrides it (tests)."""
    return Path(os.environ.get("PADEL_QUEUE_DIR") or ROOT / "work" / "_queue")


def requests_dir() -> Path:
    """<time>-<id>-<kind>.json request files, written by clients, taken by the worker."""
    return queue_dir() / "requests"


def request_log() -> Path:
    """One JSON line per taken request: ok or the error (the worker)."""
    return queue_dir() / "requests.jsonl"


def worker_file() -> Path:
    """The worker's heartbeat: pid, started_at, heartbeat_at, running (the worker)."""
    return queue_dir() / "worker.json"


def rates_file() -> Path:
    """Per-stage seconds per video second from past runs on this machine (the worker)."""
    return queue_dir() / "rates.json"


# request kinds -> required fields (docs/WORKER.md "Requests")
KINDS = {
    "new": ("video",),              # a match from an uploaded file (+ match_id, title, astra)
    "run": ("match",),              # run / continue a match (+ astra)
    "approve": ("match",),          # approve Astra spending (+ calls, input_tokens; default the estimate)
    "confirm": ("match", "items"),  # the person confirmed items of CONFIRM_ITEMS
    "retry": ("match",),            # retry after a failure (+ stage: rerun that local stage first)
    "cancel": ("match",),           # stop the match's job (kills its run.py)
}

# job states
QUEUED, RUNNING, NEEDS_YOU, WAITING_CREDITS, DONE, FAILED, CANCELLED = (
    "queued", "running", "needs_you", "waiting_credits", "done", "failed", "cancelled")
STATES = (QUEUED, RUNNING, NEEDS_YOU, WAITING_CREDITS, DONE, FAILED, CANCELLED)
ACTIVE = (QUEUED, RUNNING, WAITING_CREDITS)     # the worker will run it without anyone's help

# phases of a job, in order: `run.py new`, `calib_ai.py propose` (only when no calibration could be reused),
# `run.py all --no-astra`, the gate (no subprocess), `run.py all --use-approval` (Astra, ball, shots, fuse)
PHASE_NEW, PHASE_CALIB, PHASE_LOCAL, PHASE_GATE, PHASE_ASTRA, PHASE_END = "new", "calib", "local", "gate", "astra", "end"

# needs-you reasons: id -> what the phone and the web say
NEEDS = {
    "calibration": "Calibrate the court (no earlier match has the same camera)",
    "players": "Confirm the players",
    "facts": "Confirm the match facts",
    "astra_approval": "Approve the Astra spend",
    "astra_login": "Astra login expired: run `docker compose run --rm pipeline codex login --device-auth`",
}
# `calibration` with an AI proposal to check (its "proposal": calib_status.proposal()); the confirmation is the
# points file's "status": "confirmed" (web/calibrate.html), not a `confirm` request
CALIBRATION_PROPOSED_TEXT = "Check and confirm the AI's court points (no earlier match has the same camera)"
# `calibration` with "quality": the calibrate stage's fit failed the unattended gate (calib_status.quality_problems,
# in "error"); it leaves when the points file changes (refined / confirmed again) or on `run` (go on as it is)
CALIBRATION_QUALITY_TEXT = "Check the court calibration: the fit looks poor (fix the points, or Run to go on as it is)"
CONFIRM_ITEMS = ("players", "facts")       # what a `confirm` request may confirm (needed before Astra)

TEST_PREFIX = "zz-test-"                   # temporary test matches (scripts/test.sh TEMP_PREFIX): never the live worker's
CREDITS_WAIT_S = 5 * 3600                  # Astra credits refresh every 5 h (AGENTS.md)


def job_path(m: str) -> Path:
    """work/<m>/job.json: the job's state and live status (docs/WORKER.md "Status")."""
    return artefacts.work_dir(m) / "job.json"


def logs_dir(m: str) -> Path:
    return artefacts.work_dir(m) / "logs"
