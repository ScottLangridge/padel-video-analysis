"""Where a match's court calibration stands, from its files (docs/CALIBRATION.md "New match"); read by
the calibrate stage (orchestrator/local_stages.py), the AI first pass (calib_ai.py) and the worker
(jobs/runner.py), so the confirmation is one mechanism: data/<m>/calibration_points.json "status".

  points_status(m)  None (no file), PROPOSED (the AI's, not confirmed yet) or CONFIRMED (a person
                    confirmed it in web/calibrate.html, or clicked / wrote it before statuses existed)
  state(m)          READY (guides to calibrate from: same-camera reuse, or confirmed points),
                    PROPOSED (an AI proposal waits for a person), NONE (neither: the AI pass is next)
  proposal(m)       the AI record's score summary of a proposal, for the worker's needs-you item

Standard library only.
"""
from __future__ import annotations

import json

import artefacts

# calibration_points.json "status" (absent in files saved before 2026-12-22: confirmed by whoever clicked them)
PROPOSED, CONFIRMED = "proposed", "confirmed"
READY, NONE = "ready", "none"


def _points(match: str) -> dict | None:
    p = artefacts.artefact(match, "calibration_points")
    if not p.exists():
        return None
    try:
        doc = json.loads(p.read_text())
    except json.JSONDecodeError:
        doc = {}
    return doc if isinstance(doc, dict) else {}


def points_status(match: str) -> str | None:
    """None when the file is absent; PROPOSED or CONFIRMED (no status, or unreadable: a person's file)."""
    doc = _points(match)
    return None if doc is None else (PROPOSED if doc.get("status") == PROPOSED else CONFIRMED)


def state(match: str) -> str:
    st = points_status(match)
    if st == PROPOSED:
        return PROPOSED
    if st == CONFIRMED or artefacts.artefact(match, "calibration_guides").exists():
        return READY
    return NONE


def proposal(match: str) -> dict | None:
    """{"ok", "why", "rms_px", "points"} of the AI proposal's score, or None without a proposal."""
    doc = _points(match)
    if not doc or doc.get("status") != PROPOSED:
        return None
    sc = (doc.get("ai") or {}).get("score") or {}
    return {"ok": bool(sc.get("ok")), "why": sc.get("why"), "rms_px": sc.get("rms_px"),
            "points": len(doc.get("points") or {})}
