"""Panel clips for Astra: the clip technique of the endings and adjudication jobs.

A batch clip is a run of labelled segments (one per rally ending / question), one black frame
between segments. Each segment: source frames at the job's fps, everything outside our court's
volume blacked out (a matte from the calibrated camera: hides the neighbouring courts and makes
the PNG frames ~25 % smaller), the whole view beside a magnified far half, a big label burned in
the black top-left corner. One clip frame (H px tall):
  left:  the whole (matted) camera view at FULL_W x H
  right: the far half magnified (~2.2x the left panel's scale), ZOOM_W x ZOOM_H, centred
         vertically in black; its source rectangle comes from the calibrated camera (zoom_rect)
At 568x320 (one panel) far players were ~15 px tall and the far ball ~1.5 px; the zoom costs ~8 %
more tokens per frame than that and makes far endings readable.

The Astra cache key hashes the clip bytes, so every ffmpeg argument and file name here is part of
the cached answers (a rebuilt clip that differs re-pays its batch): change nothing, add new
parameters instead. Clips are kept on disk for the same reason.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra  # noqa: E402
import astra_job  # noqa: E402
import config as C  # noqa: E402
import model as M  # noqa: E402

FPS = 4.0              # default fps (the endings pass); clips at another fps carry "_f<fps>" in their names
H = 240
FULL_W = 426
ZOOM_W, ZOOM_H = 408, 168
SEP = 4                # black separator before the zoom panel
W = FULL_W + SEP + ZOOM_W
GAP_FRAMES = 1         # black frames between segments
MAX_FRAMES = 178       # per batch: 178 x ~320 KB (measured PNG, e01) = ~57 MB < the 60 MB exec cap
PAYLOAD_SAFETY = 1.05  # measured local PNG bytes x this = payload estimate (the tool's PNGs were
                       # ~equal to or smaller than ffmpeg's on the 360p proxy: 397 KB base64 vs 395 KB)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


class ClipError(astra_job.AstraJobError):
    """A built clip does not match its plan (frame count) or exceeds the exec output cap."""


# ---------------------------------------------------------------------------- layout
def layout(segments: list[dict], fps: float, gap_frames: int = GAP_FRAMES) -> float:
    """Place segments (each with "frames") one after another with `gap_frames` black frames
    between them: sets each segment's "clip_t0" (clip time of its first frame, rounded to ms)
    and returns the clip duration in seconds (unrounded)."""
    t = 0.0
    for j, e in enumerate(segments):
        t += gap_frames / fps if j else 0.0
        e["clip_t0"] = round(t, 3)
        t += e["frames"] / fps
    return t


def greedy(sizes: list[int], cap: int, gap_frames: int = GAP_FRAMES) -> list[list[int]]:
    """Consecutive groups of item indices with <= cap frames each (gaps included)."""
    out, cur, n = [], [], 0
    for i, f in enumerate(sizes):
        add = f + (gap_frames if cur else 0)
        if cur and n + add > cap:
            out.append(cur)
            cur, n, add = [], 0, f
        cur.append(i)
        n += add
    return out + ([cur] if cur else [])


def pack(sizes: list[int], items: list, cap: int = MAX_FRAMES) -> list[list]:
    """Consecutive batches of <= cap frames (gaps included), as few as greedy packing allows, and
    balanced: the smallest per-batch cap that still needs no more batches (no 2-rally tail batch
    paying the full ~23k overhead)."""
    n = len(greedy(sizes, cap))
    best = next(c for c in range(max(sizes), cap + 1) if len(greedy(sizes, c)) <= n)
    return [[items[i] for i in b] for b in greedy(sizes, best)]


# ---------------------------------------------------------------------------- ffmpeg
def ff(*args) -> None:
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *map(str, args)], check=True)


def enc(fps: float = FPS) -> list:
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-threads", "1", "-r", f"{fps:g}", "-an"]


class PanelClips:
    """Builds the panel clips of one job: segments, black gap clips, batch clips, the matte and
    the PNG frames for the payload estimate, all under the job's scratch dir."""

    def __init__(self, match: str, source: Path, scratch: Path):
        self.match, self.source, self.dir = match, Path(source), Path(scratch)

    def calibration(self) -> dict:
        return json.loads((C.data_dir(self.match) / "calibration.json").read_text())

    def zoom_rect(self) -> tuple[int, int, int, int]:
        """Source rectangle (w, h, x, y) of the zoom panel: the bounding box of the far half (net
        to far glass, 0.2 m outside the side lines up to 1 m high, the far glass up to 3 m), grown
        to the panel's aspect around its centre, clamped to the frame, even sizes."""
        cal = self.calibration()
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

    def court_matte(self) -> Path:
        """RGBA PNG at source size: transparent over our court's volume, opaque black elsewhere.
        Volume = union of projected convex hulls (floor + 0.4 m; side walls up to 2 m from y = -6;
        far half walls up to 3.5 m; a central lob corridor up to 8 m over the far half and 4 m
        over the near half; the far back glass up to 6 m), dilated 12 px. Near-camera high points
        are skipped: the lens model folds there."""
        out = self.dir / "matte.png"
        if out.exists():
            return out
        cal = self.calibration()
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

    def segment(self, e: dict, matte: Path, fps: float = FPS) -> Path:
        """One labelled two-panel segment of e["frames"] frames at `fps` from e["t0"] (match s).
        e["rally"] is only a file-name key (any segment id works); e["label"] is burned in."""
        sfx = "" if fps == FPS else f"_f{fps:g}"
        out = self.dir / "segments" / f"{e['rally']}_{e['t0']:.3f}_{e['frames']}{sfx}.mp4"
        if out.exists():
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        zw, zh, zx, zy = self.zoom_rect()
        pad_y = (H - ZOOM_H) // 2
        vf = (f"[0:v]fps={fps:g}[v];[v][1:v]overlay,split[a][b];"
              f"[a]scale={FULL_W}:{H}:flags=area,"
              f"drawtext=fontfile={FONT}:text={e['label']}:x=6:y=4:fontsize=30:fontcolor=white[l];"
              f"[b]crop={zw}:{zh}:{zx}:{zy},scale={ZOOM_W}:{ZOOM_H}:flags=area,"
              f"pad={ZOOM_W + SEP}:{H}:{SEP}:{pad_y}:black,"
              f"drawtext=fontfile={FONT}:text='FAR HALF ZOOM':x={SEP + 8}:y={pad_y - 28}:fontsize=18:fontcolor=white[r];"
              f"[l][r]hstack[o]")
        ff("-ss", f"{e['t0']:.3f}", "-i", self.source, "-i", matte, "-filter_complex", vf, "-map", "[o]",
           "-frames:v", e["frames"], *enc(fps), out)
        return out

    def batch(self, b: dict) -> Path:
        """Concatenate a batch's segments (b["endings"]) with one black frame between them, at
        b.get("fps", FPS). Kept on disk: the Astra cache key hashes the clip bytes."""
        fps = b.get("fps", FPS)
        out = self.dir / "clips" / f"{b['id']}.mp4"
        if out.exists():
            return out
        matte = self.court_matte()
        segs = [self.segment(e, matte, fps) for e in b["endings"]]
        gap = self.dir / "segments" / (f"black_{GAP_FRAMES}.mp4" if fps == FPS else f"black_{GAP_FRAMES}_f{fps:g}.mp4")
        if not gap.exists():
            ff("-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={fps:g}", "-frames:v", GAP_FRAMES, *enc(fps), gap)
        lst = self.dir / "clips" / f"{b['id']}.txt"
        lst.parent.mkdir(parents=True, exist_ok=True)
        items = []
        for i, s in enumerate(segs):
            if i:
                items.append(gap)
            items.append(s)
        lst.write_text("".join(f"file '{p.resolve()}'\n" for p in items))
        ff("-f", "concat", "-safe", "0", "-i", lst, *enc(fps), out)
        n = int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                                "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(out)],
                               capture_output=True, text=True, check=True).stdout.strip())
        if n != b["frames"]:
            out.unlink()
            raise ClipError(f"{b['id']}: clip has {n} frames, plan says {b['frames']}")
        est = self.payload_estimate(b, out)
        if est > astra.EXEC_OUTPUT_CAP:
            raise ClipError(f"{b['id']}: ~{est / 1e6:.0f} MB of frames > the exec cap: lower MAX_FRAMES and re-plan")
        return out

    def payload_estimate(self, b: dict, clip: Path) -> float:
        """Sum of the clip's frames as PNG (what video_view returns, base64 ~ ffmpeg's PNG size)."""
        d = self.dir / "png" / b["id"]
        if not d.exists() or len(list(d.glob("*.png"))) != b["frames"]:
            d.mkdir(parents=True, exist_ok=True)
            ff("-i", clip, f"{d}/%04d.png")
        return PAYLOAD_SAFETY * sum(p.stat().st_size for p in d.glob("*.png"))
