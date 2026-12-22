"""The job state machine's decisions (docs/WORKER.md "States"): pure functions from what happened to the
next state, so they are tested without running anything. The runner gathers the facts and applies them.

  after_phase(job, phase, rc, run, log_tail)   a phase ended (exit code, its run record, log tail; for `new`,
                                               `calib` and the calibrate stage also the calibration state)
  gate(job, pending_calls, approved, estimate) between the free phases and Astra: who must do what first

Each returns a Decision: the next state and phase, the needs-you reasons, a note, and extra fields.

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from orchestrator.astra_approval import NEEDS_APPROVAL

from calib_status import NONE, PROPOSED, QUALITY_RC

from .contract import (CALIBRATION_PROPOSED_TEXT, CALIBRATION_QUALITY_TEXT, CONFIRM_ITEMS, CREDITS_WAIT_S, DONE, FAILED, NEEDS, NEEDS_YOU,
                       PHASE_ASTRA, PHASE_CALIB, PHASE_END, PHASE_GATE, PHASE_LOCAL, PHASE_NEW, QUEUED,
                       WAITING_CREDITS)

RC_CALIBRATION = 2      # the calibrate stage: no confirmed points and no same-camera match (local_stages)
RC_QUOTA = 3            # an Astra runner stopped on credits / rate limit (astra.py, astra_job.py)
# codex's own words when it cannot authenticate (2026-12-19: "Your access token could not be refreshed",
# `codex plugin list`: "401 Unauthorized", "Could not parse your authentication token. Please try signing in
# again."). Only a hint in the failure note: needs-you `astra_login` takes a failing fresh login check.
CODEX_AUTH_RE = re.compile(r"401 Unauthorized|could not be refreshed|sign(ing)? in again|"
                           r"authentication token", re.I)
LOCKED_RE = re.compile(r"is locked\)?; wait for it to finish")    # fingerprints.match_lock's refusal
NEXT = {PHASE_NEW: PHASE_LOCAL, PHASE_LOCAL: PHASE_GATE, PHASE_ASTRA: PHASE_END}


@dataclass
class Decision:
    state: str
    phase: str
    note: str
    needs: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)


def approval_need(estimate: dict | None) -> dict:
    return {"id": "astra_approval", "text": NEEDS["astra_approval"], "estimate": estimate}


def calibration_need(proposal: dict | None = None, error: str | None = None, quality: str | None = None,
                     at: str | None = None) -> dict:
    """needs-you `calibration`: with the AI proposal's score summary to check, or why there is none, or
    (quality) why the calibrate stage's fit failed the unattended gate (`at`: when; a points file changed
    after it wakes the job)."""
    if quality:
        return {"id": "calibration", "text": CALIBRATION_QUALITY_TEXT, "error": quality, "quality": True, "at": at}
    if proposal:
        return {"id": "calibration", "text": CALIBRATION_PROPOSED_TEXT, "proposal": proposal}
    return {"id": "calibration", "text": NEEDS["calibration"], **({"error": error} if error else {})}


def calibration_next(calib: str | None, proposal: dict | None, note: str) -> Decision:
    """No usable calibration yet: the AI first pass when nothing is there, else a person (the proposal)."""
    if calib == NONE:
        return Decision(QUEUED, PHASE_CALIB, f"{note}: AI first pass next")
    return Decision(NEEDS_YOU, PHASE_LOCAL, note, [calibration_need(proposal)])


def quality_reason(log_tail: str) -> str:
    """The calibrate stage's "calibration quality: ..." line (local_stages.quality_gate)."""
    hits = [l.strip() for l in log_tail.splitlines() if l.strip().startswith("calibration quality:")]
    return hits[-1].split(":", 1)[1].strip()[:400] if hits else "the fit failed the quality checks (see the log)"


def error_message(log_tail: str, lines: int = 6, chars: int = 600) -> str:
    tail = [l for l in log_tail.splitlines() if l.strip()][-lines:]
    return "\n".join(tail)[-chars:]


def after_phase(job: dict, phase: str, rc: int, run: dict | None, log_tail: str, *,
                now: dt.datetime | None = None, estimate: dict | None = None, calib: str | None = None,
                proposal: dict | None = None, login: tuple[bool, str] | None = None) -> Decision:
    """The next state after `run.py` (or calib_ai.py for `calib`) ran `phase` and exited with `rc`. run: its
    run record (orchestrator/run_record.py; None for `new` and `calib`). estimate: what the approval must cover
    (rc 5). calib: calib_status.state() now; proposal: calib_status.proposal() (the AI's score). login: a
    fresh astra_login.check() (ok, why), made by the runner only when an Astra-kind stage failed."""
    now = now or dt.datetime.now()
    failed_stage = (run or {}).get("failed_stage")
    if phase == PHASE_CALIB:
        if rc == 0 and proposal:
            return Decision(NEEDS_YOU, PHASE_LOCAL, f"AI calibration proposed (score {'ok' if proposal['ok'] else 'NOT ok'})",
                            [calibration_need(proposal)])
        why = error_message(log_tail, lines=1, chars=300) or f"exit {rc}"
        return Decision(NEEDS_YOU, PHASE_LOCAL, f"AI calibration failed: {why}", [calibration_need(error=why)])
    if phase == PHASE_NEW and rc == 0 and calib in (NONE, PROPOSED):
        return calibration_next(calib, proposal, "no same-camera calibration")
    if rc == 0:
        nxt = NEXT[phase]
        return Decision(DONE if nxt == PHASE_END else QUEUED, nxt, f"{phase} done")
    if LOCKED_RE.search(log_tail):
        return Decision(QUEUED, phase, "another run.py holds the match's lock: will retry")
    if phase == PHASE_LOCAL and rc == RC_CALIBRATION and failed_stage == "calibrate":
        return calibration_next(calib, proposal, "no calibration")
    if phase == PHASE_LOCAL and rc == QUALITY_RC and failed_stage == "calibrate":
        why = quality_reason(log_tail)
        return Decision(NEEDS_YOU, PHASE_LOCAL, f"calibration quality: {why}",
                        [calibration_need(quality=why, at=now.isoformat(timespec="seconds"))])
    if phase == PHASE_ASTRA and rc == RC_QUOTA:
        until = (now + dt.timedelta(seconds=CREDITS_WAIT_S)).isoformat(timespec="seconds")
        return Decision(WAITING_CREDITS, PHASE_ASTRA, f"Astra credits or rate limit ({failed_stage})",
                        extra={"wait_until": until})
    if phase == PHASE_ASTRA and rc == NEEDS_APPROVAL:
        return Decision(NEEDS_YOU, PHASE_GATE, f"the Astra approval does not cover {failed_stage or 'the run'}",
                        [approval_need(estimate)])
    if phase == PHASE_ASTRA and login is not None and not login[0]:
        return Decision(NEEDS_YOU, PHASE_GATE, f"codex cannot log in: {login[1]}", ["astra_login"])
    stage = failed_stage or phase
    hint = " (codex reported a login error, but the login check passes now)" \
        if login is not None and CODEX_AUTH_RE.search(log_tail) else ""
    return Decision(FAILED, phase, f"{stage} failed (exit {rc}){hint}",
                    extra={"error": {"stage": stage, "rc": rc, "message": error_message(log_tail),
                                     "log": job.get("log")}})


def gate(job: dict, pending_calls: int, approved: bool, estimate: dict | None) -> Decision:
    """After the free stages: done (no Astra wanted), needs you (confirmations, approval) or on to Astra.
    pending_calls: Astra calls the run would make (estimate); approved: the stored approval covers them."""
    if not job.get("astra", True):
        return Decision(DONE, PHASE_END, "done without Astra (astra: false)")
    needs = [i for i in CONFIRM_ITEMS if i not in (job.get("confirmed") or {})]
    if pending_calls > 0 and not approved:
        needs.append(approval_need(estimate))
    if needs:
        return Decision(NEEDS_YOU, PHASE_GATE, "waiting for you before Astra", needs)
    return Decision(QUEUED, PHASE_ASTRA, "on to Astra" if pending_calls else "no Astra call due: on to ball/shots/fuse")
