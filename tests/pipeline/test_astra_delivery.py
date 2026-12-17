"""astra.verify_delivery and clip_aspect: the expected image tokens follow the clip's real aspect.

A 16:10 recording used to get a false incomplete_delivery because the check assumed 16:9 frames
(more pixels, so more expected tokens). Zero credits: builds tiny clips with ffmpeg (lavfi) and a
synthetic codex event log. Skips the clip checks without ffmpeg/ffprobe.

Run: python3 tests/pipeline/test_astra_delivery.py
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import astra  # noqa: E402


def event_log(frames: int, input_tokens: int) -> str:
    """One final video_view page reporting `frames` frames, then the turn's token usage."""
    page = {"type": "item.completed", "item": {
        "type": "mcp_tool_call", "tool": "video_understanding_video_view", "status": "completed",
        "result": {"content": [{"type": "text", "text": json.dumps({"frame_count": frames, "next_cursor": None})}]}}}
    turn = {"type": "turn.completed", "usage": {"input_tokens": input_tokens}}
    return "\n".join(json.dumps(e) for e in (page, turn)) + "\npages=1"


VIEW = {"start": 0, "end": 60, "fps": 1, "res": 240, "modalities": ["frames"]}


def test_tokens_follow_aspect():
    # 60 frames at res 240: 16:9 expects 20000 + 0.85*60*127.4 = 26498 tokens, 16:10 25977.
    log = event_log(60, 26200)
    wide = astra.verify_delivery(log, VIEW, aspect=16 / 9)
    tall = astra.verify_delivery(log, VIEW, aspect=16 / 10)
    assert not wide["ok"] and abs(wide["min_input_tokens"] - 26498) <= 2, wide
    assert tall["ok"] and abs(tall["min_input_tokens"] - 25977) <= 2, tall
    assert tall["aspect"] == 1.6


def test_partial_still_fails():
    # Half the tokens a full delivery needs: incomplete whatever the aspect.
    log = event_log(60, 23000)
    assert not astra.verify_delivery(log, VIEW, aspect=16 / 10)["ok"]
    # Too few frames fetched fails even with plenty of tokens.
    assert not astra.verify_delivery(event_log(40, 40000), VIEW, aspect=16 / 10)["ok"]


def test_payload_follows_aspect():
    assert astra.payload_bytes(60, 1, 240, False, 16 / 10) < astra.payload_bytes(60, 1, 240, False)


def make_clip(path: Path, size: str, extra: list[str] = ()) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=5:duration=1",
                    *extra, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)


def test_clip_aspect():
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        print("skip test_clip_aspect: no ffmpeg/ffprobe")
        return
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        make_clip(t / "a.mp4", "320x200")                                  # 16:10
        make_clip(t / "b.mp4", "320x180")                                  # 16:9
        make_clip(t / "c.mp4", "240x180", ["-vf", "setsar=4/3"])           # 4:3 storage, 16:9 display
        assert abs(astra.clip_aspect(t / "a.mp4") - 1.6) < 1e-9
        assert abs(astra.clip_aspect(t / "b.mp4") - 16 / 9) < 1e-9
        assert abs(astra.clip_aspect(t / "c.mp4") - 16 / 9) < 1e-9
        assert astra.clip_aspect(t / "missing.mp4") == astra.DEFAULT_ASPECT


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    fails = 0
    for t in tests:
        try:
            t()
            print("ok", t.__name__)
        except AssertionError as e:
            fails += 1
            print(f"FAIL {t.__name__}: {e}")
    print("all passed" if not fails else f"{fails} failed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
