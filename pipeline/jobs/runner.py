"""The worker loop (docs/WORKER.md): take requests, wake waiting jobs, run the oldest queued job's next
phase as a `run.py` subprocess (one at a time: the box is shared with Jellyfin), keep its status live,
decide what comes next (outcome.py), notify, repeat.

It never runs stage code itself: `run.py new`, `calib_ai.py propose` (the AI calibration first pass, when
no same-camera calibration was found), `run.py all --no-astra`, `run.py all --use-approval` (and
`run.py --stage S` for a retry) do, with their own caching, per-match lock and checkpoints, so a
killed phase resumes where it stopped when the job runs again (after a restart: recover()).

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

import artefacts
import calib_status
import config as C
from artefacts import ROOT
from orchestrator import astra_approval, astra_cost, run_record
from orchestrator.execute import pending_astra
from orchestrator.fingerprints import lock_held
from orchestrator.local_stages import probe
from orchestrator.new_match import MATCH_ID, match_id_for, source_of
from orchestrator.stage_table import stages

import jsonio

from . import astra_login, eta, notify, outcome, requests, state
from .contract import (CANCELLED, DONE, FAILED, NEEDS_YOU, PHASE_ASTRA, PHASE_CALIB, PHASE_END, PHASE_GATE,
                       PHASE_LOCAL, PHASE_NEW, QUEUED, RUNNING, WAITING_CREDITS, logs_dir, worker_file)

POLL_S = 2.0            # requests and the child are checked this often while a phase runs
STATUS_S = 10.0         # the running job's live status is rewritten this often
IDLE_S = 5.0            # sleep when there is nothing to do
LOGIN_RECHECK_S = 900   # a job waiting on the Astra login re-checks it this often (free)
LOG_TAIL_BYTES = 8000
HEARTBEAT_S = 10.0      # the heartbeat is rewritten this often while the worker waits on a login check
FINISHED = (DONE, CANCELLED, FAILED)    # a job in one of these may be replaced by a `new` for the same video


def _now() -> dt.datetime:
    return dt.datetime.now()


def rel(p: Path) -> str:
    try:
        return str(Path(p).relative_to(ROOT))
    except ValueError:
        return str(p)


def video_seconds(m: str) -> float | None:
    try:
        return float(C.load(m)["video"]["source"]["duration"])
    except (KeyError, TypeError, ValueError, SystemExit):
        return None


def approval_estimate(m: str, run: dict | None = None) -> dict:
    """What an approval must cover: the recipe estimate of the pending Astra stages, with the exact count
    of a stage the run found uncovered (run record needs_approval) in place of its recipe row."""
    names = pending_astra(m)
    need = (run or {}).get("needs_approval") or {}
    if need.get("stage") and need["stage"] not in names:
        names.append(need["stage"])
    e = astra_cost.estimate(m, names)
    rows = []
    for r in e["rows"]:
        if r["stage"] == need.get("stage"):
            r = {**r, "calls": need["calls"], "input_tokens": need["input_tokens"],
                 "output_tokens": need["calls"] * astra_cost.RECIPE[r["stage"]]["out"], "basis": "exact (runner)"}
        rows.append({k: r[k] for k in ("stage", "calls", "input_tokens", "output_tokens", "basis")})
    tot = {k: sum(r[k] for r in rows) for k in ("calls", "input_tokens", "output_tokens")}
    return {**tot, "usd_api_equivalent": astra_cost.usd(tot["input_tokens"], tot["output_tokens"]), "rows": rows}


def calibration_ready(job: dict) -> bool:
    """A job waiting on `calibration` may go on: guides or confirmed points exist, and for a fit that failed
    the quality gate, the points file changed after it (a person refined or confirmed them again)."""
    m = job["match"]
    if calib_status.state(m) != calib_status.READY:
        return False
    need = next((n for n in job.get("needs") or [] if n.get("quality")), None)
    if need is None:
        return True
    p = artefacts.artefact(m, "calibration_points")
    try:
        at = dt.datetime.fromisoformat(need.get("at") or "")
    except ValueError:
        return True
    return p.exists() and dt.datetime.fromtimestamp(p.stat().st_mtime) > at


class Worker:
    """One worker process. prefix: only matches whose id starts with it (tests use their temp prefix)."""

    def __init__(self, *, prefix: str = "", python: str = sys.executable, run_py: Path = ROOT / "pipeline" / "run.py",
                 calib_ai_py: Path = ROOT / "pipeline" / "calib_ai.py", login_check=astra_login.check, log=None,
                 poll_s: float = POLL_S, status_s: float = STATUS_S):
        self.prefix, self.python, self.run_py, self.login_check = prefix, python, Path(run_py), login_check
        self.calib_ai_py = Path(calib_ai_py)
        self.poll_s, self.status_s = poll_s, status_s
        self.log = log or (lambda s: print(f"[{_now():%Y-%m-%d %H:%M:%S}] {s}", flush=True))
        self.current: dict | None = None
        self.proc: subprocess.Popen | None = None
        self.cancelled = False
        self.stopping = False
        self.clock = eta.StageClock()
        self.started_at = _now().isoformat(timespec="seconds")
        self.login_checked: dict[str, float] = {}

    # ------------------------------------------------------------------ records
    def job(self, m: str) -> dict | None:
        return self.current if self.current and self.current["match"] == m else state.load(m)

    def save(self, job: dict) -> None:
        notify.maybe_notify(job, self.log)
        state.save(job)

    def move(self, job: dict, st: str, note: str, **kw) -> None:
        state.transition(job, st, note, **kw)
        self.log(f"{job['match']}: {st} ({job['phase']}) {note}")
        if st in (DONE, CANCELLED) and astra_approval.drop(job["match"]):
            self.log(f"{job['match']}: the Astra approval is used up (every run asks again)")
        self.save(job)

    def heartbeat(self) -> None:
        p = worker_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        jsonio.write_json(p, {"_doc": "the worker's heartbeat (pipeline/jobs/runner.py)", "pid": os.getpid(),
                              "started_at": self.started_at, "heartbeat_at": _now().isoformat(timespec="seconds"),
                              "running": self.current["match"] if self.current else None}, indent=1)

    def login_ok(self) -> tuple[bool, str]:
        """The free codex login check (up to 2 x astra_login.TIMEOUT_S), with the heartbeat kept fresh meanwhile."""
        box: dict = {}
        t = threading.Thread(target=lambda: box.update(r=self.login_check()), daemon=True)
        t.start()
        while t.is_alive():
            self.heartbeat()
            t.join(HEARTBEAT_S)
        self.heartbeat()
        return box.get("r") or (False, "the login check raised an error")

    def recover(self) -> None:
        """After a restart: a job left `running` is queued again (its stages resume from their checkpoints)."""
        for job in state.all_jobs(self.prefix):
            if job["state"] == RUNNING:
                self.move(job, QUEUED, "worker restarted: resuming")

    # ------------------------------------------------------------------ requests
    def take_requests(self) -> None:
        for p, req in requests.pending():
            m = (req or {}).get("match")
            if self.prefix and not str(m or (req or {}).get("match_id") or "").startswith(self.prefix) \
                    and (req or {}).get("kind") != "new":
                continue        # another worker's (tests: only their own temp matches)
            err = requests.validate(req) if req is not None else "unreadable request file"
            if err is None:
                try:
                    err = self.handle(req)
                except Exception as e:  # noqa: BLE001  (one bad request must not stop the worker or fail a job)
                    err = f"{type(e).__name__}: {e}"
            if err == "skip":
                continue
            requests.finish(p, req, err)
            self.log(f"request {p.name}: {'ok' if err is None else err}")

    def handle(self, req: dict) -> str | None:
        """Act on one valid request; None when done, else the error (logged in requests.jsonl)."""
        if req["kind"] == "new":
            return self.req_new(req)
        m = req["match"]
        job = self.job(m)
        if job is None and req["kind"] != "run":
            return f"no job for {m}: send `run` (or `new`) first"
        return getattr(self, f"req_{req['kind']}")(req, m, job)

    def req_new(self, req: dict) -> str | None:
        video = Path(req["video"]).expanduser()
        video = (video if video.is_absolute() else ROOT / video).resolve()
        if not video.exists():
            return f"new: {video} does not exist"
        m = match_id_for(video, req.get("match_id"))
        if not MATCH_ID.match(m):
            return f"new: match id {m!r} must match {MATCH_ID.pattern}"
        if self.prefix and not m.startswith(self.prefix):
            return "skip"
        m = self.free_id(m, video, asked=bool(req.get("match_id")))
        if m is None:
            return f"new: match id {req['match_id']!r} belongs to another video; choose another id"
        old = self.job(m)
        if old and old["state"] not in FINISHED:
            return f"new: {m} already has a job ({old['state']}): send `run` or `retry` instead"
        resume_new = bool(old and old["phase"] == PHASE_NEW)        # an earlier `new` of this video did not finish
        job = state.new_job(m, astra=req.get("astra", True), video=str(video), title=req.get("title"),
                            has_config=C.config_path(m).exists() and not resume_new)
        job["video_s"] = probe(video)["duration"]
        self.move(job, QUEUED, f"new match from {video.name}")
        return None

    def owner(self, m: str) -> Path | None:
        """The video match id m belongs to: its match_config's source, else its job's video; None when m is free."""
        if C.config_path(m).exists():
            return source_of(m) or Path("/unreadable match_config")
        job = self.job(m)
        return Path(job.get("video") or "/job without a video").resolve() if job else None

    def free_id(self, m: str, video: Path, asked: bool) -> str | None:
        """m when it is free or this video's, else (an id from the file name) the first free m_2, m_3, ...;
        None when m was asked for explicitly and belongs to another video. Never another match's id."""
        base, n = m, 1
        while (o := self.owner(m)) is not None and o != video:
            if asked:
                return None         # the request named this id: refuse rather than rename
            n += 1
            m = f"{base}_{n}"
        return m

    def req_run(self, req: dict, m: str, job: dict | None) -> str | None:
        if job is None:
            if not C.config_path(m).exists():
                return f"run: no data/{m}/match_config.json: send `new` with the video"
            job = state.new_job(m, has_config=True)
            job["video_s"] = video_seconds(m)
        elif job["state"] == RUNNING:
            return f"{m} is running"
        if "astra" in req:
            job["astra"] = req["astra"]
        if any(n.get("quality") for n in job.get("needs") or []):
            job["calib_accept"] = True      # go on with the calibration as it is: the next local phase skips the gate
        phase = job["phase"] if job["phase"] != PHASE_END and job["state"] != CANCELLED else PHASE_LOCAL
        self.move(job, QUEUED, f"run requested by {req.get('by')}", phase=phase, queued_at=state.now())
        return None

    def req_approve(self, req: dict, m: str, job: dict) -> str | None:
        """Only for a job waiting on an approval; never more than the estimate it showed (a stale tab or a
        client's larger numbers are capped)."""
        need = next((n for n in job.get("needs") or [] if n["id"] == "astra_approval"), None)
        if job["state"] != NEEDS_YOU or need is None:
            return f"approve: {m} is not waiting for an Astra approval ({job['state']})"
        est = need.get("estimate") or approval_estimate(m)
        calls = min(req.get("calls", est["calls"]), est["calls"])
        toks = min(req.get("input_tokens", est["input_tokens"]), est["input_tokens"])
        astra_approval.save(m, calls, toks, est, by=req.get("by") or "?")
        self.log(f"{m}: Astra approved up to {calls} calls / {toks} input tokens")
        self.clear_needs(job, ["astra_approval"], "Astra approved")
        return None

    def req_confirm(self, req: dict, m: str, job: dict) -> str | None:
        job.setdefault("confirmed", {}).update({i: state.now() for i in req["items"]})
        if not self.clear_needs(job, req["items"], f"confirmed {', '.join(req['items'])}"):
            self.save(job)
        return None

    def clear_needs(self, job: dict, ids: list[str], note: str) -> bool:
        """A needs-you job loses the needs `ids` (what the request dealt with) and is queued once none is
        left. False (nothing changed) when it is not waiting on any of them."""
        needs = job.get("needs") or []
        left = [n for n in needs if n["id"] not in ids]
        if job["state"] != NEEDS_YOU or len(left) == len(needs):
            return False
        if left:
            job["needs"] = left
            self.log(f"{job['match']}: {note}; still needs {', '.join(n['id'] for n in left)}")
            self.save(job)
        else:
            self.move(job, QUEUED, note)
        return True

    def req_retry(self, req: dict, m: str, job: dict) -> str | None:
        if job["state"] == RUNNING:
            return f"{m} is running"
        st = req.get("stage")
        if st is not None and st not in [s["name"] for s in stages(m) if s["kind"] != "astra"]:
            return f"retry: {st!r} is not a local stage of {m} (Astra stages resume by themselves: retry without stage)"
        phase = job["phase"] if job["phase"] != PHASE_END else PHASE_LOCAL
        self.move(job, QUEUED, f"retry{' from ' + st if st else ''}", phase=phase, retry_stage=st)
        return None

    def req_cancel(self, req: dict, m: str, job: dict) -> str | None:
        if self.current is job and self.proc is not None:
            self.cancelled = True
            self.kill()
        self.move(job, CANCELLED, f"cancelled by {req.get('by')}")
        return None

    # ------------------------------------------------------------------ scheduling
    def wake(self) -> None:
        """Waiting jobs whose reason went away are queued again."""
        now = _now()
        for job in state.all_jobs(self.prefix):
            ids = state.need_ids(job)
            if job["state"] == WAITING_CREDITS and job.get("wait_until") and now.isoformat() >= job["wait_until"]:
                self.move(job, QUEUED, "credits should have refreshed")
            elif job["state"] == NEEDS_YOU and ids == ["calibration"] and calibration_ready(job):
                self.move(job, QUEUED, "calibration confirmed", phase=PHASE_LOCAL)
            elif job["state"] == NEEDS_YOU and ids == ["astra_login"] and \
                    time.time() - self.login_checked.get(job["match"], 0) > LOGIN_RECHECK_S:
                self.login_checked[job["match"]] = time.time()
                if self.login_ok()[0]:
                    self.move(job, QUEUED, "codex login works again")

    def next_job(self) -> dict | None:
        for job in state.all_jobs(self.prefix):
            if job["state"] == QUEUED and not lock_held(job["match"]):
                return job
        return None

    # ------------------------------------------------------------------ phases
    def step(self, job: dict) -> None:
        """Run the job's next phase and apply the outcome."""
        m, phase = job["match"], job["phase"]
        if phase == PHASE_GATE:
            return self.gate(job)
        if phase == PHASE_ASTRA and pending_astra(m):
            ok, why = self.login_ok()
            if not ok:
                self.login_checked[m] = time.time()
                return self.move(job, NEEDS_YOU, why, phase=PHASE_GATE, needs=["astra_login"])
        if job.get("retry_stage"):
            st = job["retry_stage"]
            rc = self.run(job, [self.python, str(self.run_py), "--match", m, "--stage", st], f"retry-{st}")
            if rc is None:
                return None
            job["retry_stage"] = None
            if rc != 0:
                return self.apply(job, phase, rc)
        rc = self.run(job, self.command(job), phase)
        if rc is not None:
            self.apply(job, phase, rc)
        return None

    def command(self, job: dict) -> list[str]:
        m, run = job["match"], [self.python, str(self.run_py)]
        if job["phase"] == PHASE_NEW:     # --resume: a `new` stopped by a restart finishes (its own config kept)
            return [*run, "new", "--video", job["video"], "--match-id", m, "--resume",
                    *(["--title", job["title"]] if job.get("title") else [])]
        if job["phase"] == PHASE_CALIB:
            return [self.python, str(self.calib_ai_py), "propose", "--match", m]
        return [*run, "all", "--match", m, "--no-astra" if job["phase"] == PHASE_LOCAL else "--use-approval"]

    def gate(self, job: dict) -> None:
        m = job["match"]
        est = approval_estimate(m) if job.get("astra", True) and pending_astra(m) else None
        calls = est["calls"] if est else 0
        approved = not calls or astra_approval.check(m, calls, est["input_tokens"])[0]
        d = outcome.gate(job, calls, approved, est)
        self.move(job, d.state, d.note, phase=d.phase, needs=d.needs, **d.extra)

    def apply(self, job: dict, phase: str, rc: int) -> None:
        m = job["match"]
        run = run_record.read(m) if phase not in (PHASE_NEW, PHASE_CALIB) else None
        if run and run.get("pid") != job.get("pid"):
            run = None          # another run.py's record: not ours
        tail = self.log_tail(job)
        est = approval_estimate(m, run) if rc == astra_approval.NEEDS_APPROVAL else None
        astra_failed = phase == PHASE_ASTRA and rc not in (0, outcome.RC_QUOTA, astra_approval.NEEDS_APPROVAL) \
            and (run or {}).get("failed_stage") in [s["name"] for s in stages(m) if s["kind"] == "astra"]
        if phase == PHASE_LOCAL:
            job["calib_accept"] = None      # a `run` past a poor calibration covers one local phase
        d = outcome.after_phase(job, phase, rc, run, tail, estimate=est, calib=calib_status.state(m),
                                proposal=calib_status.proposal(m), login=self.login_ok() if astra_failed else None)
        if phase == PHASE_NEW and rc == 0:
            run = {"stages": [{"stage": "new", "started_at": job.get("phase_started_at"),
                               "ended_at": state.now(), "rc": 0}]}
        eta.record_runs(run, job.get("video_s") or video_seconds(m))
        if job.get("video_s") is None:
            job["video_s"] = video_seconds(m)
        self.move(job, d.state, d.note, phase=d.phase, needs=d.needs, **d.extra)

    def log_tail(self, job: dict) -> str:
        try:
            with open(ROOT / job["log"], "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - LOG_TAIL_BYTES))
                return f.read().decode(errors="replace")
        except (OSError, TypeError):
            return ""

    # ------------------------------------------------------------------ the child
    def run(self, job: dict, cmd: list[str], label: str) -> int | None:
        """Run one run.py command for the job (logged to work/<m>/logs/), keeping requests and status live.
        Returns its exit code, or None when the job was cancelled or the worker is stopping."""
        m = job["match"]
        logs_dir(m).mkdir(parents=True, exist_ok=True)
        logp = logs_dir(m) / f"{_now():%Y%m%d-%H%M%S}-{label}.log"
        self.current, self.cancelled = job, False
        with open(logp, "w") as logf:
            logf.write(f"# {' '.join(cmd)}\n")
            logf.flush()
            # the calibration quality gate (calib_status.GATE_ENV) is on unless a person said go on (`run`)
            env = {**os.environ, calib_status.GATE_ENV: "0" if job.get("calib_accept") else "1"}
            self.proc = subprocess.Popen(cmd, cwd=ROOT, stdout=logf, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, start_new_session=True, env=env)
            self.move(job, RUNNING, " ".join(cmd[2:]), log=rel(logp), pid=self.proc.pid,
                      phase_started_at=state.now())
            last = 0.0
            while self.proc.poll() is None:
                time.sleep(self.poll_s)
                self.heartbeat()
                self.take_requests()
                if time.monotonic() - last >= self.status_s:
                    last = time.monotonic()
                    self.update_live(job)
            rc = self.proc.returncode
        self.proc, self.current = None, None
        if self.cancelled:
            return None
        if self.stopping:
            self.move(job, QUEUED, "worker stopped: resumes on start")
            return None
        return rc

    def update_live(self, job: dict) -> None:
        m = job["match"]
        if job["phase"] in (PHASE_NEW, PHASE_CALIB):
            stage, started = {PHASE_NEW: "new", PHASE_CALIB: "calib_ai"}[job["phase"]], job.get("phase_started_at")
        else:
            r = run_record.read(m) or {}
            ours = r.get("pid") == job.get("pid")
            stage, started = (r.get("stage"), r.get("stage_started_at")) if ours else (None, None)
        job["live"] = eta.live(m, stage, started, job.get("video_s"), self.clock)
        state.save(job)

    def kill(self) -> None:
        """Stop the running run.py and its children (its own process group)."""
        if self.proc is None or self.proc.poll() is not None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    # ------------------------------------------------------------------ the loop
    def tick(self) -> bool:
        """One round: requests, wake-ups, at most one phase. True when a phase ran."""
        self.heartbeat()
        self.take_requests()
        self.wake()
        job = self.next_job()
        if job is None:
            return False
        try:
            self.step(job)
        except Exception as e:  # noqa: BLE001  (a bug or a broken match must not crash-loop the service)
            self.kill()
            self.proc, self.current = None, None
            tb = traceback.format_exc()
            self.log(f"{job['match']}: worker error\n{tb}")
            self.move(job, FAILED, f"worker error: {type(e).__name__}",
                      error={"stage": job.get("phase"), "rc": None, "message": tb[-600:], "log": job.get("log")})
        return True

    def serve(self, once: bool = False) -> int:
        """Run until stopped (SIGTERM / SIGINT: the running phase is stopped and queued again); once: until
        nothing is runnable (tests, `worker.py serve --once`)."""
        def stop(signum, frame):
            self.stopping = True
            self.kill()
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        self.log(f"worker started (pid {os.getpid()}{', matches ' + self.prefix + '*' if self.prefix else ''})")
        self.recover()
        while not self.stopping:
            if not self.tick():
                if once:
                    break
                time.sleep(IDLE_S)
        self.log("worker stopped")
        return 0

