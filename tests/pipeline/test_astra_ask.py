"""astra.ask end to end with a fake `codex` (zero credits): the paid path, the cache and the
pay-safety rules, on a temporary match directory.

Pinned on synthetic input: the cache-key recipe (a changed key re-pays every cached answer; the
flag string and exec script it hashes are frozen), the codex command line, the files a paid call
writes and their format, cache hits (incl. the legacy key, a result rebuilt from answer.json with
its delivery check, and the tag file re-pointed on a hit), malformed and incomplete answers being
cached, quota attempts not counting, and the MAX_ATTEMPTS refusal.

Run: python3 tests/pipeline/test_astra_ask.py
"""
import contextlib
import hashlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from _lib import ROOT  # also puts pipeline/ on sys.path
import astra  # noqa: E402

# The exact invocation flags (what codex is given).
FLAGS = ["-c", "skills.include_instructions=false", "-c", "include_permissions_instructions=false",
         "-c", "include_environment_context=false",
         "--disable", "code_mode_host_output_truncation", "-c", "tool_output_token_limit=200000",
         "--sandbox", "read-only", "--skip-git-repo-check", "--json"]
# The flag string hashed into every cache key: FROZEN at the flags the cached answers were made
# with, incl. the local-video flag that is no longer passed. Changing it re-pays every answer.
KEY_FLAGS = ("-c skills.include_instructions=false -c include_permissions_instructions=false "
             "-c include_environment_context=false -c mcp_servers.local-video.enabled=false "
             "--disable code_mode_host_output_truncation -c tool_output_token_limit=200000 "
             "--sandbox read-only --skip-git-repo-check --json")
# sha256[:16] of the exec-script prompt hashed into every key (for VIEW below): pins _JS/_prompt.
PROMPT_SHA = "188623dc23484eb6"
RESULT_KEYS = ["status", "delivery", "requests", "key", "tag", "purpose", "offset_s", "clip", "source",
               "view", "effort", "usage", "answer", "answer_raw", "meta", "created", "cached"]
SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}}
VIEW = {"start": 0.0, "end": 10, "fps": 1, "res": 240, "modalities": ["frames"]}


def sha(*parts: bytes) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(hashlib.sha256(p).digest())
    return h.hexdigest()[:16]


def expected_keys(clip: Path, task: str, effort="low", view=VIEW) -> tuple[str, str]:
    """The key recipe, written out independently of astra.py: (key, legacy_key)."""
    parts = [clip.read_bytes(), task.encode(), json.dumps(SCHEMA, sort_keys=True).encode(),
             json.dumps(view, sort_keys=True).encode(),
             f"gpt-6.3-astra|{effort}|{KEY_FLAGS}".encode(),
             astra._prompt("<CLIP>", "", view).encode()]
    return sha(*parts, f"source={clip.name}".encode()), sha(*parts)   # source: relative to ROOT


def event_log(frames: int, tokens: int) -> str:
    page = {"type": "item.completed", "item": {
        "type": "mcp_tool_call", "tool": "video_understanding_video_view", "status": "completed",
        "result": {"content": [{"type": "text", "text": json.dumps({"frame_count": frames, "next_cursor": None})}]}}}
    turn = {"type": "turn.completed", "usage": {"input_tokens": tokens, "cached_input_tokens": 0,
                                                "output_tokens": 50, "reasoning_output_tokens": 10}}
    return "\n".join(json.dumps(e) for e in (page, turn)) + "\npages=1"


class FakeCodex:
    """subprocess.run stand-in: ffprobe fails (default aspect); codex writes `answer` to its cwd."""

    def __init__(self):
        self.calls, self.answer, self.rc, self.stderr, self.tokens = [], '{"n": 3}', 0, "", 40000

    def __call__(self, cmd, cwd=None, **kw):
        if cmd[0] == "ffprobe":
            raise OSError("no ffprobe in this test")
        assert cmd[0] == "codex", cmd
        self.calls.append(cmd)
        if self.rc == 0:
            (Path(cwd) / "answer.json").write_text(self.answer)
        return subprocess.CompletedProcess(cmd, self.rc, event_log(10, self.tokens), self.stderr)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp).resolve()
        (t / "meta").mkdir()
        ledger = t / "meta/ASTRA_USAGE.md"
        ledger.write_text("")
        clip = t / "clip.mp4"
        clip.write_bytes(b"not really a video")
        fake = FakeCodex()
        saved = astra.ROOT, astra.LEDGER, astra.subprocess.run
        astra.ROOT, astra.LEDGER, astra.subprocess.run = t, ledger, fake
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                run(t, clip, fake, ledger)
        finally:
            astra.ROOT, astra.LEDGER, astra.subprocess.run = saved
    print("ok: test_astra_ask")
    return 0


def ask(clip, task="count", **kw):
    return astra.ask("m", task, SCHEMA, start=0.0, dur=10, fps=1, res=240, clip=clip, payload_est=1.0, **kw)


def run(t: Path, clip: Path, fake: FakeCodex, ledger: Path) -> None:
    base = t / "work/m/astra"
    # 0. the frozen key material: flags and exec script
    assert astra.KEY_FLAGS == KEY_FLAGS
    assert hashlib.sha256(astra._prompt("<CLIP>", "", VIEW).encode()).hexdigest()[:16] == PROMPT_SHA
    assert "local-video" not in " ".join(astra.CODEX_FLAGS)
    key, legacy = expected_keys(clip, "count")
    # 1. a paid call: the key recipe, the command line, every file it writes
    r = ask(clip, tag="t1", purpose="p1", meta={"chunk": "c01"})
    assert r["key"] == key, (r["key"], key)
    assert len(fake.calls) == 1
    cmd = fake.calls[0]
    assert cmd[:-1] == ["codex", "exec", "-m", "gpt-6.3-astra", "-c", "model_reasoning_effort=low", *FLAGS,
                        "--ephemeral", "--output-schema", "schema.json", "-o", "answer.json"], cmd
    assert "TASK:\ncount\n" in cmd[-1] and '"path": ' not in cmd[-1] and "clip.mp4" in cmd[-1]
    assert r["status"] == "ok" and r["answer"] == {"n": 3} and r["cached"] is False
    assert list(r) == RESULT_KEYS, list(r)
    cdir = base / "cache" / key
    assert sorted(p.name for p in cdir.iterdir()) == ["answer.json", "attempts.json", "events.jsonl",
                                                       "result.json", "stderr.txt"]
    txt = (cdir / "result.json").read_text()
    assert txt == json.dumps(json.loads(txt), indent=1) and json.loads(txt) == r
    assert (base / "t1.json").read_text() == txt
    assert (cdir / "answer.json").read_text() == '{"n": 3}'
    att = json.loads((cdir / "attempts.json").read_text())
    assert (cdir / "attempts.json").read_text() == json.dumps(att, indent=1)
    assert [a["status"] for a in att] == ["ok"] and att[0]["input_tokens"] == 40000 and list(att[0]) == ["at", "status", "input_tokens"]
    assert r["source"] == "clip.mp4" and r["clip"] == "clip.mp4" and r["meta"] == {"chunk": "c01"}
    rows = ledger.read_text().splitlines()
    assert len(rows) == 1 and rows[0].startswith("| ") and "| p1 | 10s @ 0s, view 0-10s, res 240, fps 1, frames |" in rows[0], rows
    assert "in 40,000 (cached 0) / out 50 (reasoning 10) | ok (verdict: see ASTRA.md) |" in rows[0], rows
    # 2. cached: no call, the same answer
    r2 = ask(clip, tag="t1", purpose="p1")
    assert len(fake.calls) == 1 and r2["cached"] is True and r2["answer"] == {"n": 3} and r2["key"] == key
    # 2b. a cache hit re-points the tag file at the answer when it is missing or holds another key
    #     (a re-plan's call with the same tag overwrote it, A-4); never in a dry run
    tagf = base / "t1.json"
    tagf.unlink()
    ask(clip, tag="t1", dry_run=True)
    assert not tagf.exists()
    ask(clip, tag="t1")
    assert tagf.read_text() == txt and len(fake.calls) == 1
    tagf.write_text(json.dumps({"key": "0123456789abcdef", "answer": {"n": 99}}))
    ask(clip, tag="t1")
    assert tagf.read_text() == txt
    tagf.write_text(json.dumps({"key": key, "note": "same key: left alone"}))
    ask(clip, tag="t1")
    assert json.loads(tagf.read_text()) == {"key": key, "note": "same key: left alone"}
    tagf.write_text(txt)
    # 3. dry run of a new question: the key, no call
    d = ask(clip, task="other", dry_run=True)
    assert d == {"key": expected_keys(clip, "other")[0], "dry_run": True} and len(fake.calls) == 1
    # 4. the legacy key (made before the source path was hashed) is a cache hit too
    (base / "cache" / expected_keys(clip, "legacy q")[1]).mkdir(parents=True)
    (base / "cache" / expected_keys(clip, "legacy q")[1] / "result.json").write_text(json.dumps({"answer": {"n": 1}}))
    r4 = ask(clip, task="legacy q")
    assert r4 == {"answer": {"n": 1}, "status": "ok", "cached": True} and len(fake.calls) == 1
    # 5. answer.json without result.json (died between the two writes): rebuilt, not re-paid,
    #    with the delivery check run on the cached event log (A-11)
    def rebuild(task, events):
        k = expected_keys(clip, task)[0]
        (base / "cache" / k).mkdir(parents=True)
        (base / "cache" / k / "answer.json").write_text('{"n": 5}')
        if events is not None:
            (base / "cache" / k / "events.jsonl").write_text(events)
        r = ask(clip, task=task)
        assert r["rebuilt"] and r["cached"] and r["answer"] == {"n": 5} and r["key"] == k, r
        return r
    r5 = rebuild("rebuild", event_log(10, 40000))
    assert r5["status"] == "ok" and r5["delivery"]["ok"] and r5["usage"]["input_tokens"] == 40000
    r5 = rebuild("rebuild partial", event_log(10, 20500))       # too few input tokens: partial
    assert r5["status"] == "incomplete_delivery" and not r5["delivery"]["ok"]
    r5 = rebuild("rebuild no log", None)                        # cannot be verified
    assert r5["status"] == "incomplete_delivery" and r5["delivery"] == {"ok": False, "unverified": True}
    assert len(fake.calls) == 1
    # 6. malformed and incomplete answers are cached as such, never re-asked by ask()
    fake.answer = "no json here"
    r6 = ask(clip, task="malformed")
    assert r6["status"] == "malformed" and r6["answer"] is None and r6["answer_raw"] == "no json here"
    assert ask(clip, task="malformed")["cached"] and len(fake.calls) == 2
    fake.answer, fake.tokens = '{"n": 7}', 20500
    r7 = ask(clip, task="partial")
    assert r7["status"] == "incomplete_delivery" and not r7["delivery"]["ok"], r7["delivery"]
    assert "INCOMPLETE_DELIVERY: 10/10 frames, 1 pages, final page True (cached, not re-asked)" in ledger.read_text()
    fake.tokens = 40000
    # 7. quota errors raise AstraQuotaError and do not use up the key's attempts
    fake.rc, fake.stderr = 1, "Error: usage limit reached (429)"
    for _ in range(3):
        try:
            ask(clip, task="quota")
            raise AssertionError("no quota error")
        except astra.AstraQuotaError:
            pass
    kq = expected_keys(clip, "quota")[0]
    assert [a["status"] for a in json.loads((base / "cache" / kq / "attempts.json").read_text())] == ["quota"] * 3
    assert not (base / "cache" / kq / "answer.json").exists()
    # 8. other failures: MAX_ATTEMPTS paid attempts, then AstraRefused without a call
    fake.stderr = "boom"
    for _ in range(astra.MAX_ATTEMPTS):
        try:
            ask(clip, task="fails")
            raise AssertionError("no failure")
        except RuntimeError as e:
            assert not isinstance(e, astra.AstraQuotaError) and "codex exec failed rc=1" in str(e)
    n = len(fake.calls)
    try:
        ask(clip, task="fails")
        raise AssertionError("not refused")
    except astra.AstraRefused as e:
        assert "already failed 2 paid attempts" in str(e)
    assert len(fake.calls) == n
    kf = expected_keys(clip, "fails")[0]
    assert [a["status"] for a in json.loads((base / "cache" / kf / "attempts.json").read_text())] == ["failed rc=1"] * 2
    # 9. a sweep over the exec output cap is refused before anything else
    try:
        astra.ask("m", "big", SCHEMA, start=0.0, dur=10, fps=1, res=240, clip=clip, payload_est=61e6)
        raise AssertionError("cap not enforced")
    except ValueError as e:
        assert "exceeds the exec output cap" in str(e)


if __name__ == "__main__":
    sys.exit(main())
