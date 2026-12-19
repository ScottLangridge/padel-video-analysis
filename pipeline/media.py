"""ffmpeg / ffprobe invocation shared by the stages: probe a video, grab one raw frame, read a raw
window of frames, stream frames, run an encode.

Every frame reader returns raw BGR24 (`-f rawvideo -pix_fmt bgr24 -`). Every helper keeps the exact
command line its callers used before it existed: the flags that differ between callers (`-v` or `-loglevel`,
`-nostdin`, `-threads`, the `-ss` precision) are parameters, so frames stay byte-identical.
`log_flag` has no default in the argv builders: each caller names the one its argv has always had.
tests/pipeline/test_media.py pins each caller's argv.

Seeking: `-ss` goes before `-i` (fast input seek). The first frame can start up to 0.5 s after the
requested time on some inputs (AGENTS.md "Lessons learned"): callers that need exact times label
frames themselves.
"""
from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from pathlib import Path

RAW_BGR24 = ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"]

# The match proxies' encode args (after `-i <source>`): 360p10 (activity, Astra clips), 720p25 (the browser),
# 16 kHz mono wav (activity). Used by orchestrator/local_stages.py make_proxies and scripts/bench_machine.py.
# yuv420p: the camera writes full-range yuvj420p, which browsers may refuse to decode
PROXY_ARGS = {
    "p360": ["-vf", "scale=-2:360,fps=10,format=yuv420p", "-c:v", "libx264", "-crf", "28", "-preset", "veryfast",
             "-c:a", "aac", "-ac", "1", "-b:a", "64k", "-movflags", "+faststart"],
    "p720": ["-vf", "scale=-2:720,fps=25,format=yuv420p", "-c:v", "libx264", "-crf", "26", "-preset", "veryfast",
             "-g", "50", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart"],
    "audio": ["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"]}


def probe_duration(video: str | Path, of: str = "default=nw=1:nk=1") -> float:
    """Container duration in seconds (`ffprobe -show_entries format=duration`). `of` is the
    ffprobe output format; both forms in use print the bare number."""
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", of, str(video)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def probe_csv(video: str | Path, entries: str, *, count_frames: bool = False) -> list[str]:
    """The values of `entries` (e.g. "stream=width,height") of the first video stream, as strings
    (`-of csv=p=0`). count_frames decodes the stream to count its frames (`stream=nb_read_frames`)."""
    cmd = ["ffprobe", "-v", "error", *(["-count_frames"] if count_frames else []), "-select_streams", "v:0",
           "-show_entries", entries, "-of", "csv=p=0", str(video)]
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip().split(",")


def probe_json(video: str | Path, entries: str, *, select_streams: str | None = None,
               timeout: float | None = None) -> dict:
    """ffprobe's JSON for `entries` (e.g. "stream=width,height:format=duration"), optionally of
    one stream only (`select_streams`, e.g. "v:0")."""
    cmd = ["ffprobe", "-v", "error", *(["-select_streams", select_streams] if select_streams else []),
           "-show_entries", entries, "-of", "json", str(video)]
    return json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=timeout).stdout)


def probe_size(video: str | Path) -> tuple[int, int]:
    """(width, height) of the first video stream."""
    out = probe_csv(video, "stream=width,height")
    return int(out[0]), int(out[1])


def grab_frame_raw(video: str | Path, t: float, *, log_flag: str, ss_fmt: str = ".3f",
                   vf: str | None = None) -> bytes:
    """Raw BGR24 bytes of the one frame at t (s); `vf` an optional ffmpeg filter (e.g. a crop).
    `log_flag` is "-v" or its long form "-loglevel" (same effect, kept per caller)."""
    cmd = ["ffmpeg", log_flag, "error", "-ss", f"{t:{ss_fmt}}", "-i", str(video), "-frames:v", "1",
           *(["-vf", vf] if vf else []), *RAW_BGR24]
    return subprocess.run(cmd, capture_output=True, check=True).stdout


def window_argv(video: str | Path, t0: float, dur: float, *, log_flag: str, nostdin: bool = False,
                threads: int | None = None, no_audio: bool = False, vf: str | None = None) -> list[str]:
    """The ffmpeg command that writes every raw BGR24 frame of [t0, t0 + dur) to stdout:
    `ffmpeg [-nostdin] <log_flag> error [-threads N] -ss t0 -i video -t dur [-an] [-vf vf] <raw>`."""
    return ["ffmpeg", *(["-nostdin"] if nostdin else []), log_flag, "error",
            *(["-threads", str(threads)] if threads is not None else []), "-ss", f"{t0:.3f}", "-i", str(video),
            "-t", f"{dur:.3f}", *(["-an"] if no_audio else []), *(["-vf", vf] if vf else []), *RAW_BGR24]


def read_window_raw(video: str | Path, t0: float, dur: float, *, check: bool = True) -> bytes:
    """Raw BGR24 bytes of every frame in [t0, t0 + dur) at the source frame rate (stdin closed:
    safe inside a worker pool). check=False returns whatever ffmpeg produced (maybe nothing)."""
    return subprocess.run(window_argv(video, t0, dur, log_flag="-v", nostdin=True), capture_output=True, check=check).stdout


def pipe_frames(cmd: list[str], frame_bytes: int, *, bufsize: int = -1, kill: bool = False) -> Iterator[bytes]:
    """Run `cmd` (a raw-frame writer such as window_argv) and yield its stdout in `frame_bytes`
    pieces (a partial last frame is dropped). When the generator ends or is closed, the pipe is
    closed and ffmpeg is waited for (killed first with kill=True: the caller may stop early)."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=bufsize)
    try:
        while True:
            buf = p.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            yield buf
    finally:
        p.stdout.close()
        if kill:
            p.kill()
        p.wait()


def stream_raw(video: str | Path, start: float, dur: float, vf: str, frame_bytes: int, *,
               threads: int = 2) -> Iterator[bytes]:
    """Yield the raw BGR24 frames of [start, start + dur) after the filter `vf` (no audio), each
    `frame_bytes` long, from a pipe (a partial last frame is dropped)."""
    cmd = window_argv(video, start, dur, log_flag="-v", threads=threads, no_audio=True, vf=vf)
    return pipe_frames(cmd, frame_bytes, bufsize=frame_bytes * 2)


def ffmpeg_argv(*args, log_flag: str, nostats: bool = False) -> list[str]:
    """`ffmpeg <log_flag> error [-nostats] -y <args>` (output files are overwritten)."""
    return ["ffmpeg", log_flag, "error", *(["-nostats"] if nostats else []), "-y", *map(str, args)]


def ffmpeg(*args) -> None:
    """Run `ffmpeg -loglevel error -y <args>` (an encode, a cut, a still); raise if it fails."""
    subprocess.run(ffmpeg_argv(*args, log_flag="-loglevel"), check=True)
