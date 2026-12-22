"""The unattended worker (pipeline/worker.py, pipeline/jobs/) and the stored Astra approval
(orchestrator/astra_approval.py). Synthetic fixtures only: a temp match, a temp queue folder, a fake
run.py, notifications off; nothing runs a stage and nothing calls codex or the network.

  * requests: submit / validate / pending (temp files ignored) / finish
  * outcome: every exit code of a phase -> state (quota, approval, calibration, login, lock, failure)
  * gate: confirmations and approval before Astra; astra: false ends after the free stages
  * approval: no file -> refused; budget minus paid answers since; confirm_stage never asks
  * notify: message text, when a message is due (no repeats), ntfy.yml parsing, disabled sender
  * eta: progress-based and rate-based ETA, rates recorded from a run record
  * the worker end to end with a fake run.py: run -> needs you -> confirm, approve -> Astra ->
    waiting for credits -> done; login expired -> needs you; cancel; restart recovery

Run: python3 tests/pipeline/test_worker.py   (standard library only)
"""
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ["PADEL_NOTIFY"] = "0"
QUEUE_TMP = tempfile.mkdtemp(prefix="padel-queue-")
os.environ["PADEL_QUEUE_DIR"] = QUEUE_TMP

from _lib import ROOT, TEMP_PREFIX, Checks  # noqa: E402  (also puts pipeline/ on sys.path)
import artefacts  # noqa: E402
import config as C  # noqa: E402
import progress  # noqa: E402
from jobs import contract as K, eta, notify, outcome, requests, state  # noqa: E402
from jobs.runner import Worker  # noqa: E402
from orchestrator import astra_approval, astra_cost  # noqa: E402

check = Checks()
PREFIX = f"{TEMP_PREFIX}worker-{os.getpid()}-"

FAKE_RUN = '''import json, os, sys
args = sys.argv[1:]
mode = "new" if args[0] == "new" else "propose" if args[0] == "propose" else "stage" if "--stage" in args else "no_astra" if "--no-astra" in args else "astra"
sc = json.load(open(os.environ["FAKE_SCENARIO"]))
print("fake run.py", " ".join(args))
print("calib gate", os.environ.get("PADEL_CALIB_GATE"))
print(sc.get(mode + "_out", ""))
if sc.get(mode + "_failed_stage"):         # the run record run.py writes (orchestrator/run_record.py)
    m = args[args.index("--match") + 1]
    os.makedirs(f"work/{m}/progress", exist_ok=True)
    json.dump({"pid": os.getpid(), "failed_stage": sc[mode + "_failed_stage"], "rc": sc.get(mode, 0)},
              open(f"work/{m}/progress/_run.json", "w"))
if mode == "propose" and not sc.get(mode):    # the AI pass writes a proposal (calib_ai.py)
    open(sc["points"], "w").write(json.dumps({"image_size": [1920, 1080], "points": {"far_T": [1, 2]},
                                              "status": "proposed", "ai": {"score": {"ok": False, "why": "far"}}}))
sys.exit(sc.get(mode, 0))
'''


def temp_match(name: str) -> str:
    m = PREFIX + name
    (ROOT / "data" / m).mkdir(parents=True, exist_ok=True)
    C.save(m, {"match_id": m, "video": {"source": {"path": "nowhere.mp4", "duration": 5400.0}}})
    return m


def cleanup(m: str) -> None:
    shutil.rmtree(ROOT / "data" / m, ignore_errors=True)
    shutil.rmtree(artefacts.work_dir(m), ignore_errors=True)
    C.load.cache_clear()


def test_requests():
    p = requests.submit("run", match=PREFIX + "x", by="test")
    (K.requests_dir() / ".half.json.tmp").write_text("{")      # a temp file of an atomic write
    got = requests.pending()
    check([q for q, _ in got] == [p] and got[0][1]["kind"] == "run", got)
    for bad in ({"kind": "nope"}, {"kind": "run"}, {"kind": "confirm", "match": "m", "items": ["x"]},
                {"kind": "approve", "match": "m", "calls": -1}, {"kind": "run", "match": "m", "astra": "yes"},
                {"kind": "new", "video": "v.mp4", "match_id": 7}, {"kind": "new", "video": ["v"]},
                {"kind": "run", "match": "../etc"}, {"kind": "run", "match": 3}, {"kind": "approve", "match": "m", "calls": True},
                {"kind": "confirm", "match": "m", "items": [["players"]]}, {"kind": "retry", "match": "m", "stage": 1},
                {"kind": "new", "video": "v.mp4", "title": {"t": 1}}):
        check(requests.validate(bad), f"invalid: {bad}")
    check(requests.validate({"kind": "confirm", "match": "m", "items": ["players"]}) is None, "valid confirm")
    try:
        requests.submit("new")
        check(False, "submit refuses an invalid request")
    except ValueError:
        pass
    requests.finish(p, got[0][1], None)
    check(not p.exists() and json.loads(K.request_log().read_text().splitlines()[-1])["ok"], "finished and logged")
    (K.requests_dir() / ".half.json.tmp").unlink()


def test_outcome():
    job = {"match": "m", "log": "work/m/logs/x.log"}
    now = dt.datetime(2026, 12, 22, 10, 0, 0)
    d = outcome.after_phase(job, K.PHASE_LOCAL, 0, None, "")
    check((d.state, d.phase) == (K.QUEUED, K.PHASE_GATE), d)
    d = outcome.after_phase(job, K.PHASE_ASTRA, 0, None, "")
    check((d.state, d.phase) == (K.DONE, K.PHASE_END), d)
    d = outcome.after_phase(job, K.PHASE_ASTRA, 3, {"failed_stage": "astra_annotate"}, "STOPPED", now=now)
    check(d.state == K.WAITING_CREDITS and d.extra["wait_until"] == "2026-12-22T15:00:00", d)
    d = outcome.after_phase(job, K.PHASE_ASTRA, astra_approval.NEEDS_APPROVAL, {"failed_stage": "astra_endings"}, "",
                            estimate={"calls": 7, "input_tokens": 1})
    check(d.state == K.NEEDS_YOU and d.phase == K.PHASE_GATE and d.needs[0]["estimate"]["calls"] == 7, d)
    # calibration: no reuse -> the AI pass -> a person checks its proposal (or places points when it failed)
    prop = {"ok": True, "why": "all checks passed", "rms_px": 1.2, "points": 10}
    d = outcome.after_phase(job, K.PHASE_NEW, 0, None, "", calib="ready")
    check((d.state, d.phase) == (K.QUEUED, K.PHASE_LOCAL), "same camera reused: no human step")
    d = outcome.after_phase(job, K.PHASE_NEW, 0, None, "", calib="none")
    check((d.state, d.phase) == (K.QUEUED, K.PHASE_CALIB), d)
    d = outcome.after_phase(job, K.PHASE_CALIB, 0, None, "", calib="proposed", proposal=prop)
    check((d.state, d.phase) == (K.NEEDS_YOU, K.PHASE_LOCAL) and d.needs[0]["proposal"] == prop
          and d.needs[0]["text"] == K.CALIBRATION_PROPOSED_TEXT, d)
    d = outcome.after_phase(job, K.PHASE_CALIB, 2, None, "x\ncalib_ai: claude timed out after 300 s", calib="none")
    check(d.state == K.NEEDS_YOU and d.needs[0]["id"] == "calibration" and "timed out" in d.needs[0]["error"], d)
    d = outcome.after_phase(job, K.PHASE_LOCAL, 2, {"failed_stage": "calibrate"}, "", calib="none")
    check((d.state, d.phase) == (K.QUEUED, K.PHASE_CALIB), d)
    d = outcome.after_phase(job, K.PHASE_LOCAL, 2, {"failed_stage": "calibrate"}, "", calib="proposed", proposal=prop)
    check(d.state == K.NEEDS_YOU and d.needs[0]["proposal"] == prop, d)
    refused = '{"type":"turn.failed","error":{"message":"Your access token could not be refreshed."}}'
    d = outcome.after_phase(job, K.PHASE_ASTRA, 1, {"failed_stage": "astra_overview"}, refused,
                            login=(False, "codex plugin list: 401 Unauthorized"))
    check(d.state == K.NEEDS_YOU and d.needs == ["astra_login"] and "401" in d.note, d)
    d = outcome.after_phase(job, K.PHASE_ASTRA, 1, {"failed_stage": "astra_overview"}, refused, login=(True, "ok"))
    check(d.state == K.FAILED and "login check passes now" in d.note, "codex said 401 once, the login works: failed")
    d = outcome.after_phase(job, K.PHASE_ASTRA, 1, {"failed_stage": "ball"}, "ball: rally done 12/401\nBoom")
    check(d.state == K.FAILED and d.extra["error"]["stage"] == "ball", "a bare 401 in a local stage's log is a failure")
    d = outcome.after_phase(job, K.PHASE_LOCAL, outcome.QUALITY_RC, {"failed_stage": "calibrate"},
                            "x\n  calibration quality: landmarks fit 4.1 px RMS (> 2.5)\n", now=now)
    check((d.state, d.phase) == (K.NEEDS_YOU, K.PHASE_LOCAL) and d.needs[0]["quality"]
          and d.needs[0]["error"] == "landmarks fit 4.1 px RMS (> 2.5)" and d.needs[0]["at"] == "2026-12-22T10:00:00"
          and d.needs[0]["text"] == K.CALIBRATION_QUALITY_TEXT, d)
    d = outcome.after_phase(job, K.PHASE_LOCAL, 1, None, "another run.py is running stages or `accept` on m "
                            "(stage_state.lock is locked); wait for it to finish")
    check((d.state, d.phase) == (K.QUEUED, K.PHASE_LOCAL), d)
    d = outcome.after_phase(job, K.PHASE_LOCAL, 1, {"failed_stage": "players"}, "line 1\nTraceback\nBoom")
    check(d.state == K.FAILED and d.extra["error"]["stage"] == "players" and "Boom" in d.extra["error"]["message"]
          and d.extra["error"]["log"] == job["log"], d)
    # gate
    d = outcome.gate({"astra": False}, 10, False, None)
    check(d.state == K.DONE, d)
    d = outcome.gate({"astra": True, "confirmed": {"players": "t"}}, 10, False, {"calls": 10})
    check(d.state == K.NEEDS_YOU and [n if isinstance(n, str) else n["id"] for n in d.needs] == ["facts", "astra_approval"], d)
    d = outcome.gate({"confirmed": {"players": "t", "facts": "t"}}, 10, True, None)
    check((d.state, d.phase) == (K.QUEUED, K.PHASE_ASTRA), d)
    d = outcome.gate({"confirmed": {"players": "t", "facts": "t"}}, 0, False, None)
    check((d.state, d.phase) == (K.QUEUED, K.PHASE_ASTRA), "nothing to pay for: no approval needed")


def test_approval():
    m = temp_match("approval")
    try:
        ok, why = astra_approval.check(m, 1, 1)
        check(not ok and "no Astra approval" in why, why)
        astra_approval.save(m, 10, 500_000, {"calls": 10}, by="test")
        check(astra_approval.check(m, 10, 500_000)[0], "within")
        check(not astra_approval.check(m, 11, 1)[0] and not astra_approval.check(m, 1, 500_001)[0], "over")
        paid = artefacts.work_dir(m) / "astra" / "chunk_x" / "result.json"
        paid.parent.mkdir(parents=True)
        paid.write_text(json.dumps({"tag": "chunk", "usage": {"input_tokens": 60_000, "output_tokens": 1}}))
        left = astra_approval.remaining(m, astra_approval.load(m))
        check(left == {"calls": 9, "input_tokens": 440_000}, left)
        # a paid attempt that left no result.json counts too; a quota refusal does not
        failed = artefacts.work_dir(m) / "astra" / "cache" / "k1" / "attempts.json"
        failed.parent.mkdir(parents=True)
        failed.write_text(json.dumps([{"status": "failed rc=1", "input_tokens": 30_000},
                                      {"status": "quota", "input_tokens": 0}]))
        retried = artefacts.work_dir(m) / "astra" / "cache" / "k2"
        retried.mkdir()
        (retried / "attempts.json").write_text(json.dumps([{"status": "failed rc=-1", "input_tokens": 50_000},
                                                           {"status": "ok", "input_tokens": 55_000}]))
        (retried / "result.json").write_text(json.dumps({"usage": {"input_tokens": 55_000}}))
        check(astra_cost.paid_usage(m) == {"calls": 4, "input_tokens": 195_000}, astra_cost.paid_usage(m))
        check(astra_cost.astra_usage(m)["calls"] == 2, "astra_usage (reports) still counts answers only")
        left = astra_approval.remaining(m, astra_approval.load(m))
        check(left == {"calls": 6, "input_tokens": 305_000}, left)
        check(astra_approval.drop(m) and astra_approval.load(m) is None and not astra_approval.drop(m), "dropped")
        st = {"name": "astra_overview", "todo": None}
        asked = []
        ok = astra_cost.confirm_stage(st, m, False, approval=lambda mm, c, t: asked.append(c) or (False, "no"))
        check(not ok and asked == [astra_cost.astra_estimate(m, "astra_overview")["calls"]], asked)
        check(astra_cost.confirm_stage(st, m, False, approval=lambda mm, c, t: (True, "ok")), "approved stage")
    finally:
        cleanup(m)


def test_notify():
    job = {"match": "court3_2026-12-19_1100", "title": "Court 3, Sat", "state": K.NEEDS_YOU, "phase": "gate",
           "needs": [{"id": "players", "text": K.NEEDS["players"]},
                     {"id": "astra_approval", "text": K.NEEDS["astra_approval"],
                      "estimate": {"calls": 52, "input_tokens": 2_900_000}}], "notified": None}
    msg = notify.message(job)
    check(msg["title"] == "Court 3, Sat: needs you", msg)
    check("- Confirm the players" in msg["message"] and "(52 calls, ~2.9M tokens)" in msg["message"], msg)
    check(msg["url"] == "http://homeserver:3000/?match=court3_2026-12-19_1100&view=pipeline", msg)
    check(notify.due(job), "first needs-you is due")
    check(notify.maybe_notify(job, log=lambda s: None) and not notify.due(job), "sent once (disabled sender)")
    job["needs"] = job["needs"][1:]
    check(not notify.due(job), "one reason dealt with: no new message")
    job["needs"].append({"id": "astra_login", "text": K.NEEDS["astra_login"]})
    check(notify.due(job), "a new reason is news")
    failed = {**job, "state": K.FAILED, "error": {"stage": "players", "message": "Boom", "log": "work/x.log"}}
    check(notify.message(failed)["title"] == "Court 3, Sat: failed at players" and "work/x.log" in
          notify.message(failed)["message"], notify.message(failed))
    check(notify.message({**job, "state": K.RUNNING}) is None and not notify.due({**job, "state": K.QUEUED}), "quiet states")
    state.transition(job, K.RUNNING, "again")
    check(job["notified"] is None, "running again clears the last message")
    check(notify.send({"title": "x"}) == "disabled", "PADEL_NOTIFY=0 sends nothing")
    with tempfile.TemporaryDirectory() as d:
        y = Path(d) / "ntfy.yml"
        y.write_text("backends:\n  - pushover\npushover:\n    user_key: uTESTKEY\n")
        check(notify.credentials(y) == ("uTESTKEY", notify.NTFY_DEFAULT_APP_TOKEN), notify.credentials(y))
        y.write_text("pushover:\n  user_key: 'uK'\n  api_token: aT  # mine\nother:\n  user_key: no\n")
        check(notify.credentials(y) == ("uK", "aT"), notify.credentials(y))
        check(notify.credentials(Path(d) / "missing.yml")[0] is None, "no file: no user")


def test_eta():
    m = temp_match("eta")
    try:
        clock = eta.StageClock()
        t0 = dt.datetime(2026, 12, 22, 10, 0, 0)
        started = t0.isoformat()
        r = eta.live(m, "activity", started, 5400.0, clock, now=t0 + dt.timedelta(seconds=60))
        check(r["percent"] is None and r["eta_s"] == round(eta.SEED_RATES["activity"] * 5400 - 60), r)
        progress.report(m, "players", 10, 90, "chunks", force=True)
        rec = progress.read(m, "players")
        stamp = dt.datetime.fromisoformat(rec["updated_at"])
        r = eta.live(m, "players", (stamp - dt.timedelta(seconds=5)).isoformat(), 5400.0, clock, now=stamp)
        check(r["percent"] == 11.1 and r["unit"] == "chunks", r)
        progress.report(m, "players", 20, 90, "chunks", force=True)
        r = eta.live(m, "players", (stamp - dt.timedelta(seconds=5)).isoformat(), 5400.0, clock,
                     now=stamp + dt.timedelta(seconds=100))
        check(r["eta_s"] == 700, r)      # 10 chunks per 100 s, 70 to go
        eta.record_runs({"stages": [{"stage": "players", "started_at": "2026-12-22T10:00:00",
                                     "ended_at": "2026-12-22T11:30:00", "rc": 0},
                                    {"stage": "fuse", "started_at": "2026-12-22T11:30:00",
                                     "ended_at": "2026-12-22T11:30:09", "rc": 0}]}, 5400.0)
        check(eta.rate("players") == 1.0 and eta.rate("fuse") == eta.SEED_RATES["fuse"], eta.load_rates())
    finally:
        cleanup(m)
        K.rates_file().unlink(missing_ok=True)


class Fake:
    """A fake run.py whose exit code per mode comes from a scenario file."""

    def __init__(self, d: Path):
        self.run_py, self.scenario = d / "run.py", d / "scenario.json"
        self.run_py.write_text(FAKE_RUN)
        os.environ["FAKE_SCENARIO"] = str(self.scenario)
        self.set()

    def set(self, **rcs):
        self.scenario.write_text(json.dumps(rcs))


def test_worker_calibration():
    """new (no same-camera calibration) -> the AI pass -> needs you with its score -> a person confirms the
    points file -> local; a failed AI pass still asks the person."""
    m = temp_match("calib")
    points = artefacts.artefact(m, "calibration_points")
    with tempfile.TemporaryDirectory() as d:
        fake = Fake(Path(d))
        w = Worker(prefix=PREFIX, run_py=fake.run_py, calib_ai_py=fake.run_py, login_check=lambda: (True, "ok"),
                   log=lambda s: None, poll_s=0.05, status_s=0.05)
        try:
            fake.set(points=str(points))
            state.save(state.new_job(m, video="nowhere.mp4"))
            w.tick()                    # new -> no guides, no points: the AI pass is next
            check(state.load(m)["phase"] == K.PHASE_CALIB, state.load(m))
            w.tick()                    # the AI pass writes a proposal
            j = state.load(m)
            check(j["state"] == K.NEEDS_YOU and j["phase"] == K.PHASE_LOCAL
                  and j["needs"][0]["proposal"] == {"ok": False, "why": "far", "rms_px": None, "points": 1}, j)
            check(not w.tick() and state.load(m)["state"] == K.NEEDS_YOU, "a proposal does not wake the job")
            doc = json.loads(points.read_text())
            points.write_text(json.dumps({**doc, "status": "confirmed"}))      # web/calibrate.html Confirm
            w.wake()
            check((state.load(m)["state"], state.load(m)["phase"]) == (K.QUEUED, K.PHASE_LOCAL), state.load(m))
            points.unlink()
            j = state.transition(state.load(m), K.QUEUED, "again", phase=K.PHASE_CALIB)
            state.save(j)
            fake.set(propose=2, propose_out="calib_ai: claude exited 1: no login", points=str(points))
            w.tick()
            j = state.load(m)
            check(j["state"] == K.NEEDS_YOU and "no login" in j["needs"][0]["error"]
                  and j["needs"][0]["text"] == K.NEEDS["calibration"], j)
        finally:
            cleanup(m)


def test_worker_end_to_end():
    m = temp_match("e2e")
    logins = [(True, "ok")]
    with tempfile.TemporaryDirectory() as d:
        fake = Fake(Path(d))
        w = Worker(prefix=PREFIX, run_py=fake.run_py, login_check=lambda: logins.pop(0) if len(logins) > 1 else logins[0],
                   log=lambda s: None, poll_s=0.05, status_s=0.05)
        try:
            requests.submit("run", match=m, by="test")
            check(w.tick(), "local phase ran")
            j = state.load(m)
            check((j["state"], j["phase"]) == (K.QUEUED, K.PHASE_GATE) and j["log"].startswith(f"work/{m}/logs/"), j)
            w.tick()
            j = state.load(m)
            check(j["state"] == K.NEEDS_YOU and state.need_ids(j) == ["players", "facts", "astra_approval"], j)
            est = j["needs"][2]["estimate"]
            check(est["calls"] > 0 and {r["stage"] for r in est["rows"]} ==
                  {"astra_overview", "astra_annotate", "astra_endings"}, est)
            check(j["notified"] == {"state": K.NEEDS_YOU, "needs": ["astra_approval", "facts", "players"]}, j["notified"])
            requests.submit("confirm", match=m, items=["players", "facts"], by="test")
            w.tick()
            j = state.load(m)
            check(j["state"] == K.NEEDS_YOU and state.need_ids(j) == ["astra_approval"], j)
            requests.submit("approve", match=m, calls=est["calls"] + 100, by="test")     # a client asks for more
            w.tick()
            a = astra_approval.load(m)
            check(a and a["calls"] == est["calls"] and a["by"] == "test", f"capped at the estimate shown: {a}")
            check(state.load(m)["phase"] == K.PHASE_ASTRA, state.load(m))
            fake.set(astra=3)
            w.tick()
            j = state.load(m)
            check(j["state"] == K.WAITING_CREDITS and j["wait_until"], j)
            check(not w.tick(), "nothing runnable while waiting for credits")
            j["wait_until"] = "2000-01-01T00:00:00"
            state.save(j)
            fake.set(astra=1, astra_failed_stage="astra_annotate",
                     astra_out="ERROR: 401 Unauthorized: Please try signing in again")
            logins[:] = [(True, "ok"), (False, "codex plugin list: 401")]     # before the phase, after the failure
            w.tick()                    # wakes it, runs Astra, codex refuses the login (the fresh check agrees)
            j = state.load(m)
            check(j["state"] == K.NEEDS_YOU and state.need_ids(j) == ["astra_login"], j)
            requests.submit("run", match=m, by="test")
            w.tick()
            w.tick()                    # gate -> astra -> the free login check says no
            j = state.load(m)
            check(j["state"] == K.NEEDS_YOU and state.need_ids(j) == ["astra_login"], j)
            logins[:] = [(True, "ok")]
            fake.set(astra=1, astra_failed_stage="ball", astra_out="ball: rally 12/401 done\nTraceback\nValueError: x")
            requests.submit("run", match=m, by="test")
            for _ in range(2):
                w.tick()
            j = state.load(m)
            check(j["state"] == K.FAILED and j["error"]["stage"] == "ball", f"a local stage's 401-ish line: failed {j}")
            fake.set(astra=0)
            requests.submit("run", match=m, by="test")
            for _ in range(3):
                w.tick()
            j = state.load(m)
            check((j["state"], j["phase"]) == (K.DONE, K.PHASE_END), j)
            check(astra_approval.load(m) is None, "done: the approval is gone, the next run asks again")
            # a failure, a retry of a named local stage, then cancel and restart recovery
            fake.set(no_astra=1, no_astra_out="Traceback\nValueError: boom")
            requests.submit("run", match=m, by="test")
            w.tick()
            j = state.load(m)
            check(j["state"] == K.FAILED and "boom" in j["error"]["message"] and j["error"]["log"] == j["log"], j)
            fake.set()
            requests.submit("retry", match=m, stage="fuse", by="test")
            requests.submit("retry", match=m, stage="astra_annotate", by="test")
            w.tick()
            log = [json.loads(x) for x in K.request_log().read_text().splitlines()][-2:]
            check(log[0]["ok"] and not log[1]["ok"] and "not a local stage" in log[1]["error"], log)
            check(state.load(m)["phase"] == K.PHASE_GATE and state.load(m)["retry_stage"] is None, state.load(m))
            requests.submit("cancel", match=m, by="test")
            w.tick()
            check(state.load(m)["state"] == K.CANCELLED, state.load(m))
            j = state.load(m)
            state.transition(j, K.RUNNING, "pretend the worker died")
            state.save(j)
            w.recover()
            check(state.load(m)["state"] == K.QUEUED, "a running job is queued again after a restart")
            check(json.loads(K.worker_file().read_text())["pid"] == os.getpid(), "heartbeat")
            check(all(not j["match"].startswith(TEMP_PREFIX) for j in state.all_jobs()), "live worker ignores tests")
        finally:
            cleanup(m)


def test_request_guards():
    """A request that blows up in its handler is finished with the error; the worker goes on."""
    w = Worker(prefix=PREFIX, log=lambda s: None)
    m = temp_match("guard")
    try:
        state.save(state.new_job(m, has_config=True))
        bad = requests.submit("cancel", match=m, by="test")
        good = requests.submit("run", match=m, by="test")
        w.req_cancel = lambda req, mm, job: 1 / 0
        w.take_requests()
        log = [json.loads(x) for x in K.request_log().read_text().splitlines()][-2:]
        check(log[0]["request"] == bad.name and "ZeroDivisionError" in log[0]["error"] and log[1]["ok"], log)
        check(not bad.exists() and not good.exists(), "both taken")
    finally:
        cleanup(m)


def test_approve_and_confirm_guards():
    """approve only for a job waiting on an approval, capped at its estimate; a request requeues a
    needs-you job only when it clears one of its needs."""
    w = Worker(prefix=PREFIX, log=lambda s: None)
    m = temp_match("needs")
    try:
        job = state.new_job(m, has_config=True)
        state.save(job)
        check(w.handle({"kind": "approve", "match": m}) and astra_approval.load(m) is None, "no pre-approval")
        est = {"calls": 5, "input_tokens": 100, "output_tokens": 1, "usd_api_equivalent": 1.0, "rows": []}
        state.transition(job, K.NEEDS_YOU, "x", phase=K.PHASE_GATE, needs=["players", outcome.approval_need(est)])
        state.save(job)
        check(w.handle({"kind": "approve", "match": m, "calls": 50, "input_tokens": 50}) is None, "approved")
        a, j = astra_approval.load(m), state.load(m)
        check((a["calls"], a["input_tokens"]) == (5, 50), f"capped at the estimate, smaller kept: {a}")
        check(j["state"] == K.NEEDS_YOU and state.need_ids(j) == ["players"], f"players still needed: {j['needs']}")
        check(w.handle({"kind": "approve", "match": m}), "a second tap: nothing waits for an approval")
        state.transition(j, K.NEEDS_YOU, "x", phase=K.PHASE_LOCAL, needs=[outcome.calibration_need()])
        state.save(j)
        w.handle({"kind": "confirm", "match": m, "items": ["players"]})
        j = state.load(m)
        check(j["state"] == K.NEEDS_YOU and "players" in j["confirmed"], "confirm recorded, calibration still waits")
        state.transition(j, K.NEEDS_YOU, "x", phase=K.PHASE_GATE, needs=["facts"])
        state.save(j)
        w.handle({"kind": "confirm", "match": m, "items": ["facts"]})
        check(state.load(m)["state"] == K.QUEUED, "the last need cleared: queued")
        astra_approval.save(m, 1, 1, None, by="test")
        w.handle({"kind": "cancel", "match": m})
        check(astra_approval.load(m) is None, "cancelled: the approval is dropped")
    finally:
        cleanup(m)


def test_new_ids():
    """`new` never reprocesses or overwrites another video's match; an interrupted `new` resumes."""
    import jobs.runner as R
    probe, R.probe = R.probe, lambda v: {"duration": 60.0}
    w = Worker(prefix=PREFIX, log=lambda s: None)
    m = temp_match("ids")       # its match_config names nowhere.mp4
    with tempfile.TemporaryDirectory() as d:
        v1, v2 = Path(d) / "a.mp4", Path(d) / "b.mp4"
        v1.write_bytes(b"x")
        v2.write_bytes(b"y")
        try:
            err = w.handle({"kind": "new", "video": str(v1), "match_id": m})
            check(err and "another video" in err and state.load(m) is None, f"named id of another video: {err}")
            check(w.free_id(m, v1.resolve(), asked=False) == f"{m}_2", "an id from the file name gets a suffix")
            m2 = f"{m}_2"
            check(w.handle({"kind": "new", "video": str(v1), "match_id": m2}) is None, "a free id")
            j = state.load(m2)
            check((j["state"], j["phase"], j["video"]) == (K.QUEUED, K.PHASE_NEW, str(v1.resolve())), j)
            check("--resume" in w.command(j), w.command(j))
            err = w.handle({"kind": "new", "video": str(v1), "match_id": m2})
            check(err and "already has a job" in err, f"a queued `new` is never overwritten: {err}")
            check(w.free_id(m2, v2.resolve(), asked=False) == f"{m}_2_2", "the queued job's id belongs to a.mp4")
            state.transition(j, K.FAILED, "x")
            state.save(j)
            check(w.handle({"kind": "new", "video": str(v1), "match_id": m2}) is None, "a failed `new` may start again")
            check(state.load(m2)["phase"] == K.PHASE_NEW, "still from `new` (resumes, keeps its own config)")
        finally:
            R.probe = probe
            cleanup(m)
            cleanup(f"{m}_2")


def test_new_resume():
    """run.py new --resume keeps the match_config of the same video, refuses another video's."""
    from types import SimpleNamespace
    from orchestrator import new_match
    m = temp_match("resume")
    saved = new_match.probe, new_match.subprocess.call
    calls = []
    new_match.probe = lambda v: {"width": 1920, "height": 1080, "fps": 25.0, "duration": 60.0, "has_audio": True}
    new_match.subprocess.call = lambda cmd: calls.append(cmd[1:3]) or 0
    with tempfile.TemporaryDirectory() as d:
        v = Path(d) / "a.mp4"
        v.write_bytes(b"x")
        a = SimpleNamespace(video=str(v), match_id=m, title=None, force=False, resume=True, no_proxy=True)
        try:
            try:
                new_match.cmd_new(a)
                check(False, "another video's config: refused")
            except SystemExit as e:
                check("another video" in str(e), e)
            C.save(m, {**C.load(m), "video": {"source": {"path": str(v), "duration": 60.0}}, "players": {"p": 1}})
            check(new_match.cmd_new(a) == 0 and C.load(m)["players"] == {"p": 1}, "same video: config kept")
            check(["pipeline/calib_setup.py", "stills"] in calls and ["pipeline/calib_setup.py", "reuse"] in calls, calls)
            check((artefacts.data_dir(m) / "astra" / "prompts").is_dir(), "prompts copied")
            a.resume = False
            try:
                new_match.cmd_new(a)
                check(False, "without --resume an existing config is refused")
            except SystemExit:
                pass
        finally:
            new_match.probe, new_match.subprocess.call = saved
            cleanup(m)


def calibration_doc(rms: float, drift_median: float) -> dict:
    return {"reprojection_error_px": rms, "ext": {
        "lines": {"far_back": {"inliers": 100, "samples": 100}, "left_side": {"inliers": 45, "samples": 100}},
        "drift": [{"t": 0, "median_px": 0.2, "max_px": 2.0}, {"t": 600, "median_px": drift_median, "max_px": 4.0},
                  {"t": 1200, "error": "no landmark"}]}}


def test_calibration_quality():
    """The unattended quality gate after calibrate: a poor fit is needs-you `calibration` with the reason;
    it waits for changed points or a `run` (go on as it is: the next local phase runs without the gate)."""
    import calib_status
    from orchestrator import local_stages
    m = temp_match("quality")
    cal, points = artefacts.artefact(m, "calibration"), artefacts.artefact(m, "calibration_points")
    try:
        check(calib_status.quality_problems(m) == [], "no calibration: nothing to say")
        cal.write_text(json.dumps(calibration_doc(1.0, 0.4)))
        check(calib_status.quality_problems(m) == [], "court3/court7-like fit passes")
        cal.write_text(json.dumps(calibration_doc(3.2, 2.6)))
        why = calib_status.quality_problems(m)
        check(len(why) == 2 and "3.2 px RMS" in why[0] and "2.6 px at 600 s" in why[1], why)
        cal.write_text(json.dumps({**calibration_doc(1.0, 0.1), "ext": {"lines": {"centre": {"inliers": 2, "samples": 10}}}}))
        check("centre 0.20" in calib_status.quality_problems(m)[0], calib_status.quality_problems(m))
        cal.write_text(json.dumps(calibration_doc(3.2, 0.4)))
        os.environ.pop(calib_status.GATE_ENV, None)
        check(local_stages.quality_gate(m) == 0, "a person's run: reported, not stopped")
        os.environ[calib_status.GATE_ENV] = "1"
        check(local_stages.quality_gate(m) == calib_status.QUALITY_RC, "unattended: stopped")
        os.environ.pop(calib_status.GATE_ENV)
        points.write_text(json.dumps({"image_size": [1920, 1080], "points": {}, "status": "confirmed"}))
        with tempfile.TemporaryDirectory() as d:
            fake = Fake(Path(d))
            w = Worker(prefix=PREFIX, run_py=fake.run_py, login_check=lambda: (True, "ok"), log=lambda s: None,
                       poll_s=0.05, status_s=0.05)
            fake.set(no_astra=calib_status.QUALITY_RC, no_astra_failed_stage="calibrate",
                     no_astra_out="  calibration quality: landmarks fit 3.2 px RMS (> 2.5)")
            requests.submit("run", match=m, by="test")
            w.tick()
            j = state.load(m)
            check(j["state"] == K.NEEDS_YOU and j["needs"][0]["quality"] and "3.2 px" in j["needs"][0]["error"], j)
            check("calib gate 1" in (ROOT / j["log"]).read_text(), "the worker turns the gate on")
            os.utime(points, (1, 1))
            w.wake()
            check(state.load(m)["state"] == K.NEEDS_YOU, "guides exist, the points did not change: keeps waiting")
            points.touch()
            w.wake()
            check((state.load(m)["state"], state.load(m)["phase"]) == (K.QUEUED, K.PHASE_LOCAL), "points changed: again")
            w.tick()
            check(state.load(m)["state"] == K.NEEDS_YOU, "still poor: asks again")
            fake.set()
            requests.submit("run", match=m, by="test")
            w.tick()
            j = state.load(m)
            check("calib gate 0" in (ROOT / j["log"]).read_text() and j["phase"] == K.PHASE_GATE, "`run`: go on as it is")
            check(not j.get("calib_accept"), "for one local phase only")
    finally:
        os.environ.pop(calib_status.GATE_ENV, None)
        cleanup(m)


def test_eta_full_and_heartbeat():
    m = temp_match("eta100")
    try:
        clock = eta.StageClock()
        progress.report(m, "players", 80, 90, "chunks", force=True)
        stamp = dt.datetime.fromisoformat(progress.read(m, "players")["updated_at"])
        started = (stamp - dt.timedelta(seconds=50)).isoformat()
        eta.live(m, "players", started, 5400.0, clock, now=stamp)
        progress.report(m, "players", 90, 90, "chunks", force=True)
        r = eta.live(m, "players", started, 5400.0, clock, now=stamp + dt.timedelta(seconds=60))
        want = round(eta.rate("players") * 5400 - 110)
        check(r["percent"] == 100.0 and r["eta_s"] == want, f"100 % but still working: the rate's estimate {r}")
        beats = []
        w = Worker(prefix=PREFIX, login_check=lambda: __import__("time").sleep(0.3) or (True, "ok"), log=lambda s: None)
        w.heartbeat = lambda: beats.append(1)
        import jobs.runner as R
        hb, R.HEARTBEAT_S = R.HEARTBEAT_S, 0.05
        try:
            check(w.login_ok() == (True, "ok") and len(beats) >= 4, f"heartbeat during the login check: {len(beats)}")
        finally:
            R.HEARTBEAT_S = hb
    finally:
        cleanup(m)


def test_execute_zero_due():
    """--use-approval with 0 calls due by the estimate and no approval file: no exit 5 up front (the worker's
    gate agrees); a stage with calls due still needs the approval."""
    from orchestrator import execute, run_record
    m = temp_match("zero")
    st = {"name": "astra_overview", "kind": "astra", "match": m}
    saved = {k: getattr(execute, k) for k in ("stages", "status", "explain", "print_estimate", "run_astra_stage",
                                              "snapshot", "record")}
    ran = []
    try:
        execute.stages = lambda mm: [st]
        execute.status = lambda s, mm: ("missing", "x")
        execute.explain = lambda s, mm: {"state": "missing", "why": "x"}
        execute.snapshot = execute.record = lambda *a: None
        execute.run_astra_stage = lambda s, mm, dry, yes, approval: ran.append(approval is not None) or 0
        rec = run_record.RunRecord(m, "all", enabled=False)
        execute.print_estimate = lambda mm, names: {"calls": 0, "input_tokens": 0}
        check(execute._execute(m, None, execute.MODE_ALL, False, False, True, rec) == 0 and ran == [True], ran)
        execute.print_estimate = lambda mm, names: {"calls": 2, "input_tokens": 9}
        rc = execute._execute(m, None, execute.MODE_ALL, False, False, True, rec)
        check(rc == astra_approval.NEEDS_APPROVAL and ran == [True], f"calls due, no approval: {rc}")
    finally:
        for k, v in saved.items():
            setattr(execute, k, v)
        cleanup(m)


if __name__ == "__main__":
    try:
        for t in (test_requests, test_outcome, test_approval, test_notify, test_eta, test_worker_end_to_end,
                  test_worker_calibration, test_request_guards, test_approve_and_confirm_guards, test_new_ids,
                  test_new_resume, test_calibration_quality, test_eta_full_and_heartbeat, test_execute_zero_due):
            t()
    finally:
        shutil.rmtree(QUEUE_TMP, ignore_errors=True)
    print("test_worker:", "FAILED" if check.fails else "ok")
    sys.exit(1 if check.fails else 0)
