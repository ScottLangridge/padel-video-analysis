"""The question and the answer of the AI calibration first pass (pipeline/calib_ai.py): which
landmarks the model may report, the prompt text, the JSON schema of its answer, and the checks an
answer must pass before it becomes a proposal (docs/CALIBRATION.md "New match").

Pure (no Claude call, no image I/O): tests/pipeline/test_calib_ai.py runs it on stub answers.
Landmark names and court positions: calib_setup.LANDMARKS. The two NEAR corners are never asked
for: the camera hangs at the near back glass, so they are below / beside the frame
(calibration.json ext.not_visible).
"""
from __future__ import annotations

import math

import cv2
import numpy as np

import calib_setup as CS

OUT_OF_FRAME = ("near_left_corner", "near_right_corner")
AI_LANDMARKS = [k for k in CS.LANDMARKS if k not in OUT_OF_FRAME]
CONFIDENCE = ("high", "medium", "low")
OUTLIER_PX = 20.0       # a point this far from the homography of the consistent others is dropped ...
MIN_FOR_OUTLIERS = 6    # ... when there are at least this many points to check

# What each landmark looks like, for the prompt. "Wall edge" = where the floor meets a wall (the
# floor / wall boundary calibrate.py refines as an `edge` line), not a painted line.
LOOKS = {
    "far_left_corner": "far end, left: where the far back wall meets the left side wall, at floor level",
    "far_right_corner": "far end, right: where the far back wall meets the right side wall, at floor level",
    "far_service_left": "far service line (the white line across the far half, parallel to the back wall) where it "
                        "meets the left side wall's floor edge",
    "far_T": "far T: where the white centre line meets the far service line (centre of both lines)",
    "far_service_right": "far service line where it meets the right side wall's floor edge",
    "net_post_left_base": "left end of the net at floor level: where the line under the net (its dark bottom "
                          "cable on the floor) meets the left side wall's floor edge",
    "net_post_right_base": "right end of the net at floor level, as for the left",
    "near_service_left": "near service line (the white line across the near half, big in the image) where it "
                         "meets the left side wall's floor edge",
    "near_T": "near T: where the white centre line meets the near service line",
    "near_service_right": "near service line where it meets the right side wall's floor edge",
}

PROMPT = """You are calibrating a fixed camera that films a padel court (10 m wide, 20 m long, walls all round).
The camera hangs high at the middle of the NEAR back wall and looks down the court, so the near half is
large at the bottom of the frame and the far back wall is small near the top. The image has no players
(a per-pixel median of many frames). Floor: one colour, with white painted service lines and a centre
line. The court has NO painted side lines: its sides are the bottom edges of the side walls (glass and
mesh, usually on a dark base strip), i.e. where the floor ends.

Find these landmarks and report their positions in SOURCE pixels of the {w}x{h} frame:
{looks}

Rules
- The two NEAR corners (near back wall meets a side wall) are outside the frame for this camera: they
  are not in the list, never report them.
- Report only what you can see. If a landmark is hidden or outside the frame, set visible=false
  (u and v are then ignored).
- Painted lines: use the middle of the line's width. Wall edges: the line where the floor ends at the
  wall base, not a reflection in the glass and not the top of the base strip.
- Read coordinates off the rulers: every number on a ruler is a SOURCE pixel coordinate (the overview is
  scaled down and the crops are zoomed in, but the ruler numbers are always source pixels). Report
  decimals if you can (u = x from the left, v = y from the top).
- Image 1 is the whole frame. The other images are zoomed crops; the text before each says its source
  box. Crops were placed where the landmarks were on ANOTHER court, so a landmark may sit off-centre, in
  a different crop, or outside every crop (then use the overview and say confidence "low").
- confidence: "high" = pinpointed within ~2 source px, "medium" = within ~6 px, "low" = rough.
- In `notes`, say briefly anything unusual (occlusion, a line hard to see, a different court layout).
"""


def prompt_text(w: int, h: int) -> str:
    return PROMPT.format(w=w, h=h, looks="\n".join(f"- {k}: {LOOKS[k]}" for k in AI_LANDMARKS))


ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "landmarks": {"type": "array", "items": {
            "type": "object",
            "properties": {"name": {"type": "string", "enum": AI_LANDMARKS}, "visible": {"type": "boolean"},
                           "u": {"type": "number"}, "v": {"type": "number"},
                           "confidence": {"type": "string", "enum": list(CONFIDENCE)}},
            "required": ["name", "visible", "u", "v", "confidence"]}},
        "notes": {"type": "string"},
    },
    "required": ["landmarks", "notes"],
}


class AnswerError(ValueError):
    """The answer cannot become a proposal (too few usable landmarks, no homography)."""


def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def parse_answer(ans: dict, size) -> tuple[dict, dict, dict]:
    """Model answer -> (points {name: [u, v]}, confidence {name: str}, dropped {name: why}).
    Keeps visible landmarks of AI_LANDMARKS inside the frame; a name given twice keeps the more
    confident one. Raises AnswerError when the answer is not the schema's shape."""
    if not isinstance(ans, dict) or not isinstance(ans.get("landmarks"), list):
        raise AnswerError("answer has no `landmarks` list")
    w, h = size
    rank = {c: i for i, c in enumerate(CONFIDENCE)}
    points, conf, dropped = {}, {}, {}
    for item in ans["landmarks"]:
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str):
            continue
        if name in OUT_OF_FRAME:
            dropped[name] = "near corner: outside the frame for this camera, never a landmark"
            continue
        if name not in AI_LANDMARKS:
            dropped[name] = "unknown landmark name"
            continue
        if item.get("visible") is not True:
            if name not in points:
                dropped.setdefault(name, "not visible")
            continue
        u, v = _num(item.get("u")), _num(item.get("v"))
        if u is None or v is None:
            dropped[name] = "u / v not finite numbers"
            continue
        if not (0 <= u <= w and 0 <= v <= h):
            dropped[name] = f"({u:.0f}, {v:.0f}) is outside the {w}x{h} frame"
            continue
        c = item.get("confidence") if item.get("confidence") in rank else "low"
        if name in points and rank[c] >= rank[conf[name]]:
            continue
        points[name], conf[name] = [round(u, 1), round(v, 1)], c
        dropped.pop(name, None)
    return points, conf, dropped


def drop_outliers(points: dict) -> tuple[dict, dict, dict]:
    """Robust check of the points against each other: a RANSAC homography (threshold OUTLIER_PX)
    finds the consistent set, a least-squares refit on it measures every point, and points more than
    OUTLIER_PX from it are dropped. Only with >= MIN_FOR_OUTLIERS points and >= MIN_FOR_OUTLIERS - 1
    consistent ones (fewer cannot outvote a bad one). Returns (points kept, dropped {name: why},
    residual_px {name: px}). AnswerError when the points give no homography at all."""
    try:
        CS.point_homography(points)
    except SystemExit as e:
        raise AnswerError(str(e)) from None
    if len(points) < MIN_FOR_OUTLIERS:
        return dict(points), {}, {}
    names = list(points)
    court = np.array([CS.LANDMARKS[k][0] for k in names], float)
    px = np.array([points[k] for k in names], float)
    cv2.setRNGSeed(0)
    H, mask = cv2.findHomography(court, px, cv2.RANSAC, OUTLIER_PX)
    inliers = {k: points[k] for k, m in zip(names, (mask.ravel() if mask is not None else [])) if m}
    if H is None or len(inliers) < MIN_FOR_OUTLIERS - 1:
        return dict(points), {}, {}
    try:
        H, _ = CS.point_homography(inliers)
    except SystemExit:
        return dict(points), {}, {}
    res = np.linalg.norm(cv2.perspectiveTransform(court[None], H)[0] - px, axis=1)
    resid = {k: round(float(e), 1) for k, e in zip(names, res)}
    dropped = {k: f"{e:.0f} px from the homography of the other points (outlier)" for k, e in resid.items()
               if e > OUTLIER_PX}
    return {k: p for k, p in points.items() if k not in dropped}, dropped, resid


def proposal_doc(size, points: dict, ai: dict) -> dict:
    """calibration_points.json for an AI proposal: the usual {image_size, points} (what
    calib_setup.py reads) plus status "proposed", source and the AI's record (additive)."""
    return {"image_size": [int(size[0]), int(size[1])], "points": points, "status": CS.PROPOSED,
            "source": "pipeline/calib_ai.py", "ai": ai}
