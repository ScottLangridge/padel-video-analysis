"""pipeline/progress.py (the stage progress files) and the one-pass proxy encode that reports through it.

  * ffmpeg -progress lines -> seconds encoded
  * report(): throttled, the final value always written, read() round trip
  * make_proxies on a 3 s synthetic clip (temp match): one ffmpeg pass, all three proxies with the
    PROXY_ARGS stream parameters, a final progress record of total/total; no .part files left

Run: python3 tests/pipeline/test_progress.py   (standard library + ffmpeg)
"""
import os
import shutil
import subprocess

from _lib import ROOT, TEMP_PREFIX, Checks, skip_part  # also puts pipeline/ on sys.path
import artefacts  # noqa: E402
import config as C  # noqa: E402
import media  # noqa: E402
import progress  # noqa: E402
from orchestrator import local_stages  # noqa: E402

check = Checks()


def test_parse():
    check(progress.ffmpeg_out_time("out_time_us=1500000\n") == 1.5, "out_time_us")
    check(progress.ffmpeg_out_time("out_time_ms=2000000") == 2.0, "out_time_ms is microseconds too")
    check(progress.ffmpeg_out_time("out_time_us=N/A") is None, "N/A")
    check(progress.ffmpeg_out_time("out_time=00:00:01.500000") is None, "other keys ignored")
    check(progress.ffmpeg_out_time("progress=end") is None, "end marker ignored")
    check(progress.ffmpeg_out_time("out_time_us=-5") == 0.0, "negative start clamps to 0")


def test_report():
    m = f"{TEMP_PREFIX}progress-{os.getpid()}"
    try:
        progress.report(m, "ball", 1, 10, "rallies")
        check(progress.read(m, "ball")["done"] == 1, "first report written")
        progress.report(m, "ball", 2, 10, "rallies")
        check(progress.read(m, "ball")["done"] == 1, "throttled within MIN_INTERVAL_S")
        progress.report(m, "ball", 10, 10, "rallies")
        r = progress.read(m, "ball")
        check(r["done"] == 10 and r["total"] == 10 and r["unit"] == "rallies" and r["stage"] == "ball", r)
        check(progress.read(m, "players") is None, "no file: None")
    finally:
        shutil.rmtree(artefacts.work_dir(m), ignore_errors=True)


def test_one_pass_proxies():
    if shutil.which("ffmpeg") is None:
        skip_part("one-pass proxies: no ffmpeg")
        return
    m = f"{TEMP_PREFIX}proxy-{os.getpid()}"
    d, w = ROOT / "data" / m, artefacts.work_dir(m)
    try:
        w.mkdir(parents=True)
        d.mkdir(parents=True)
        src = w / "src.mp4"
        subprocess.run(media.ffmpeg_argv("-f", "lavfi", "-i", "testsrc=size=640x480:rate=50:duration=3",
                                         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=8000:duration=3",
                                         "-c:v", "libx264", "-pix_fmt", "yuvj420p", "-c:a", "aac", "-shortest", src,
                                         log_flag="-v"), check=True)
        px = f"work/{m}/proxy"
        C.save(m, {"match_id": m, "video": {"source": {"path": f"work/{m}/src.mp4"},
                                            "proxy": {"path": f"{px}/match_720p25.mp4"},
                                            "proxy_360": {"path": f"{px}/match_360p10.mp4"}},
                   "audio": {"path": f"{px}/audio_16k.wav"}})
        calls = []
        real_popen = subprocess.Popen
        local_stages.subprocess.Popen = lambda cmd, **kw: calls.append(cmd) or real_popen(cmd, **kw)
        try:
            rc = local_stages.make_proxies(m)
        finally:
            local_stages.subprocess.Popen = real_popen
        check(rc == 0, f"make_proxies rc {rc}")
        encodes = [c for c in calls if c[0] == "ffmpeg"]
        check(len(encodes) == 1 and encodes[0].count("-i") == 1, f"one ffmpeg pass: {encodes}")
        md = C.media(m)
        want = {"p360": ("h264", 360, "10/1"), "p720": ("h264", 720, "25/1")}
        for k, (codec, h, rate) in want.items():
            s = media.probe_json(md[k], "stream=codec_name,height,r_frame_rate,pix_fmt", select_streams="v:0")["streams"][0]
            check((s["codec_name"], s["height"], s["r_frame_rate"], s["pix_fmt"]) == (codec, h, rate, "yuv420p"), (k, s))
        a = media.probe_json(md["audio"], "stream=codec_name,sample_rate,channels")["streams"][0]
        check((a["codec_name"], a["sample_rate"], a["channels"]) == ("pcm_s16le", "16000", 1), a)
        check(not list((w / "proxy").glob("*.part*")), "no temp files left")
        r = progress.read(m, "proxy")
        check(r and r["unit"] == "s" and r["done"] == r["total"] and 2.9 <= r["total"] <= 3.1, r)
        check(local_stages.make_proxies(m) == 0, "all present: nothing to do")
    finally:
        shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(w, ignore_errors=True)
        C.load.cache_clear()


if __name__ == "__main__":
    for t in (test_parse, test_report, test_one_pass_proxies):
        t()
    print("test_progress:", "FAILED" if check.fails else "ok")
    raise SystemExit(1 if check.fails else 0)
