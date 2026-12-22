#!/usr/bin/env python3
"""AI first pass of the court calibration for a new camera position (docs/CALIBRATION.md "New
match"): when `calib_setup.py reuse` finds no earlier match with the same view, Claude places the
landmarks on the background still, the line refinement of calibrate.py checks and snaps them, and
the result is saved as a PROPOSAL that a person confirms or refines in web/calibrate.html.

  propose  work/<m>/calib/background.jpg -> an overview with pixel rulers + zoomed crops around
           where the landmarks were on the newest earlier calibration (`--prior`) -> one `claude -p`
           call (pipeline/claude_cli.py, JSON-schema answer; vocabulary and checks in
           calib_ai_answer.py; never the two near corners) -> guide lines through the points ->
           calibrate.fit_camera on the background (line refinement, lens, camera) -> score (fit RMS,
           how far each point moved when snapped to the refined lines, line inliers, drift on single
           frames) -> data/<m>/calibration_points.json with "status": "proposed" and an "ai" record.
           The answer is cached in work/<m>/calib/ai/answer_<key>.json next to the images and prompt
           sent (--fresh asks again). A file a person clicked or confirmed is never replaced (--force).

Exit codes: 0 a proposal was written (good score or not: the "ai.score" says, and a person
confirms it either way); 2 nothing written. Runtime: ~1 min (the Claude call ~20-30 s, then the
fit and the drift frames). Cost: one subscription Claude call per new camera position (~10
images, ~11k input tokens).

Python (the worker): propose(match, ...) -> the calibration_points.json dict; SystemExit(str) when
nothing could be proposed.

Usage:
  .venv/bin/python pipeline/calib_ai.py propose --match M [--model opus] [--prior MATCH|none]
                                                 [--no-drift] [--fresh] [--force] [--dry-run]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artefacts  # noqa: E402
import calib_ai_answer as A  # noqa: E402
import calib_setup as CS  # noqa: E402
import calib_status  # noqa: E402
import calibrate as CAL  # noqa: E402
import claude_cli  # noqa: E402
import config as C  # noqa: E402
import jsonio  # noqa: E402
import match_cli  # noqa: E402

OVERVIEW_W = 1280           # the whole frame, scaled to this width
CROP_PX = 280               # source px of a zoomed crop around a landmark's prior position
ZOOM = 2.5                  # crop magnification
TILES = (4, 2)              # no prior: the frame in this many crops (columns, rows), at TILE_ZOOM
TILE_ZOOM = 1.5
MARGIN = 44                 # ruler margin around every image (px)
SNAP_MAX_PX = 12.0          # a point snaps to the refined line crossing when this close (always, when the fit is ok)
# score ok: refined-landmark homography RMS <= OK_RMS_PX, every guide line's inlier fraction >= OK_MIN_INLIER,
# drift median <= OK_DRIFT_PX at every check time (calib_status: the same limits gate unattended runs) ...
from calib_status import OK_DRIFT_PX, OK_MIN_INLIER, OK_RMS_PX  # noqa: E402
OK_MIN_POINTS = 6           # ... and at least this many points


def ai_dir(match: str) -> Path:
    return CS.calib_dir(match) / "ai"


# ------------------------------------------------------------------------------ images
def ruler_image(bg: np.ndarray, box, zoom: float, minor: int, major: int) -> np.ndarray:
    """bg[box] scaled by zoom, in a dark margin with ticks every `minor` and labels every `major`
    SOURCE px on all four sides, plus faint grid lines at the labelled positions."""
    x0, y0, x1, y1 = box
    img = cv2.resize(bg[y0:y1, x0:x1], None, fx=zoom, fy=zoom,
                     interpolation=cv2.INTER_CUBIC if zoom > 1 else cv2.INTER_AREA)
    h, w = img.shape[:2]
    canvas = np.full((h + 2 * MARGIN, w + 2 * MARGIN, 3), 24, np.uint8)
    grid = img.copy()
    to_px = lambda s, s0: MARGIN + (s - s0 + 0.5) * zoom - 0.5   # source px centre -> canvas px  # noqa: E731
    for axis, (s0, s1) in enumerate(((x0, x1), (y0, y1))):
        for s in range(-(-s0 // minor) * minor, s1, minor):
            c = int(round(to_px(s, s0)))
            big = s % major == 0
            tl = 12 if big else 6
            if axis == 0:
                cv2.line(canvas, (c, MARGIN - tl), (c, MARGIN - 1), (255, 255, 255), 1)
                cv2.line(canvas, (c, MARGIN + h), (c, MARGIN + h + tl - 1), (255, 255, 255), 1)
                if big:
                    cv2.line(grid, (c - MARGIN, 0), (c - MARGIN, h - 1), (0, 255, 255), 1)
                    for yy in (MARGIN - 16, MARGIN + h + 28):
                        cv2.putText(canvas, str(s), (c - 14, yy), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1)
            else:
                cv2.line(canvas, (MARGIN - tl, c), (MARGIN - 1, c), (255, 255, 255), 1)
                cv2.line(canvas, (MARGIN + w, c), (MARGIN + w + tl - 1, c), (255, 255, 255), 1)
                if big:
                    cv2.line(grid, (0, c - MARGIN), (w - 1, c - MARGIN), (0, 255, 255), 1)
                    cv2.putText(canvas, str(s), (2, c - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (255, 255, 255), 1)
                    cv2.putText(canvas, str(s), (MARGIN + w + 2, c - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.38,
                                (255, 255, 255), 1)
    canvas[MARGIN:MARGIN + h, MARGIN:MARGIN + w] = cv2.addWeighted(grid, 0.3, img, 0.7, 0)
    return canvas


def prior_homography(match: str, size, prior: str | None) -> tuple[str | None, np.ndarray | None]:
    """(match, court->px H) of the calibration whose landmark positions place the crops: `prior`,
    or 'none', or else the newest earlier calibration of the same image size."""
    if prior == "none":
        return None, None
    for other in ([prior] if prior else CS.candidates(match)):
        cal = json.loads(artefacts.artefact(other, "calibration").read_text())
        g = json.loads(artefacts.artefact(other, "calibration_guides").read_text())
        if list(g["image_size"]) == list(size):
            return other, np.array(cal["H_court_to_px"], float)
    return None, None


def crop_boxes(H: np.ndarray | None, size) -> list[dict]:
    """Crops {box, zoom, near: [landmarks]}: one CROP_PX square per landmark at its prior position
    (a landmark inside the middle of an earlier crop shares it), or the TILES grid without a prior."""
    w, h = size
    if H is None:
        cw, ch = w // TILES[0], h // TILES[1]
        return [{"box": [i * cw, j * ch, min(w, (i + 1) * cw), min(h, (j + 1) * ch)], "zoom": TILE_ZOOM, "near": []}
                for j in range(TILES[1]) for i in range(TILES[0])]
    crops = []
    for name in A.AI_LANDMARKS:
        q = H @ np.array(CS.LANDMARKS[name][0] + [1.0])
        u, v = q[:2] / q[2]
        if not (0 <= u < w and 0 <= v < h):
            continue
        hit = next((c for c in crops if abs(c["c"][0] - u) < CROP_PX * 0.3 and abs(c["c"][1] - v) < CROP_PX * 0.3), None)
        if hit:
            hit["near"].append(name)
            continue
        x0 = int(np.clip(round(u - CROP_PX / 2), 0, w - CROP_PX))
        y0 = int(np.clip(round(v - CROP_PX / 2), 0, h - CROP_PX))
        crops.append({"box": [x0, y0, x0 + CROP_PX, y0 + CROP_PX], "zoom": ZOOM, "near": [name], "c": (u, v)})
    for c in crops:
        c.pop("c")
    return crops


def prompt_blocks(bg: np.ndarray, crops: list[dict], prior: str | None) -> tuple[list[dict], list[bytes]]:
    """The user message: the prompt, the overview, then each crop with its caption."""
    h, w = bg.shape[:2]
    enc = lambda im: cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()  # noqa: E731
    images = [enc(ruler_image(bg, (0, 0, w, h), OVERVIEW_W / w, 50, 100))]
    blocks = [{"text": A.prompt_text(w, h)}, {"text": f"Image 1: the whole {w}x{h} frame, scaled to {OVERVIEW_W} px wide."},
              {"jpeg": images[0]}]
    for i, c in enumerate(crops, start=2):
        x0, y0, x1, y1 = c["box"]
        where = (f"; on {prior} it held: {', '.join(c['near'])}" if c["near"] else "")
        images.append(enc(ruler_image(bg, c["box"], c["zoom"], 10, 20 if c["zoom"] >= 2 else 50)))
        blocks += [{"text": f"Image {i}: zoomed crop, source box x {x0}-{x1}, y {y0}-{y1}, zoom {c['zoom']}x{where}."},
                   {"jpeg": images[-1]}]
    return blocks, images


# ------------------------------------------------------------------------------ score
def score(match: str, bg: np.ndarray, points: dict, drift: bool) -> tuple[dict, dict]:
    """Guide lines through the points -> calibrate.fit_camera on the background -> (points snapped
    to the refined line crossings when within SNAP_MAX_PX, score dict). Overlays and masks of the
    proposal go to work/<m>/calib/ai/check/."""
    h, w = bg.shape[:2]
    H, err = CS.point_homography(points)
    sc = {"points": len(points), "click_rms_px": round(float(np.sqrt(np.mean(err ** 2))), 2)}
    lines, landmarks = CS.guide_geometry(H, w, h)
    cfg = C.load(match)
    guides = {"image_size": [w, h], "lines": lines, "landmarks": landmarks,
              "check_times": CS.check_times(float(cfg["video"]["source"]["duration"])) if drift else []}
    try:
        fit = CAL.fit_camera(bg, guides, (w, h))
    except Exception as e:  # noqa: BLE001  (any failure of the line fits: a bad proposal, still saved)
        sc.update(ok=False, why=f"line refinement failed: {type(e).__name__}: {e}")
        return points, sc
    shift = {k: round(float(np.linalg.norm(fit.lm[k] - np.array(p))), 2) for k, p in points.items() if k in fit.lm}
    good = fit.rms <= OK_RMS_PX
    snapped = {k: ([round(float(c), 1) for c in fit.lm[k]] if k in fit.lm and (good or shift[k] <= SNAP_MAX_PX) else p)
               for k, p in points.items()}
    if good:            # landmarks the refined lines found that the answer lacked (hidden, dropped as outliers)
        snapped.update({k: [round(float(c), 1) for c in fit.lm[k]] for k in A.AI_LANDMARKS
                        if k in fit.lm and k not in points})
    sc["added"] = sorted(set(snapped) - set(points))
    pose = fit.pose
    sc.update(rms_px=round(fit.rms, 2), max_px=round(float(fit.err.max()), 2), shift_px=shift,
              inlier_frac={k: round(v["inliers"] / max(1, v["samples"]), 2) for k, v in fit.line_info.items()},
              camera={"position_m": [round(float(x), 2) for x in pose["C"]],
                      "tilt_deg": round(float(pose["tilt_deg"]), 1)})
    check = ai_dir(match) / "check"
    check.mkdir(parents=True, exist_ok=True)
    lm_court = {k: v["court"] for k, v in landmarks.items()}
    _, masks = CAL.make_masks(fit.cam, (w, h), bg, str(check))
    cv2.imwrite(str(check / "overlay_background.jpg"),
                CAL.draw_overlay(bg, fit.H_c2p, fit.cam, fit.lm, lm_court, masks, "AI proposal, background"))
    if drift:
        video = str(CS.video_of(match))
        d = CAL.measure_drift(video, guides, CAL.video_duration(video), fit, lm_court, masks, str(check))
        sc["drift_median_px"] = max((x["median_px"] for x in d if "median_px" in x), default=None)
        sc["drift_errors"] = [f"t={x['t']}: {x['error']}" for x in d if "error" in x]
    why = []
    if fit.rms > OK_RMS_PX:
        why.append(f"refined landmarks fit {fit.rms:.1f} px RMS (> {OK_RMS_PX})")
    if not good and (far := [k for k in points if shift.get(k, 1e9) > SNAP_MAX_PX]):
        why.append(f"{', '.join(far)} more than {SNAP_MAX_PX:g} px from the refined lines")
    if weak := [k for k, f in sc["inlier_frac"].items() if f < OK_MIN_INLIER]:
        why.append(f"line(s) {', '.join(weak)} not found cleanly (inlier fraction < {OK_MIN_INLIER})")
    if (sc.get("drift_median_px") or 0) > OK_DRIFT_PX:
        why.append(f"drift up to {sc['drift_median_px']} px median on single frames")
    if len(snapped) < OK_MIN_POINTS:
        why.append(f"only {len(snapped)} points")
    sc.update(ok=not why, why="; ".join(why) or "all checks passed")
    return snapped, sc


# ------------------------------------------------------------------------------ propose
def existing_status(match: str) -> str | None:
    """The status of data/<m>/calibration_points.json: None when absent, 'confirmed' for a file
    without status (clicked by a person before statuses existed). calib_status.points_status."""
    return calib_status.points_status(match)


def refuse_human_points(match: str, force: bool) -> None:
    """SystemExit when data/<m>/calibration_points.json holds a person's points (never replaced without
    --force). Checked before the Claude call and again just before the write; the answer stays cached."""
    st = existing_status(match)
    if st not in (None, CS.PROPOSED) and not force:
        raise SystemExit(f"calib_ai: {artefacts.artefact_rel(match, 'calibration_points')} holds points a person "
                         f"clicked or confirmed (status {st}); not replacing them (--force to)")


def answer_path(match: str, key: str) -> Path:
    """The cached answer for these inputs (prompt, images, model, schema): one file per key."""
    return ai_dir(match) / f"answer_{key}.json"


def propose(match: str, model: str = claude_cli.DEFAULT_MODEL, prior: str | None = None, drift: bool = True,
            fresh: bool = False, force: bool = False, dry_run: bool = False, ask=claude_cli.ask) -> dict | None:
    """The whole first pass; returns the calibration_points.json written (None on --dry-run).
    `ask` is claude_cli.ask (tests pass a stub). SystemExit when nothing can be proposed."""
    refuse_human_points(match, force)
    bg = CS.background(match)
    size = (bg.shape[1], bg.shape[0])
    prior_m, H0 = prior_homography(match, size, prior)
    crops = crop_boxes(H0, size)
    blocks, images = prompt_blocks(bg, crops, prior_m)
    key = hashlib.sha256(json.dumps([model, A.ANSWER_SCHEMA, [b.get("text") for b in blocks]]).encode()
                         + b"".join(images)).hexdigest()[:16]
    out = ai_dir(match)
    out.mkdir(parents=True, exist_ok=True)
    for i, im in enumerate(images):
        (out / f"image_{i + 1:02d}.jpg").write_bytes(im)
    (out / "prompt.txt").write_text("\n\n".join(b.get("text", f"[image {i}]") for i, b in enumerate(blocks)))
    print(f"calib_ai: {len(images)} images ({sum(map(len, images)) // 1024} KB), crops placed from "
          f"{prior_m or 'a grid (no prior)'}; prompt and images in {CS.rel(out)}/")
    if dry_run:
        return None
    ap = answer_path(match, key)
    rec = json.loads(ap.read_text()) if ap.exists() and not fresh else None
    if rec:
        print(f"calib_ai: cached answer {CS.rel(ap)} (--fresh asks again)")
    else:
        try:
            answer, meta = ask(blocks, A.ANSWER_SCHEMA, model=model)
        except claude_cli.ClaudeError as e:
            raise SystemExit(f"calib_ai: {e}") from None
        rec = {"key": key, "made": dt.datetime.now().isoformat(timespec="seconds"), "meta": meta, "answer": answer}
        jsonio.write_json(ap, rec, indent=1, newline=True)
        print(f"calib_ai: {meta.get('model')} answered in {meta.get('duration_s')} s "
              f"({meta.get('input_tokens')} input tokens)")
    raw, conf, dropped = A.parse_answer(rec["answer"], size)
    try:
        kept, outliers, resid = A.drop_outliers(raw)
        snapped, sc = score(match, bg, kept, drift)
    except A.AnswerError as e:
        kept, outliers, resid, snapped = raw, {}, {}, raw
        sc = {"ok": False, "points": len(raw), "why": f"no usable homography: {e}"}
    ai = {"made": rec["made"], "model": rec["meta"].get("model"), "prior": prior_m, "answer": CS.rel(ap),
          "raw_points": raw, "confidence": conf, "dropped": {**dropped, **outliers}, "residual_px": resid,
          "notes": rec["answer"].get("notes", ""), "score": sc}
    doc = A.proposal_doc(size, snapped, ai)
    p = artefacts.artefact(match, "calibration_points")
    refuse_human_points(match, force)       # again: a person may have confirmed points during the call (~1 min)
    jsonio.write_json(p, doc, indent=1, newline=True)
    print(f"calib_ai: wrote {CS.rel(p)}: {len(snapped)} points, proposed (needs a person's confirmation); "
          f"score {'OK' if sc['ok'] else 'NOT OK'}: {sc['why']}")
    if sc.get("rms_px") is not None:
        print(f"  fit {sc['rms_px']} px RMS (max {sc['max_px']}), clicks {sc['click_rms_px']} px RMS, "
              f"snap shifts {sc['shift_px']}, drift {sc.get('drift_median_px')}")
    for k, why in ai["dropped"].items():
        print(f"  dropped {k}: {why}")
    print(f"  confirm or refine: http://localhost:3000/calibrate.html?match={match}")
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["propose"])
    match_cli.add_match_arg(ap)
    ap.add_argument("--model", default=claude_cli.DEFAULT_MODEL)
    ap.add_argument("--prior", help="match whose calibration places the crops, or 'none' (a grid); "
                                    "default: the newest calibration of the same image size")
    ap.add_argument("--no-drift", action="store_true", help="skip the drift check on single frames (no video needed)")
    ap.add_argument("--fresh", action="store_true", help="ask Claude again even if an answer for these inputs is cached")
    ap.add_argument("--force", action="store_true", help="replace points a person clicked or confirmed")
    ap.add_argument("--dry-run", action="store_true", help="write the prompt and images only, no Claude call")
    a = ap.parse_args(argv)
    try:
        propose(match_cli.match_arg(a), a.model, a.prior, not a.no_drift, a.fresh, a.force, a.dry_run)
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            return 2
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
