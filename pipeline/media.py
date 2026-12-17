"""ffmpeg / ffprobe invocation shared by the stages: probe a video, grab one raw frame, read a raw
window of frames, stream frames.

Every helper returns raw BGR24 (`-f rawvideo -pix_fmt bgr24 -`) and keeps the exact command line
its callers used before it existed: the flags that differ between callers (`-v` or `-loglevel`,
`-nostdin`, `-threads`, the `-ss` precision) are parameters, so frames stay byte-identical.
tests/pipeline/test_media.py pins each caller's argv.

Seeking: `-ss` goes before `-i` (fast input seek). The first frame can start up to 0.5 s after the
requested time on some inputs (AGENTS.md "Lessons learned"): callers that need exact times label
frames themselves.
"""
from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path

RAW_BGR24 = ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"]


def probe_duration(video: str | Path, of: str = "default=nw=1:nk=1") -> float:
    """Container duration in seconds (`ffprobe -show_entries format=duration`). `of` is the
    ffprobe output format; both forms in use print the bare number."""
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", of, str(video)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def probe_size(video: str | Path) -> tuple[int, int]:
    """(width, height) of the first video stream."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "csv=p=0", str(video)],
                         check=True, capture_output=True, text=True).stdout.strip().split(",")
    return int(out[0]), int(out[1])


def grab_frame_raw(video: str | Path, t: float, *, ss_fmt: str = ".3f", log_flag: str = "-v",
                   vf: str | None = None) -> bytes:
    """Raw BGR24 bytes of the one frame at t (s); `vf` an optional ffmpeg filter (e.g. a crop).
    `log_flag` is "-v" or its long form "-loglevel" (same effect, kept per caller)."""
    cmd = ["ffmpeg", log_flag, "error", "-ss", f"{t:{ss_fmt}}", "-i", str(video), "-frames:v", "1",
           *(["-vf", vf] if vf else []), *RAW_BGR24]
    return subprocess.run(cmd, capture_output=True, check=True).stdout


def read_window_raw(video: str | Path, t0: float, dur: float, *, check: bool = True) -> bytes:
    """Raw BGR24 bytes of every frame in [t0, t0 + dur) at the source frame rate (stdin closed:
    safe inside a worker pool). check=False returns whatever ffmpeg produced (maybe nothing)."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t0:.3f}", "-i", str(video), "-t", f"{dur:.3f}",
           *RAW_BGR24]
    return subprocess.run(cmd, capture_output=True, check=check).stdout


def stream_raw(video: str | Path, start: float, dur: float, vf: str, frame_bytes: int, *,
               threads: int = 2) -> Iterator[bytes]:
    """Yield the raw BGR24 frames of [start, start + dur) after the filter `vf` (no audio), each
    `frame_bytes` long, from a pipe (a partial last frame is dropped)."""
    cmd = ["ffmpeg", "-v", "error", "-threads", str(threads), "-ss", f"{start:.3f}", "-i", str(video),
           "-t", f"{dur:.3f}", "-an", "-vf", vf, *RAW_BGR24]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=frame_bytes * 2)
    try:
        while True:
            buf = p.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            yield buf
    finally:
        p.stdout.close()
        p.wait()
