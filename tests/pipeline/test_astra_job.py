"""The shared Astra run loop (pipeline/astra_job.py) with each job's configuration: exit codes,
stop rules and the exact progress lines, with the paid call stubbed (zero credits, no files).

The messages are pinned because they are what the user and STATUS.md see; each job's wording
and rules were kept as they were when the loops were merged into one.

Run: .venv/bin/python tests/pipeline/test_astra_job.py
"""
import contextlib
import io
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import astra  # noqa: E402
import astra_adjudicate as D  # noqa: E402
import astra_annotate as A  # noqa: E402
import astra_clips as K  # noqa: E402
import astra_endings as E  # noqa: E402


class Index:
    def refresh(self):
        pass


def ok(n=3):
    return {"status": "ok", "cached": False, "usage": {"input_tokens": 12345, "output_tokens": 678},
            "answer": {"rallies": [{}] * n, "endings": [{}] * n, "notes": "N" * 200, "frames_complete": True}}


BAD = {"status": "incomplete_delivery", "usage": {"input_tokens": 1, "output_tokens": 1}, "answer": {"x": 1},
       "delivery": {"frames": 5, "expected_frames": 10}}
NOTES = "N" * 160


def drive(job, outcomes, items=None, **kw):
    """Run `job` over items whose call returns (or raises) the given outcomes; -> (rc, lines)."""
    items = items or [{"id": f"x{i + 1}", "endings": [{}] * 3} for i in range(len(outcomes))]
    it = iter(outcomes)

    def call(item, dry_run):
        o = next(it)
        if isinstance(o, BaseException):
            raise o
        return o
    job.call = call
    lines = []
    if getattr(job, "_log_to", None) is None:
        job.log = lines.append
        return job.run(items, **kw), lines
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = job.run(items, **kw)
    return rc, out.getvalue().splitlines()


def chunk_job():
    return A.ChunkJob(SimpleNamespace(log=None, index=Index()), "v3")


def endings_job():
    return E.EndingsJob(SimpleNamespace(log=None, index=Index()), "v2")


def test_chunks():
    rc, ls = drive(chunk_job(), [ok(), BAD, ok(2)])
    assert rc == 0 and ls == [
        f"x1 v3 ok: 3 rallies, in 12,345 / out 678 | {NOTES}",
        "x2 v3 INCOMPLETE_DELIVERY (1 in a row): 5/10 frames; cached, re-asked at most once on a later run",
        f"x3 v3 ok: 2 rallies, in 12,345 / out 678 | {NOTES}"], ls
    rc, ls = drive(chunk_job(), [BAD, BAD, ok()])
    assert rc == 4 and ls[1].startswith("x2 v3 INCOMPLETE_DELIVERY (2 in a row)") and \
        ls[2] == "STOPPED: 2 unusable answers in a row." and len(ls) == 3, ls
    rc, ls = drive(chunk_job(), [RuntimeError("boom"), RuntimeError("bang")])
    assert rc == 4 and ls == ["x1 FAILED (1 in a row): 'boom'", "x2 FAILED (2 in a row): 'bang'",
                              "STOPPED: 2 failures in a row (auth, codex upgrade, schema?). "
                              "Fix the cause before running again."], ls
    rc, ls = drive(chunk_job(), [RuntimeError("boom"), BAD])       # one counter for both kinds
    assert rc == 4 and ls[-1] == "STOPPED: 2 unusable answers in a row.", ls
    rc, ls = drive(chunk_job(), [ok(), astra.AstraQuotaError("x" * 300)])
    assert rc == 3 and ls[-1] == (f"STOPPED at x2: credits/rate limit ({'x' * 200!r}). "
                                  "Resume with `pipeline/astra_annotate.py run` after the refresh."), ls
    rc, ls = drive(chunk_job(), [astra.AstraRefused("locked")])
    assert rc == 4 and ls == ["STOPPED at x1: locked"], ls
    # a fresh answer is judged on its status alone (frames_complete waits for the next run)
    r = ok()
    r["answer"]["frames_complete"] = False
    assert drive(chunk_job(), [r])[0] == 0


def test_endings():
    rc, ls = drive(endings_job(), [ok(), BAD, ok()])
    assert rc == 0 and ls == [
        f"x1 ok: 3/3 endings, in 12,345 / out 678 | {NOTES}",
        f"x2 incomplete_delivery (1 in a row): delivery {BAD['delivery']}",
        f"x3 ok: 3/3 endings, in 12,345 / out 678 | {NOTES}"], ls
    r = ok()
    r["answer"]["frames_complete"] = False                         # unusable for endings
    rc, ls = drive(endings_job(), [r, BAD])
    assert rc == 4 and ls[-1] == "STOPPED: 2 unusable answers in a row.", ls
    rc, ls = drive(endings_job(), [ValueError("a"), ValueError("b")])
    assert rc == 4 and ls[-1] == "STOPPED: 2 failures in a row; fix the cause before running again.", ls
    rc, ls = drive(endings_job(), [astra.AstraQuotaError("q")])
    assert rc == 3 and ls == ["STOPPED at x1: credits/rate limit ('q'). Resume with "
                              "`pipeline/astra_endings.py run` after the refresh."], ls
    rc, ls = drive(endings_job(), [{"key": "k", "dry_run": True}] * 2, dry_run=True)
    assert rc == 0 and ls == [], ls
    items = [{"id": "x1", "endings": []}, {"id": "x2", "endings": [{}] * 3}]
    rc, ls = drive(endings_job(), [ok()], items=items, skip=lambda b: b["id"] == "x1")
    assert rc == 0 and ls == [f"x2 ok: 3/3 endings, in 12,345 / out 678 | {NOTES}"], ls
    # a broken clip ends the run (the CLI exits with its message), it is not one failure
    try:
        drive(endings_job(), [K.ClipError("e01: clip has 3 frames, plan says 4")])
        raise AssertionError("ClipError swallowed")
    except K.ClipError:
        pass


def test_adjudication():
    for n, flush in ((1, False), (2, True)):
        job = D.AdjudicationJob(SimpleNamespace(index=Index()), D.ROUNDS[n])
        job._log_to = "stdout"
        assert job.rnd.flush is flush
        r = ok()
        r["answer"]["notes"] = "M" * 200
        rc, ls = drive(job, [r, {**BAD, "answer": None}])            # any answer is just reported
        assert rc == 0 and ls == [f"x1 ok 12345 {'M' * 150}", "x2 incomplete_delivery 1 "], ls
        rc, ls = drive(job, [astra.AstraQuotaError("y" * 300)])
        assert rc == 3 and ls == [f"STOPPED: credits/rate limit {'y' * 200}"], ls
        rc, ls = drive(job, [astra.AstraRefused("held")])
        assert rc == 4 and ls == ["STOPPED: held"], ls
        rc, ls = drive(job, [{"key": "k", "dry_run": True}], dry_run=True)
        assert rc == 0 and ls == [], ls
        try:                                                        # other errors propagate
            drive(job, [RuntimeError("ffmpeg")])
            raise AssertionError("error swallowed")
        except RuntimeError as e:
            assert str(e) == "ffmpeg"


def test_layout_and_pack():
    segs = [{"frames": 10}, {"frames": 7}, {"frames": 3}]
    t = K.layout(segs, 4.0)
    assert [e["clip_t0"] for e in segs] == [0.0, 2.75, 4.75] and t == 5.5
    sizes = [100, 60, 50, 40, 30]
    assert K.greedy(sizes, 178) == [[0, 1], [2, 3, 4]]
    assert K.pack(sizes, list("abcde")) == [["a", "b"], ["c", "d", "e"]]
    sizes = [50, 50, 50, 50, 10]                 # greedy at 178: 3 + 2 (a 61-frame tail batch)
    assert K.greedy(sizes, 178) == [[0, 1, 2], [3, 4]]
    assert K.pack(sizes, list("abcde")) == [["a", "b"], ["c", "d", "e"]]     # balanced: 101 + 112


def test_end_types():
    """HITTER_WINS is the one end_type list in code: it covers the schema's enum (minus let/unclear)."""
    import json
    schema = json.loads((ROOT / "pipeline/prompts/endings_schema_v2.json").read_text())
    found = []

    def walk(o):
        if isinstance(o, dict):
            found.extend(o["end_type"]["enum"] for k in o if k == "end_type")
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(schema)
    assert found and set(E.HITTER_WINS) == set(found[0]) - {"let", "unclear"}, found
    # the two readings of each end type (pipeline/end_types.py), as they were before they were joined
    assert E.HITTER_WINS == {"winner_bounce_in_then_unreturned": True, "double_bounce_missed": True,
                             "out_before_bounce_back": False, "out_side_left": False, "out_side_right": False,
                             "net": False, "double_fault": False, "forced_error": False, "unforced_error": False}
    from fusion.inputs import ENDING_HOW
    assert ENDING_HOW == {"winner_bounce_in_then_unreturned": "winner", "double_bounce_missed": "winner",
                          "out_before_bounce_back": "out_back", "out_side_left": "out_left",
                          "out_side_right": "out_right", "net": "net", "double_fault": "double_fault",
                          "forced_error": "forced_error", "unforced_error": "unforced_error"}


def main() -> int:
    test_end_types()
    test_chunks()
    test_endings()
    test_adjudication()
    test_layout_and_pack()
    print("ok: test_astra_job")
    return 0


if __name__ == "__main__":
    sys.exit(main())
