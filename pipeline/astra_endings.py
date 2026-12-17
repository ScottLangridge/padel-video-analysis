"""Rally-endings pass with GPT-6.3 Astra: who won each point, and how.

The full-match pass (astra_annotate.py, fps 1, res 240) gets point winners wrong too often (the
deciding bounce falls between 1 fps frames, far-court endings are tiny). This pass shows Astra
only the END of every rally, from the SOURCE video, at 4 fps:

  plan   per rally: window [last hit - PRE_S, max(end_s, last hit + MIN_AFTER_S) + POST_S],
         at most MAX_WIN_S, snapped to the 1/FPS grid; rallies packed in time order into batches
         of <= MAX_FRAMES frames (the 64 MiB exec cap: ~260 KB of base64 PNG per frame here)
         -> work/<m>/astra/endings/plan.json
  build  per rally a segment: source frames at FPS, everything outside our court's volume
         blacked out (matte from the calibrated camera: hides the neighbouring courts and makes
         the PNG frames ~25 % smaller), scaled to WxH, a big "R012" label burned in the black
         top-left corner; one black frame between segments; concatenated per batch
         -> work/<m>/astra/endings/clips/<batch>.mp4 (kept: the cache key hashes the clip bytes)
  run    one cached Astra call per batch (pipeline/astra.py, frames only, the whole clip in one
         video_view sweep); resumable: answered batches cost nothing; stops on a quota error
         (exit 3), a refused call (exit 4) or 2 failures / unusable answers in a row
  merge  -> data/<m>/astra/endings.json: per rally the answer fields, winner_team (from the
         answer's near/far and the line-up), batch id, cache key, match times; plus agreement
         with annotations.json winners. Zero credits.
  stills write the frames Astra saw for some rallies (contact sheets) for checking by eye.

Results (court7, 2026-12-17): 20 calls, 1.235M input / 28k output; 195/195 answered; winners
agree with annotations.json on 139/175 (117/141 at confidence >= 0.7); complete games fitting padel
scoring 3/29 -> 11/29. 33 windows began after the point was over (phantom late hits in the
full-match pass); `plan-redo` re-asked them (e21-e25, prompt v3, 5 calls, 277k input) with the
5 s before the first window (earlier where the ball track shows a point-ending flight); the
first answers are kept in `superseded`. Afterwards 5 still look already over.

Usage:
  .venv/bin/python pipeline/astra_endings.py plan|build|estimate|status|merge [--match M]
  .venv/bin/python pipeline/astra_endings.py run --only e01          # validation batch
  .venv/bin/python pipeline/astra_endings.py run                     # every batch not yet answered
  .venv/bin/python pipeline/astra_endings.py stills --rallies r003,r007
  .venv/bin/python pipeline/astra_endings.py plan-redo [--rallies r019,...]   # then `run` again:
         re-ask the rallies whose current answer says already_over_at_start (or the given ones)

Prompt versions are (template, schema) in PROMPTS; never edit a sent prompt, add a version.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra  # noqa: E402
import config as C  # noqa: E402
import model as M  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

FPS = 4.0              # frames per second, in the clip AND in video_view (one frame per clip frame)
# Frame layout (one clip frame = two panels side by side, H px tall):
#   left:  the whole (matted) camera view at FULL_W x H
#   right: the far half magnified (~2.2x the left panel's scale), ZOOM_W x ZOOM_H, centred
#          vertically in black; its source rectangle comes from the calibrated camera (zoom_rect)
# At 568x320 (one panel) far players were ~15 px tall and the far ball ~1.5 px; the zoom costs
# ~8 % more tokens per frame than that and makes far endings readable.
H = 240
FULL_W = 426
ZOOM_W, ZOOM_H = 408, 168
SEP = 4                # black separator before the zoom panel
W = FULL_W + SEP + ZOOM_W
PRE_S = 1.0            # s before the last hit Astra reported
MIN_AFTER_S = 1.0      # the rally end is at least this long after the last hit
POST_S = 1.5           # s after the rally end (e01 used 2.0; trimmed for budget, e01's
                       # decisive moments were all >= 1.25 s before the window end)
MAX_WIN_S = 5.5        # e01: 6.0
GAP_FRAMES = 1         # black frames between endings
MAX_FRAMES = 178       # per batch: 178 x ~320 KB (measured PNG, e01) = ~57 MB < the 60 MB exec cap
PAYLOAD_SAFETY = 1.05  # measured local PNG bytes x this = payload estimate (the tool's PNGs were
                       # ~equal to or smaller than ffmpeg's on the 360p proxy: 397 KB base64 vs 395 KB)
TOKENS_PER_FRAME = 229  # measured on e01 (838x240 incl. the black gap frames): (61,495 - 23k) / 168
OVERHEAD_TOKENS = 23000
VIEW = dict(fps=FPS, res=H, modalities=("frames",), effort="low")
MAX_FAILS_IN_A_ROW = 2
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# v1: e01 only (validation). v2: adds already_over_at_start (e01 showed a window that began after
# the point had ended, behind phantom late hits in annotations.json, and v1 invented an ending).
PROMPTS = {"v1": ("endings_template_v1.txt", "endings_schema_v1.json"),
           "v2": ("endings_template_v2.txt", "endings_schema_v2.json"),
           "v3": ("endings_template_v3.txt", "endings_schema_v2.json")}
CURRENT = "v2"
REDO_VERSION = "v3"    # redo windows: the timing sentence of v2 describes them wrongly

# What each end_type means for the point: does the last hitter's pair win it?
HITTER_WINS = {"winner_bounce_in_then_unreturned": True, "double_bounce_missed": True,
               "out_before_bounce_back": False, "out_side_left": False, "out_side_right": False,
               "net": False, "double_fault": False, "forced_error": False, "unforced_error": False}


class Match:
    def __init__(self, match: str):
        self.id = match
        self.cfg = C.load(match)
        self.data = C.data_dir(match) / "astra"
        self.work = C.work_dir(match) / "astra" / "endings"
        self.source = ROOT / self.cfg["video"]["source"]["path"]
        self.ann = json.loads((self.data / "annotations.json").read_text())
        self.lus = C.lineups(match)

    def descriptor(self, pid: str) -> str:
        return (self.cfg.get("players") or {}).get(pid, {}).get("prompt") or pid

    def ends(self, rally: dict) -> dict:
        """{"near": [ids], "far": [ids], "near_team", "far_team"} at the rally."""
        lu = C.lineup_at(self.lus, rally["start_s"])
        near = rally.get("near_team") or lu["near"]
        far = "B" if near == "A" else "A"
        return {"near_team": near, "far_team": far, "near": lu["teams"][near], "far": lu["teams"][far]}


def label(rid: str) -> str:
    return "R" + rid.lstrip("r")


# ---------------------------------------------------------------------------- plan

def window(r: dict) -> tuple[float, float]:
    """[t0, t1) in match seconds, duration a multiple of 1/FPS."""
    lh = r["hits"][-1]["t"] if r.get("hits") else r["start_s"]
    t0 = lh - PRE_S
    t1 = max(r["end_s"], lh + MIN_AFTER_S) + POST_S
    n = min(int(math.ceil((t1 - t0) * FPS - 1e-6)), int(MAX_WIN_S * FPS))
    return round(t0, 3), round(t0 + n / FPS, 3)


def _greedy(sizes: list[int], cap: int) -> list[list[int]]:
    out, cur, n = [], [], 0
    for i, f in enumerate(sizes):
        add = f + (GAP_FRAMES if cur else 0)
        if cur and n + add > cap:
            out.append(cur)
            cur, n, add = [], 0, f
        cur.append(i)
        n += add
    return out + ([cur] if cur else [])


def pack(sizes: list[int], items: list) -> list[list]:
    """Consecutive batches of <= MAX_FRAMES frames (gaps included), as few as greedy packing
    allows, and balanced: the smallest per-batch cap that still needs no more batches (no
    2-rally tail batch paying the full ~23k overhead)."""
    n = len(_greedy(sizes, MAX_FRAMES))
    cap = next(c for c in range(max(sizes), MAX_FRAMES + 1) if len(_greedy(sizes, c)) <= n)
    return [[items[i] for i in b] for b in _greedy(sizes, cap)]


def plan(m: Match) -> dict:
    """Batches of the rallies not yet answered. A batch of an earlier plan with a usable answer
    (any prompt version) is kept as it was (same id, windows and clip), so re-planning after a
    parameter change never re-pays; new batches are numbered after the kept ones."""
    kept = []
    if (m.work / "plan.json").exists():
        kept = [dict(b, kept=True) for b in load_plan(m)["batches"] if best_result(m, b)[0]]
    done = {e["rally"] for b in kept for e in b["endings"]}
    endings = []
    for r in m.ann["rallies"]:
        if r["id"] in done:
            continue
        t0, t1 = window(r)
        endings.append({"rally": r["id"], "label": label(r["id"]), "t0": t0, "t1": t1,
                        "frames": int(round((t1 - t0) * FPS)), **m.ends(r)})
    batches = pack([e["frames"] for e in endings], endings) if endings else []
    out = [{k: v for k, v in b.items() if k != "kept"} for b in kept]
    first = 1 + max((int(b["id"][1:]) for b in kept), default=0)
    for i, b in enumerate(batches):
        t = 0.0
        for j, e in enumerate(b):
            if j:
                t += GAP_FRAMES / FPS
            e["clip_t0"] = round(t, 3)          # clip time of the segment's first frame
            t += e["frames"] / FPS
        out.append({"id": f"e{first + i:02d}", "dur_s": round(t, 3), "frames": int(round(t * FPS)),
                    "endings": b, "method": method()})
    doc = {"match": m.id, "made": dt.datetime.now().isoformat(timespec="seconds"),
           "method": method(), "source": str(m.source.relative_to(ROOT)), "batches": out}
    m.work.mkdir(parents=True, exist_ok=True)
    (m.work / "plan.json").write_text(json.dumps(doc, indent=1))
    return doc


REDO_PRE_S = 2.0       # redo window: s before a suspected last real hit from the ball track
REDO_WIN_S = 5.0       # redo window length (33 rallies x 5 s at 4 fps = 4 calls under the exec cap)
REDO_OVERLAP_S = 0.5   # the redo window ends this far into the first window (which began after the end)
END_OUTCOMES = {"net", "out_back", "out_left", "out_right"}


def redo_window(m: Match, rid: str, old_t0: float, ball: dict) -> tuple[float, float, str]:
    """Window for a rally whose first window began after the point was over (phantom late hits
    in annotations.json): by default the REDO_WIN_S just before the first window (+ a small
    overlap), since the end lies before old_t0. The ball track (work/<m>/ball.json,
    docs/BALL.md) moves it earlier when it shows a well-observed point-ending flight (outcome
    net/out_*, quality >= 0.8, >= 30 inlier frames, no well-observed flight after it) that starts
    too early for the default window: then [that hit - REDO_PRE_S, + REDO_WIN_S].
    Not used: the last well-observed flight, because balls fed between points are tracked well too."""
    t1 = old_t0 + REDO_OVERLAP_S
    n = int(REDO_WIN_S * FPS)
    fl = sorted((f for f in ball.get(rid, []) if f["shot_type"] != "serve" and f["t0"] < old_t0),
                key=lambda f: f["t0"])
    strong = [f for f in fl if f["quality"] >= 0.8 and f["n_inliers"] >= 30]
    end = strong[-1] if strong and strong[-1]["outcome"] in END_OUTCOMES else None
    if end and end["t0"] - REDO_PRE_S < t1 - REDO_WIN_S:
        t0 = round(end["t0"] - REDO_PRE_S, 3)
        return t0, round(t0 + n / FPS, 3), f"ball track: point-ending flight {end['id']} ({end['outcome']})"
    t0 = round(t1 - n / FPS, 3)
    why = "the 5 s before the first window" + (f" (ball track agrees: {end['id']} {end['outcome']})" if end else "")
    return t0, round(t1, 3), why


def plan_redo(m: Match, rids: list[str]) -> dict:
    """Append batches that re-ask `rids` with redo windows; merge uses the newest answer and
    keeps the earlier ones in `superseded`."""
    doc = load_plan(m)
    ball = {}
    for f in json.loads((C.work_dir(m.id) / "ball.json").read_text())["flights"]:
        ball.setdefault(f["rally_id"], []).append(f)
    last = {}
    for b in doc["batches"]:
        for e in b["endings"]:
            last[e["rally"]] = e
    pending = {e["rally"] for b in doc["batches"] if b.get("redo") and not best_result(m, b)[0]
               for e in b["endings"]}
    endings = []
    for rid in rids:
        if rid in pending:
            continue
        r = next(x for x in m.ann["rallies"] if x["id"] == rid)
        t0, t1, why = redo_window(m, rid, last[rid]["t0"], ball)
        endings.append({"rally": rid, "label": label(rid), "t0": t0, "t1": t1,
                        "frames": int(round((t1 - t0) * FPS)), "window_from": why, **m.ends(r)})
    first = 1 + max(int(b["id"][1:]) for b in doc["batches"])
    for i, b in enumerate(pack([e["frames"] for e in endings], endings) if endings else []):
        t = 0.0
        for j, e in enumerate(b):
            t += GAP_FRAMES / FPS if j else 0.0
            e["clip_t0"] = round(t, 3)
            t += e["frames"] / FPS
        doc["batches"].append({"id": f"e{first + i:02d}", "dur_s": round(t, 3), "frames": int(round(t * FPS)),
                               "endings": b, "redo": True, "version": REDO_VERSION,
                               "method": (f"redo: {REDO_WIN_S:g} s ending {REDO_OVERLAP_S:g} s into the first window, or "
                                          f"from {REDO_PRE_S:g} s before a ball-track point-ending flight (redo_window)")})
    (m.work / "plan.json").write_text(json.dumps(doc, indent=1))
    return doc


def method() -> str:
    return (f"window [last hit - {PRE_S:g}, max(end_s, last hit + {MIN_AFTER_S:g}) + {POST_S:g}] "
            f"<= {MAX_WIN_S:g} s from annotations.json; {FPS:g} fps, {W}x{H} (whole view + far-half zoom), "
            f"court-volume matte; <= {MAX_FRAMES} frames per batch, {GAP_FRAMES} black frame between endings")


def load_plan(m: Match) -> dict:
    return json.loads((m.work / "plan.json").read_text())


# ---------------------------------------------------------------------------- build

def calibration(m: Match) -> dict:
    return json.loads((C.data_dir(m.id) / "calibration.json").read_text())


def zoom_rect(m: Match) -> tuple[int, int, int, int]:
    """Source rectangle (w, h, x, y) of the zoom panel: the bounding box of the far half (net to
    far glass, 0.2 m outside the side lines up to 1 m high, the far glass up to 3 m), grown to the
    panel's aspect around its centre, clamped to the frame, even sizes."""
    cal = calibration(m)
    fw, fh = cal["image_size"]
    pts = [M.px_from_court3d(cal, (x, y, z)) for x in (-5.2, 5.2) for y in (0, 5, 10.2) for z in (0, 1)]
    pts += [M.px_from_court3d(cal, (x, 10.2, 3)) for x in (-5.2, 5.2)]
    pts = np.array(pts, float)
    (x0, y0), (x1, y1) = pts.min(0), pts.max(0)
    w, h = x1 - x0, y1 - y0
    if w / h < ZOOM_W / ZOOM_H:
        w = h * ZOOM_W / ZOOM_H
    else:
        h = w * ZOOM_H / ZOOM_W
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = min(w, fw), min(h, fh)
    x = int(np.clip(cx - w / 2, 0, fw - w)) // 2 * 2
    y = int(np.clip(cy - h / 2, 0, fh - h)) // 2 * 2
    return int(w) // 2 * 2, int(h) // 2 * 2, x, y


def court_matte(m: Match) -> Path:
    """RGBA PNG at source size: transparent over our court's volume, opaque black elsewhere.
    Volume = union of projected convex hulls (floor + 0.4 m; side walls up to 2 m from y = -6;
    far half walls up to 3.5 m; a central lob corridor up to 8 m over the far half and 4 m over
    the near half; the far back glass up to 6 m), dilated 12 px. Near-camera high points are
    skipped: the lens model folds there."""
    out = m.work / "matte.png"
    if out.exists():
        return out
    cal = calibration(m)
    w, h = cal["image_size"]
    L = np.linspace

    def hull(xs, ys, zs):
        pts = [M.px_from_court3d(cal, (x, y, z)) for x in xs for y in ys for z in zs]
        pts = [p for p in pts if p and -400 < p[0] < w + 400 and -800 < p[1] < h + 400]
        return np.round(cv2.convexHull(np.array(pts, np.float32))[:, 0]).astype(np.int32)

    mask = np.zeros((h, w), np.uint8)
    for poly in (hull(L(-5.4, 5.4, 12), L(-9.3, 10.4, 40), (0,)),
                 hull((-5.4, 5.4), L(-6, 10.4, 30), L(0, 2, 3)),
                 hull((-5.4, 5.4), L(0, 10.4, 10), L(0, 3.5, 3)),
                 hull((-3, 3), L(0, 10.4, 10), L(0, 8, 5)),
                 hull((-5.4, 5.4), (10.4,), L(0, 6, 4)),
                 hull((-3, 3), L(-5, 0, 6), L(0, 4, 3))):
        cv2.fillPoly(mask, [poly], 255)
    mask = cv2.dilate(mask, np.ones((25, 25), np.uint8))
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[..., 3] = 255 - mask
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), rgba)
    return out


def _ff(*args):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *map(str, args)], check=True)


def enc(fps: float = FPS) -> list:
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-threads", "1", "-r", f"{fps:g}", "-an"]


def build_segment(m: Match, e: dict, matte: Path, fps: float = FPS) -> Path:
    """One labelled two-panel segment of e["frames"] frames at `fps` from e["t0"] (match s).
    e["rally"] is only a file-name key (any segment id works); e["label"] is burned in."""
    sfx = "" if fps == FPS else f"_f{fps:g}"
    out = m.work / "segments" / f"{e['rally']}_{e['t0']:.3f}_{e['frames']}{sfx}.mp4"
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    zw, zh, zx, zy = zoom_rect(m)
    pad_y = (H - ZOOM_H) // 2
    vf = (f"[0:v]fps={fps:g}[v];[v][1:v]overlay,split[a][b];"
          f"[a]scale={FULL_W}:{H}:flags=area,"
          f"drawtext=fontfile={FONT}:text={e['label']}:x=6:y=4:fontsize=30:fontcolor=white[l];"
          f"[b]crop={zw}:{zh}:{zx}:{zy},scale={ZOOM_W}:{ZOOM_H}:flags=area,"
          f"pad={ZOOM_W + SEP}:{H}:{SEP}:{pad_y}:black,"
          f"drawtext=fontfile={FONT}:text='FAR HALF ZOOM':x={SEP + 8}:y={pad_y - 28}:fontsize=18:fontcolor=white[r];"
          f"[l][r]hstack[o]")
    _ff("-ss", f"{e['t0']:.3f}", "-i", m.source, "-i", matte, "-filter_complex", vf, "-map", "[o]",
        "-frames:v", e["frames"], *enc(fps), out)
    return out


def build_batch(m: Match, b: dict) -> Path:
    """Concatenate a batch's segments (b["endings"]) with one black frame between them, at
    b.get("fps", FPS). Kept on disk: the Astra cache key hashes the clip bytes."""
    fps = b.get("fps", FPS)
    out = m.work / "clips" / f"{b['id']}.mp4"
    if out.exists():
        return out
    matte = court_matte(m)
    segs = [build_segment(m, e, matte, fps) for e in b["endings"]]
    gap = m.work / "segments" / (f"black_{GAP_FRAMES}.mp4" if fps == FPS else f"black_{GAP_FRAMES}_f{fps:g}.mp4")
    if not gap.exists():
        _ff("-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={fps:g}", "-frames:v", GAP_FRAMES, *enc(fps), gap)
    lst = m.work / "clips" / f"{b['id']}.txt"
    lst.parent.mkdir(parents=True, exist_ok=True)
    items = []
    for i, s in enumerate(segs):
        if i:
            items.append(gap)
        items.append(s)
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in items))
    _ff("-f", "concat", "-safe", "0", "-i", lst, *enc(fps), out)
    n = int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                            "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(out)],
                           capture_output=True, text=True, check=True).stdout.strip())
    if n != b["frames"]:
        out.unlink()
        raise SystemExit(f"{b['id']}: clip has {n} frames, plan says {b['frames']}")
    est = payload_estimate(m, b, out)
    if est > astra.EXEC_OUTPUT_CAP:
        raise SystemExit(f"{b['id']}: ~{est / 1e6:.0f} MB of frames > the exec cap: lower MAX_FRAMES and re-plan")
    return out


def payload_estimate(m: Match, b: dict, clip: Path) -> float:
    """Sum of the clip's frames as PNG (what video_view returns, base64 ~ ffmpeg's PNG size)."""
    d = m.work / "png" / b["id"]
    if not d.exists() or len(list(d.glob("*.png"))) != b["frames"]:
        d.mkdir(parents=True, exist_ok=True)
        _ff("-i", clip, f"{d}/%04d.png")
    return PAYLOAD_SAFETY * sum(p.stat().st_size for p in d.glob("*.png"))


# ---------------------------------------------------------------------------- prompt / run

def render_prompt(m: Match, b: dict, version: str) -> str:
    tpl = (m.data / "prompts" / PROMPTS[version][0]).read_text()
    players = "\n".join(f"- {m.descriptor(p)}" for p in ("P1", "P2", "P3", "P4"))
    labels = "\n".join(
        f"- {e['label']} (clip {e['clip_t0']:.2f}-{e['clip_t0'] + e['frames'] / FPS:.2f} s): "
        f"near = {' + '.join(e['near'])}, far = {' + '.join(e['far'])}" for e in b["endings"])
    return tpl.format(players=players, labels=labels)


def tag_of(b: dict, version: str) -> str:
    return f"endings_{b['id']}_{version}"


def run_batch(m: Match, b: dict, version: str, dry_run: bool = False) -> dict:
    clip = build_batch(m, b)
    est = payload_estimate(m, b, clip)
    prompt = render_prompt(m, b, version)
    schema = json.loads((m.data / "prompts" / PROMPTS[version][1]).read_text())
    meta = {"batch": b["id"], "version": version, "rallies": [e["rally"] for e in b["endings"]],
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()[:16],
            "payload_est_bytes": int(est)}
    return astra.ask(m.id, prompt, schema, start=0.0, dur=b["dur_s"], clip=clip, payload_est=est,
                     purpose=f"endings {b['id']} ({version}, {len(b['endings'])} rallies)",
                     tag=tag_of(b, version), meta=meta, dry_run=dry_run, **VIEW)


def cached_result(m: Match, b: dict, version: str) -> dict | None:
    """The cached answer for this batch's exact clip + prompt (no call: dry key lookup)."""
    p = C.work_dir(m.id) / "astra" / f"{tag_of(b, version)}.json"
    if not p.exists():
        return None
    r = json.loads(p.read_text())
    if (r.get("meta") or {}).get("rallies") != [e["rally"] for e in b["endings"]]:
        return None
    return r


def best_result(m: Match, b: dict) -> tuple[str | None, dict | None]:
    """Newest prompt version with a usable cached answer for this batch."""
    for v in reversed(PROMPTS):
        r = cached_result(m, b, v)
        if usable(r):
            return v, r
    return None, None


def usable(r: dict | None) -> bool:
    return bool(r and r.get("status") == "ok" and r.get("answer") and r["answer"].get("frames_complete", True))


def status_line(m: Match, msg: str) -> None:
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    with (C.work_dir(m.id) / "astra" / "STATUS.md").open("a") as f:
        f.write(f"- {now} endings: {msg}\n")
    print(msg, flush=True)


def estimate(m: Match, doc: dict) -> dict:
    frames = sum(b["frames"] for b in doc["batches"])
    calls = len(doc["batches"])
    tok = calls * OVERHEAD_TOKENS + frames * TOKENS_PER_FRAME
    return {"batches": calls, "rallies": sum(len(b["endings"]) for b in doc["batches"]),
            "frames": frames, "video_s": round(frames / FPS, 1), "est_input_tokens": tok}


# ---------------------------------------------------------------------------- merge

def merge(m: Match) -> dict:
    doc = load_plan(m)
    old = {r["id"]: r for r in m.ann["rallies"]}
    rallies, missing, batches = {}, [], {}

    def put(rid: str, rec: dict) -> None:
        """A rally answered again by a later (redo) batch: the newest answer is used, the earlier
        ones are kept, oldest first, in `superseded`."""
        prev = rallies.get(rid)
        if prev is not None:
            rec["superseded"] = prev.pop("superseded", []) + [prev]
        rallies[rid] = rec

    for b in doc["batches"]:
        v, r = best_result(m, b)
        if r is None:
            missing.append(b["id"])
            continue
        batches[b["id"]] = {"key": r["key"], "version": v, "usage": r["usage"],
                            "notes": r["answer"].get("notes")}
        got = {a["label"].strip().upper(): a for a in r["answer"]["endings"]}
        for e in b["endings"]:
            a = got.get(e["label"])
            if a is None:
                put(e["rally"], {"batch": b["id"], "raw_ref": r["key"], "status": "not_answered"})
                continue
            team = {"near": e["near_team"], "far": e["far_team"]}
            winner = team.get(a["winner_end"], "unknown")
            hitter_team = C.team_of(m.lus, a["last_hitter"], e["t0"]) if a["last_hitter"] != "unclear" else "unknown"
            # consistency of the answer with itself: end_type vs winner vs last hitter
            hw = HITTER_WINS.get(a["end_type"])
            implied = None if hw is None or hitter_team == "unknown" else (
                hitter_team if hw else ("B" if hitter_team == "A" else "A"))
            to_match = lambda t: round(e["t0"] + t - e["clip_t0"], 2) if t is not None and t >= 0 else None  # noqa: E731
            put(e["rally"], {
                "batch": b["id"], "raw_ref": r["key"], "status": "ok", "label": e["label"],
                "window_from": e.get("window_from", "astra_last_hit"),
                "window_s": [e["t0"], e["t1"]], "clip_t0": e["clip_t0"],
                "last_hitter": a["last_hitter"], "last_hitter_end": a["last_hitter_end"],
                "last_hitter_team": hitter_team,
                "t_last_hit": to_match(a["t_last_hit"]), "t_end": to_match(a["t_end"]),
                "end_type": a["end_type"], "error_kind": a["error_kind"],
                "winner_end": a["winner_end"], "winner_team": winner,
                "consistent": None if implied is None or winner == "unknown" else implied == winner,
                "ended_in_clip": a["ended_in_clip"],
                "already_over_at_start": a.get("already_over_at_start"),
                "evidence": a["evidence"],
                "confidence": a["confidence"],
                "old": {"winner_team": old[e["rally"]].get("winner_team"),
                        "end_reason": old[e["rally"]].get("end_reason"),
                        "last_hitter": old[e["rally"]].get("last_hitter"),
                        "end_confidence": old[e["rally"]].get("end_confidence")}})
    ok = [x for x in rallies.values() if x["status"] == "ok"]
    games = game_fit_counts(m, rallies)
    both = [x for x in ok if x["winner_team"] in ("A", "B") and x["old"]["winner_team"] in ("A", "B")]
    agree = sum(x["winner_team"] == x["old"]["winner_team"] for x in both)
    conf = [x for x in both if x["confidence"] >= 0.7]
    hit_both = [x for x in ok if x["last_hitter"] != "unclear" and x["old"]["last_hitter"]]
    from collections import Counter
    summary = {
        "rallies_planned": len({e["rally"] for b in doc["batches"] for e in b["endings"]}),
        "redone": sorted(k for k, x in rallies.items() if x.get("superseded")),
        "rallies_answered": len(ok), "batches_missing": missing,
        "winner_vs_annotations": {"compared": len(both), "agree": agree,
                                  "agree_frac": round(agree / len(both), 3) if both else None,
                                  "compared_conf_ge_0.7": len(conf),
                                  "agree_conf_ge_0.7": sum(x["winner_team"] == x["old"]["winner_team"] for x in conf)},
        "last_hitter_vs_annotations": {"compared": len(hit_both),
                                       "agree": sum(x["last_hitter"] == x["old"]["last_hitter"] for x in hit_both)},
        "games_fitting_padel_scoring": games,
        "end_type": dict(Counter(x["end_type"] for x in ok).most_common()),
        "winner_team": dict(Counter(x["winner_team"] for x in ok)),
        "self_inconsistent": sorted(k for k, x in rallies.items() if x.get("consistent") is False),
        "already_over_at_start": sorted(k for k, x in rallies.items() if x.get("already_over_at_start")),
        "not_ended_in_clip": sorted(k for k, x in rallies.items() if x.get("ended_in_clip") is False),
        "low_confidence_lt_0.5": sorted(k for k, x in rallies.items() if x.get("status") == "ok" and x["confidence"] < 0.5),
        "tokens": {"input": sum(v["usage"]["input_tokens"] for v in batches.values()),
                   "cached": sum(v["usage"]["cached_input_tokens"] for v in batches.values()),
                   "output": sum(v["usage"]["output_tokens"] for v in batches.values())},
    }
    out = {"match": m.id, "made": dt.datetime.now().isoformat(timespec="seconds"),
           "source": f"pipeline/astra_endings.py, per batch: plan.json method; prompt version in batches[].version",
           "conventions": {
               "winner_team": "from the answer's winner_end (near/far) and the rally's line-up; team A = the pair with P1",
               "end_type": "camera-relative out_side_left/right (left/right of the image); see the prompt "
                           "data/<m>/astra/prompts/endings_template_<version>.txt",
               "consistent": "end_type + last hitter's team imply the same winner as winner_end (null: cannot tell)",
               "t_last_hit/t_end": "match seconds (Astra's clip times mapped back; 4 fps, +-0.25 s)",
               "raw_ref": "cache key: work/<m>/astra/cache/<raw_ref>/ (answer.json, events.jsonl)",
               "old": "the full-match pass (annotations.json) for comparison"},
           "summary": summary, "batches": batches, "rallies": dict(sorted(rallies.items()))}
    (m.data / "endings.json").write_text(json.dumps(out, indent=1))
    return out


def game_fit_counts(m: Match, rallies: dict) -> dict:
    """Free accuracy proxy: of the complete games in annotations.json (one server per game), how
    many have point winners forming exactly one padel game (advantage, or 4-3 golden point), with
    the old winners and with this pass's winners (old where this pass has none / unclear)."""
    from astra_merge import _game_ends_exactly
    old = {r["id"]: r for r in m.ann["rallies"]}
    res = {"complete_games": 0, "fit_old": 0, "fit_new": 0}
    for g in m.ann.get("games", []):
        if g["verdict"].startswith("incomplete"):
            continue
        ids = [i for i in g["rallies"] if old[i].get("end_reason") != "let"
               and (rallies.get(i) or {}).get("end_type") != "let"]
        res["complete_games"] += 1
        o = tuple(old[i]["winner_team"] for i in ids)
        n = tuple((rallies.get(i) or {}).get("winner_team") if (rallies.get(i) or {}).get("winner_team") in ("A", "B")
                  else old[i]["winner_team"] for i in ids)
        res["fit_old"] += all(w in ("A", "B") for w in o) and _game_ends_exactly(o)
        res["fit_new"] += all(w in ("A", "B") for w in n) and _game_ends_exactly(n)
    return res


# ---------------------------------------------------------------------------- stills

def stills(m: Match, rids: list[str]) -> list[Path]:
    """Contact sheet per rally of the exact frames Astra saw (from the batch clip), time-stamped
    in match seconds, upscaled 2x."""
    doc = load_plan(m)
    out = []
    for b in doc["batches"]:
        for e in b["endings"]:
            if e["rally"] not in rids:
                continue
            clip = build_batch(m, b)
            d = m.work / "stills"
            d.mkdir(parents=True, exist_ok=True)
            p = d / f"{e['rally']}.jpg"
            cols = 4
            rows = math.ceil(e["frames"] / cols)
            _ff("-ss", f"{e['clip_t0']:.3f}", "-i", clip, "-frames:v", e["frames"], "-vf",
                f"drawtext=fontfile={FONT}:text='%{{eif\\:{e['t0']}*100+n*25\\:d}}':x=w-170:y=8:fontsize=22:"
                f"fontcolor=yellow,tile={cols}x{rows}", "-frames:v", 1, "-q:v", 3, p)
            out.append(p)
    return out


# ---------------------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("cmd", choices=["plan", "plan-redo", "build", "estimate", "run", "status", "merge", "stills", "todo"])
    ap.add_argument("--match")
    ap.add_argument("--only", help="comma-separated batch ids")
    ap.add_argument("--version", default=CURRENT, choices=list(PROMPTS))
    ap.add_argument("--rallies", help="stills: comma-separated rally ids")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    m = Match(a.match or C.default_match())
    if a.cmd == "plan":
        doc = plan(m)
        print(json.dumps(estimate(m, doc)))
        return 0
    if a.cmd == "plan-redo":
        if a.rallies:
            rids = a.rallies.split(",")
        else:   # every rally whose current answer says the point was over before its window
            cur = json.loads((m.data / "endings.json").read_text())["rallies"]
            rids = [k for k, x in cur.items() if x.get("already_over_at_start") and not x.get("superseded")]
        doc = plan_redo(m, rids)
        new = [b for b in doc["batches"] if b.get("redo") and not best_result(m, b)[0]]
        print(json.dumps({**estimate(m, {"batches": new}), "ids": [b["id"] for b in new]}))
        for b in new:
            for e in b["endings"]:
                print(b["id"], e["rally"], e["t0"], e["t1"], e["window_from"])
        return 0
    doc = load_plan(m)
    bs = [b for b in doc["batches"] if not a.only or b["id"] in a.only.split(",")]
    if a.cmd == "build":
        for b in bs:
            print(b["id"], build_batch(m, b), f"{payload_estimate(m, b, build_batch(m, b)) / 1e6:.1f} MB")
        return 0
    if a.cmd == "estimate":
        est = estimate(m, {"batches": bs})
        built = [b for b in bs if (m.work / "clips" / f"{b['id']}.mp4").exists()]
        mb = [payload_estimate(m, b, m.work / "clips" / f"{b['id']}.mp4") / 1e6 for b in built]
        print(json.dumps({**est, "payload_mb_built": [round(x, 1) for x in mb]}))
        return 0
    if a.cmd == "todo":     # the paid calls `run` would make now (pipeline/run.py confirms them)
        ids = [b["id"] for b in bs if not best_result(m, b)[0]]
        print(json.dumps({"calls": len(ids), "ids": ids}))
        return 0
    if a.cmd == "status":
        for b in doc["batches"]:
            v, r = best_result(m, b)
            print(b["id"], len(b["endings"]), b["frames"], f"ok ({v})" if r else
                  (cached_result(m, b, a.version) or {}).get("status", "todo"))
        return 0
    if a.cmd == "merge":
        print(json.dumps(merge(m)["summary"], indent=1))
        return 0
    if a.cmd == "stills":
        for p in stills(m, a.rallies.split(",")):
            print(p)
        return 0
    fails = 0
    for b in bs:
        if best_result(m, b)[0]:
            continue
        try:
            r = run_batch(m, b, b.get("version", a.version), dry_run=a.dry_run)
        except astra.AstraQuotaError as e:
            status_line(m, f"STOPPED at {b['id']}: credits/rate limit ({str(e)[-200:]!r}). "
                           f"Resume with `pipeline/astra_endings.py run` after the refresh.")
            return 3
        except astra.AstraRefused as e:
            status_line(m, f"STOPPED at {b['id']}: {e}")
            return 4
        except Exception as e:  # noqa: BLE001
            fails += 1
            status_line(m, f"{b['id']} FAILED ({fails} in a row): {str(e)[-300:]!r}")
            if fails >= MAX_FAILS_IN_A_ROW:
                status_line(m, "STOPPED: 2 failures in a row; fix the cause before running again.")
                return 4
            continue
        if a.dry_run:
            continue
        if not usable(r):
            fails += 1
            status_line(m, f"{b['id']} {r.get('status')} ({fails} in a row): delivery {r.get('delivery')}")
            if fails >= MAX_FAILS_IN_A_ROW:
                status_line(m, "STOPPED: 2 unusable answers in a row.")
                return 4
            continue
        fails = 0
        u = r["usage"]
        status_line(m, f"{b['id']} {'cached' if r.get('cached') else 'ok'}: {len(r['answer']['endings'])}/"
                       f"{len(b['endings'])} endings, in {u['input_tokens']:,} / out {u['output_tokens']:,} | "
                       f"{r['answer']['notes'][:160]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
