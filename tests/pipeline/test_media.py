"""pipeline/media.py: every caller keeps the exact ffmpeg / ffprobe command line it used before the
helper existed (the flags differ between callers; frames must stay byte-identical). The expected
argv lists are the literal commands of the original call sites. No video needed: subprocess is
replaced by a recorder.

Run: .venv/bin/python tests/pipeline/test_media.py
"""
import io
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import media  # noqa: E402

V = "/v/source.mp4"
W, H = 8, 6
CALLS = []
CHECK = []      # subprocess.run's check= per call


def fake_run(cmd, **kw):
    CALLS.append(cmd)
    CHECK.append(kw.get("check", False))
    if cmd[0] == "ffprobe":
        out = "8,6" if "stream=width,height" in cmd else "5354.04\n"
        return SimpleNamespace(stdout=out, returncode=0)
    n = 1 if "-frames:v" in cmd else 2          # one grabbed frame, or a 2-frame window
    return SimpleNamespace(stdout=bytes(W * H * 3 * n), returncode=0)


class FakePopen:
    def __init__(self, cmd, stdout=None, bufsize=0):
        CALLS.append(cmd)
        self.bufsize = bufsize
        self.stdout = io.BytesIO(bytes(W * H * 3 * 3 + 5))   # 3 frames and a partial one

    def wait(self):
        return 0


def last(fn, *a, **kw):
    CALLS.clear()
    CHECK.clear()
    out = fn(*a, **kw)
    if hasattr(out, "__next__"):
        out = list(out)
    return CALLS[:], out


def setup():
    subprocess.run = fake_run
    subprocess.Popen = FakePopen


def test_probe_duration():
    calls, d = last(media.probe_duration, V)        # players.py video_duration
    assert calls == [["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                      "default=nw=1:nk=1", V]] and d == 5354.04
    calls, _ = last(media.probe_duration, V, of="csv=p=0")    # calibrate.py video_duration
    assert calls == [["ffprobe", "-v", "error", "-show_entries", "format=duration",
                      "-of", "csv=p=0", V]]


def test_calibrate_grab_frame():
    import calibrate
    calls, img = last(calibrate.grab_frame, V, 12.3456)
    assert calls == [["ffmpeg", "-loglevel", "error", "-ss", "12.346", "-i", V,
                      "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                     ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                      "stream=width,height", "-of", "csv=p=0", V]], calls
    assert img.shape == (H, W, 3)


def test_players_grabs():
    calls, _ = last(media.grab_frame_raw, V, 31.0049, ss_fmt=".2f", vf="crop=8:4:0:2")   # players background
    assert calls == [["ffmpeg", "-v", "error", "-ss", "31.00", "-i", V, "-frames:v", "1",
                      "-vf", "crop=8:4:0:2", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]], calls
    from player_tracking import check
    calls, img = last(check.grab, Path(V), 1500.0, (W, H))
    assert calls == [["ffmpeg", "-v", "error", "-ss", "1500.000", "-i", V, "-frames:v", "1",
                      "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]], calls
    assert img.shape == (H, W, 3) and img.flags.writeable


def test_players_frames():
    from player_tracking import detect
    calls, out = last(detect.frames, Path(V), 600.0, 3.0, (W, H + 2), 2)
    assert calls == [["ffmpeg", "-v", "error", "-threads", "2", "-ss", "600.000", "-i", V,
                      "-t", "3.000", "-an", "-vf", f"fps=5,crop={W}:{H}:0:2",
                      "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]], calls
    assert [t for t, _ in out] == [600.0, 600.2, 600.4] and out[0][1].shape == (H, W, 3)


def test_shots_window():
    calls, raw = last(media.read_window_raw, V, 99.98, 0.68)      # shots.py sheet (check) and pose (no check)
    assert calls == [["ffmpeg", "-nostdin", "-v", "error", "-ss", "99.980", "-i", V, "-t", "0.680",
                      "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]], calls
    assert np.frombuffer(raw, np.uint8).size == W * H * 3 * 2 and CHECK == [True]
    last(media.read_window_raw, V, 99.98, 0.68, check=False)
    assert CHECK == [False]


if __name__ == "__main__":
    setup()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
