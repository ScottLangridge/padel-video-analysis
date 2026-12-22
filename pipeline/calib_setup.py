#!/usr/bin/env python3
"""Calibration set-up for a new match: makes data/<m>/calibration_guides.json, the input of
pipeline/calibrate.py (docs/CALIBRATION.md), without placing guide lines by hand.

  stills  work/<m>/calib/background.jpg (per-pixel median of BG_FRAMES frames: no players) and a
          few raw stills, at source resolution. The calibration page shows the background.
  reuse   same camera as an earlier match? For each match with guides + calibration and the same
          image size (newest first): refine its guide lines on this match's background
          (calibrate.detect_landmarks) and compare the landmarks with where the OLD homography puts
          them. Accepted when every line is found (inliers >= MIN_INLIER_FRAC, side walls
          MIN_INLIER_FRAC_SIDE) and the RMS
          distance is <= REUSE_RMS_PX (max <= REUSE_MAX_PX; <= SAME_RMS_PX: same position, else
          nudged): the old guides are copied (video and check times updated) and calibrate.py
          refits everything on this match. Report: work/<m>/calib/reuse.json.
  guides  from clicked landmarks (data/<m>/calibration_points.json, written by web/calibrate.html
          or by hand / by an agent looking at the background): a homography from the points
          (>= 4, not collinear), then every court line projected through it and clipped to the
          frame becomes a guide segment; landmarks = intersections of the lines that are visible.

calibration_points.json: {"image_size": [w, h], "points": {"far_left_corner": [u, v], ...}}
in raw source pixels; names in LANDMARKS. Optional "status": "proposed" (written by the AI first
pass, pipeline/calib_ai.py) or "confirmed" (a person confirmed them in web/calibrate.html); a file
without it was clicked by a person. `guides` refuses a proposal until it is confirmed. Then run
pipeline/calibrate.py (run.py calibrate does all of this in order).

Usage:
  .venv/bin/python pipeline/calib_setup.py stills|reuse|guides --match M [--from OTHER]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artefacts import ROOT  # noqa: E402  (the repo root, one definition)
import calibrate as CAL  # noqa: E402
import config as C  # noqa: E402
import artefacts  # noqa: E402
import match_cli  # noqa: E402
import jsonio  # noqa: E402

BG_FRAMES = 15
N_STILLS = 4
MIN_INLIER_FRAC = 0.5
# the side-wall floor edges (wide band, glass reflections, players' shadows) are found on fewer samples even on
# the same camera: court3's own 3-min excerpt (2026-12-22) gave left_side 0.44 at 1.36 px RMS; calib_ai.py
# OK_MIN_INLIER notes ~0.45-0.6 on good fits. The RMS limits below still refuse a moved camera.
MIN_INLIER_FRAC_SIDE = 0.35
SIDE_LINES = ("left_side", "right_side")
SAME_RMS_PX = 3.0           # landmarks this close to the old homography: same camera position
REUSE_RMS_PX = 6.0          # up to here (lines found within their bands): camera nudged, guides still fit
REUSE_MAX_PX = 12.0
MIN_LINE_PX = 60.0          # a projected line shorter than this inside the frame is not a guide
EDGE_MARGIN_PX = 4.0
from calib_status import CONFIRMED, PROPOSED  # noqa: E402,F401  (calibration_points.json "status"; re-exported)

# court lines: name -> (kind, axis, value, (lo, hi) along the other axis, band px). Kinds as in
# calibrate.refine_line: white paint, dark net cable, edge = floor / wall boundary.
LINES = {
    "far_back": ("edge", "y", 10.0, (-5.0, 5.0), 10),
    "far_service": ("white", "y", 6.95, (-5.0, 5.0), 8),
    "near_service": ("white", "y", -6.95, (-5.0, 5.0), 10),
    "near_back": ("edge", "y", -10.0, (-5.0, 5.0), 10),
    "centre": ("white", "x", 0.0, (-6.95, 6.95), 10),
    "left_side": ("edge", "x", -5.0, (-10.0, 10.0), 25),
    "right_side": ("edge", "x", 5.0, (-10.0, 10.0), 25),
    "net_base_left": ("dark", "y", 0.0, (-5.0, -3.9), 8),
    "net_base_right": ("dark", "y", 0.0, (3.9, 5.0), 8),
}
LANDMARKS = {
    "far_left_corner": ([-5, 10], ["far_back", "left_side"]),
    "far_right_corner": ([5, 10], ["far_back", "right_side"]),
    "far_service_left": ([-5, 6.95], ["far_service", "left_side"]),
    "far_service_right": ([5, 6.95], ["far_service", "right_side"]),
    "far_T": ([0, 6.95], ["far_service", "centre"]),
    "net_post_left_base": ([-5, 0], ["net_base_left", "left_side"]),
    "net_post_right_base": ([5, 0], ["net_base_right", "right_side"]),
    "near_service_left": ([-5, -6.95], ["near_service", "left_side"]),
    "near_service_right": ([5, -6.95], ["near_service", "right_side"]),
    "near_T": ([0, -6.95], ["near_service", "centre"]),
    "near_left_corner": ([-5, -10], ["near_back", "left_side"]),
    "near_right_corner": ([5, -10], ["near_back", "right_side"]),
}


def calib_dir(match: str) -> Path:
    return artefacts.work_dir(match) / "calib"


def rel(p: Path | str) -> str:
    p = Path(p).resolve()
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return str(p)


def video_of(match: str) -> Path:
    v = C.video(match)
    if v is None or not v.exists():
        raise SystemExit(f"{match}: source video not found ({v}); check match_config video.source.path")
    return v


def check_times(duration: float, n: int = 7) -> list[int]:
    return sorted({int(round(t)) for t in np.linspace(0, max(0.0, duration - 1), n)})


# ------------------------------------------------------------------------------ stills
def make_stills(match: str) -> dict:
    video = str(video_of(match))
    dur = CAL.video_duration(video)
    out = calib_dir(match)
    out.mkdir(parents=True, exist_ok=True)
    pad = min(60.0, dur * 0.1)
    times = np.linspace(pad, dur - pad, BG_FRAMES)
    frames = [CAL.grab_frame(video, t) for t in times]
    bg = np.median(np.stack(frames), axis=0).astype(np.uint8)
    cv2.imwrite(str(out / "background.jpg"), bg, [cv2.IMWRITE_JPEG_QUALITY, 92])
    stills = []
    for i in np.linspace(0, len(frames) - 1, N_STILLS).round().astype(int):
        p = out / f"still_{int(times[i]):05d}.jpg"
        cv2.imwrite(str(p), frames[i], [cv2.IMWRITE_JPEG_QUALITY, 90])
        stills.append({"t": round(float(times[i]), 2), "path": rel(p)})
    doc = {"image_size": [int(bg.shape[1]), int(bg.shape[0])], "background": rel(out / "background.jpg"),
           "background_frames": len(frames), "stills": stills, "video": rel(video),
           "made": dt.datetime.now().isoformat(timespec="seconds")}
    jsonio.write_json(out / "stills.json", doc, newline=True)
    print(f"stills: {doc['background']} + {len(stills)} stills ({doc['image_size'][0]}x{doc['image_size'][1]})")
    return doc


def background(match: str) -> np.ndarray:
    p = calib_dir(match) / "background.jpg"
    if not p.exists():
        make_stills(match)
    return cv2.imread(str(p))


# ------------------------------------------------------------------------------ reuse
def candidates(match: str) -> list[str]:
    out = []
    for d in (ROOT / "data").iterdir():
        if d.name != match and artefacts.artefact(d.name, "calibration_guides").exists() and artefacts.artefact(d.name, "calibration").exists():
            out.append((artefacts.artefact(d.name, "calibration").stat().st_mtime, d.name))
    return [m for _, m in sorted(out, reverse=True)]


def try_reuse(match: str, other: str, bg: np.ndarray) -> dict:
    guides = json.loads(artefacts.artefact(other, "calibration_guides").read_text())
    cal = json.loads(artefacts.artefact(other, "calibration").read_text())
    res = {"from": other, "ok": False}
    if list(guides["image_size"]) != [bg.shape[1], bg.shape[0]]:
        res["why"] = f"image size {guides['image_size']} != {[bg.shape[1], bg.shape[0]]}"
        return res
    try:
        lm, _, info, _ = CAL.detect_landmarks(bg, guides)
    except Exception as e:  # noqa: BLE001  (any failure means: not this camera; try the next match)
        res["why"] = f"court lines not found where {other}'s are: {type(e).__name__}: {e}"
        return res
    if not lm:
        res["why"] = "no landmark found"
        return res
    frac = {k: round(v["inliers"] / max(1, v["samples"]), 2) for k, v in info.items()}
    H = np.array(cal["H_court_to_px"], float)
    errs = {}
    for name, xy in lm.items():
        court = np.array([[guides["landmarks"][name]["court"]]], float)
        errs[name] = round(float(np.linalg.norm(cv2.perspectiveTransform(court, H)[0, 0] - xy)), 2)
    rms = float(np.sqrt(np.mean(np.square(list(errs.values())))))
    res.update(rms_px=round(rms, 2), max_px=max(errs.values()), errors_px=errs, inlier_frac=frac,
               old_rms_px=cal.get("reprojection_error_px"))
    limit = max(REUSE_RMS_PX, 2 * float(cal.get("reprojection_error_px") or 0))
    same = rms <= max(SAME_RMS_PX, 2 * float(cal.get("reprojection_error_px") or 0))
    weak = {k: f for k, f in frac.items() if f < (MIN_INLIER_FRAC_SIDE if k in SIDE_LINES else MIN_INLIER_FRAC)}
    if weak:
        res["why"] = (f"weak line fits ({', '.join(f'{k} {f}' for k, f in weak.items())}; need >= {MIN_INLIER_FRAC}, "
                      f"side walls >= {MIN_INLIER_FRAC_SIDE})")
    elif rms > limit or max(errs.values()) > REUSE_MAX_PX:
        res["why"] = f"landmarks {rms:.1f} px RMS (max {max(errs.values()):.1f}) from {other}'s homography: camera moved"
    else:
        res["ok"] = True
        res["why"] = (f"{'same camera position' if same else 'same court, camera nudged'}: landmarks "
                      f"{rms:.2f} px RMS (max {max(errs.values()):.2f}) from {other}'s homography")
    return res


def reuse(match: str, only: str | None = None) -> dict:
    bg = background(match)
    tried = []
    for other in ([only] if only else candidates(match)):
        r = try_reuse(match, other, bg)
        tried.append(r)
        print(f"reuse {other}: {'OK' if r['ok'] else 'no'} ({r['why']})")
        if r["ok"]:
            g = json.loads(artefacts.artefact(other, "calibration_guides").read_text())
            g["video"] = rel(video_of(match))
            g["check_times"] = check_times(float(C.load(match)["video"]["source"]["duration"]))
            g["_doc"] = (f"Guides reused from {other} by pipeline/calib_setup.py reuse "
                         f"({dt.date.today().isoformat()}): {r['why']}. " + g.get("_doc", ""))
            g["_reused_from"] = {k: r[k] for k in ("from", "rms_px", "max_px", "inlier_frac")}
            write_guides(match, g)
            break
    report = {"match": match, "ok": any(r["ok"] for r in tried), "tried": tried,
              "made": dt.datetime.now().isoformat(timespec="seconds")}
    calib_dir(match).mkdir(parents=True, exist_ok=True)
    jsonio.write_json(calib_dir(match) / "reuse.json", report, newline=True)
    if not tried:
        print("reuse: no earlier match with a calibration")
    return report


def write_guides(match: str, g: dict) -> Path:
    p = artefacts.artefact(match, "calibration_guides")
    p.parent.mkdir(parents=True, exist_ok=True)
    jsonio.write_json(p, g, indent=2, newline=True)
    print(f"wrote {rel(p)} ({len(g['lines'])} lines, {len(g['landmarks'])} landmarks)")
    return p


# ------------------------------------------------------------------------------ guides from points
def general_position(court: np.ndarray) -> bool:
    """True when some 4 of the points have no 3 on one line (a homography needs that)."""
    from itertools import combinations
    col = lambda a, b, c: abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) < 1e-6  # noqa: E731
    return any(not any(col(*t) for t in combinations(q, 3)) for q in combinations(court.tolist(), 4))


def point_homography(pts: dict) -> tuple[np.ndarray, np.ndarray]:
    """Court -> px homography of landmark points {name: [u, v]} (names in LANDMARKS, >= 4, some 4 in
    general position) and each point's distance from it (px). SystemExit when no usable one."""
    if len(pts) < 4:
        raise SystemExit(f"guides: {len(pts)} landmarks clicked; at least 4 needed (not all on one line)")
    court = np.array([LANDMARKS[k][0] for k in pts], float)
    px = np.array(list(pts.values()), float)
    if not general_position(court):
        raise SystemExit("guides: no 4 of the clicked landmarks are free of 3 on one court line; "
                         "add landmarks off the lines you clicked")
    H, _ = cv2.findHomography(court, px, 0)
    if H is None or not np.isfinite(H).all() or np.linalg.cond(H) > 1e12:
        raise SystemExit("guides: the clicked points give no usable homography; check them")
    return H, np.linalg.norm(cv2.perspectiveTransform(court[None], H)[0] - px, axis=1)


def guide_geometry(H: np.ndarray, w: int, h: int) -> tuple[dict, dict]:
    """Every court line projected through H and clipped to the w x h frame (lines shorter than
    MIN_LINE_PX dropped) as guide segments, and the landmarks where two visible lines cross inside
    the frame: (lines, landmarks) in the calibration_guides.json format."""
    lines = {}
    for name, (kind, axis, val, (lo, hi), band) in LINES.items():
        s = np.linspace(lo, hi, 200)
        xy = np.c_[np.full_like(s, val), s] if axis == "x" else np.c_[s, np.full_like(s, val)]
        uv = cv2.perspectiveTransform(xy[None], H)[0]
        inside = (uv[:, 0] >= EDGE_MARGIN_PX) & (uv[:, 0] <= w - EDGE_MARGIN_PX) & \
                 (uv[:, 1] >= EDGE_MARGIN_PX) & (uv[:, 1] <= h - EDGE_MARGIN_PX)
        if inside.sum() < 2:
            continue
        a, b = uv[inside][0], uv[inside][-1]
        if np.linalg.norm(b - a) < MIN_LINE_PX:
            continue
        lines[name] = {"court": f"{axis}={val:g}", "kind": kind, "p0": [round(float(a[0])), round(float(a[1]))],
                       "p1": [round(float(b[0])), round(float(b[1]))], "band": band}
    landmarks = {}
    for name, (xy, (l1, l2)) in LANDMARKS.items():
        if l1 in lines and l2 in lines:
            u, v = cv2.perspectiveTransform(np.array([[xy]], float), H)[0, 0]
            if 0 <= u < w and 0 <= v < h:
                landmarks[name] = {"court": xy, "lines": [l1, l2]}
    if len(landmarks) < 4:
        raise SystemExit(f"guides: only {len(landmarks)} landmarks visible from the clicks; need >= 4")
    return lines, landmarks


def guides_from_points(match: str, accept_proposed: bool = False) -> dict:
    pp = artefacts.artefact(match, "calibration_points")
    if not pp.exists():
        raise SystemExit(f"no {rel(pp)}: click the landmarks in web/calibrate.html?match={match} first")
    doc = json.loads(pp.read_text())
    if doc.get("status") == PROPOSED and not accept_proposed:
        raise SystemExit(f"guides: {rel(pp)} is a proposal of the AI first pass (pipeline/calib_ai.py), not "
                         f"confirmed yet: check or refine it in web/calibrate.html?match={match} and press Confirm "
                         "(or pass --accept-proposed)")
    w, h = doc["image_size"]
    sj = artefacts.work_dir(match) / "calib" / "stills.json"
    if sj.exists() and list(json.loads(sj.read_text())["image_size"]) != [w, h]:
        raise SystemExit(f"guides: points were clicked on a {w}x{h} image, the video is "
                         f"{json.loads(sj.read_text())['image_size']}")
    pts = {k: v for k, v in doc["points"].items() if k in LANDMARKS and v is not None}
    unknown = sorted(set(doc["points"]) - set(LANDMARKS))
    if unknown:
        print(f"guides: ignoring unknown landmark names {unknown}")
    H, err = point_homography(pts)
    if len(pts) == 4:
        print("guides: WARNING exactly 4 points fit exactly, so a mis-click cannot show; 6+ are checked")
    for k, e in zip(pts, err):
        if e > 8:
            print(f"guides: WARNING {k} is {e:.1f} px off the homography of the other clicks (mis-click?)")
    lines, landmarks = guide_geometry(H, w, h)
    g = {"_doc": (f"Guides generated by pipeline/calib_setup.py guides from {len(pts)} clicked landmarks "
                  f"({rel(pp)}, {dt.date.today().isoformat()}); click RMS {float(np.sqrt(np.mean(err ** 2))):.1f} px. "
                  "calibrate.py refines each line within `band` px. See docs/CALIBRATION.md."),
         "video": rel(video_of(match)), "image_size": [w, h], "lines": lines, "landmarks": landmarks,
         "check_times": check_times(float(C.load(match)["video"]["source"]["duration"]))}
    write_guides(match, g)
    return g


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["stills", "reuse", "guides"])
    match_cli.add_match_arg(ap)
    ap.add_argument("--from", dest="src", help="reuse: only try this match")
    ap.add_argument("--accept-proposed", action="store_true",
                    help="guides: use points the AI first pass proposed even though nobody confirmed them")
    a = ap.parse_args(argv)
    m = match_cli.match_arg(a)
    if a.cmd == "stills":
        make_stills(m)
    elif a.cmd == "reuse":
        return 0 if reuse(m, a.src)["ok"] else 1
    else:
        guides_from_points(m, a.accept_proposed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
