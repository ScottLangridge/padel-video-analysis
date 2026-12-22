"""Where a match's court calibration stands, from its files (docs/CALIBRATION.md "New match"); read by
the calibrate stage (orchestrator/local_stages.py), the AI first pass (calib_ai.py) and the worker
(jobs/runner.py), so the confirmation is one mechanism: data/<m>/calibration_points.json "status".

  points_status(m)  None (no file), PROPOSED (the AI's, not confirmed yet) or CONFIRMED (a person
                    confirmed it in web/calibrate.html, or clicked / wrote it before statuses existed)
  state(m)          READY (guides to calibrate from: same-camera reuse, or confirmed points),
                    PROPOSED (an AI proposal waits for a person), NONE (neither: the AI pass is next)
  proposal(m)       the AI record's score summary of a proposal, for the worker's needs-you item
  quality_problems(m)  what is wrong with the fit in data/<m>/calibration.json ([] when fine): the
                    unattended quality gate after the calibrate stage (GATE_ENV, below)

Standard library only.
"""
from __future__ import annotations

import json

import artefacts

# calibration_points.json "status" (absent in files saved before 2026-12-22: confirmed by whoever clicked them)
PROPOSED, CONFIRMED = "proposed", "confirmed"
READY, NONE = "ready", "none"

# Fit quality limits, shared by the AI pass's score (calib_ai.py) and the unattended gate (quality_problems).
# docs/CALIBRATION.md: court7 1.0 px RMS, court3 1.0; a drift median above ~2 px means the camera moved.
OK_RMS_PX = 2.5             # landmark homography RMS
OK_MIN_INLIER = 0.3         # every guide line's inlier fraction (side-wall edges: ~0.45-0.6 on good fits)
OK_DRIFT_PX = 2.0           # drift median at every check time
# The worker sets GATE_ENV=1 for its run.py children: the calibrate stage then exits QUALITY_RC when
# quality_problems() finds any, instead of letting players / ball / Astra run on a poor calibration
# nobody looked at (local_stages.run_calibrate; docs/WORKER.md "Calibration").
GATE_ENV = "PADEL_CALIB_GATE"
QUALITY_RC = 6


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


def quality_problems(match: str) -> list[str]:
    """Why the fit in data/<m>/calibration.json (calibrate.py) is not good enough to run on unattended:
    landmark RMS, per-line inlier fractions, drift medians. [] when fine or when there is none."""
    try:
        cal = json.loads(artefacts.artefact(match, "calibration").read_text())
    except (OSError, ValueError):
        return []
    ext = cal.get("ext") or {}
    why = []
    rms = cal.get("reprojection_error_px")
    if isinstance(rms, (int, float)) and rms > OK_RMS_PX:
        why.append(f"landmarks fit {rms:.1f} px RMS (> {OK_RMS_PX})")
    weak = [f"{k} {v['inliers'] / v['samples']:.2f}" for k, v in (ext.get("lines") or {}).items()
            if isinstance(v, dict) and v.get("samples") and v.get("inliers", 0) / v["samples"] < OK_MIN_INLIER]
    if weak:
        why.append(f"line(s) not found cleanly: {', '.join(weak)} (inlier fraction < {OK_MIN_INLIER})")
    drift = [d for d in ext.get("drift") or [] if isinstance(d.get("median_px"), (int, float))
             and d["median_px"] > OK_DRIFT_PX]
    if drift:
        why.append(f"the camera moves: drift median {max(d['median_px'] for d in drift)} px at "
                   f"{', '.join(str(d.get('t')) + ' s' for d in drift)} (> {OK_DRIFT_PX})")
    return why
