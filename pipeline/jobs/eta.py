"""Stage % and ETA for the running job (docs/WORKER.md "Progress").

Rates: seconds of wall time per second of source video, per stage, on THIS machine:
work/_queue/rates.json (the worker only), {"stages": {stage: [last RATE_KEEP rates]}}. A stage run that
finished (exit 0) and took at least MIN_WALL_S adds its rate (a resumed run that found most of its
work cached adds a low one: the median of the last few keeps that in check). Until a stage has one,
SEED_RATES applies: the bench numbers (meta/ENVIRONMENT.md, LOGBOOK 2026-12-19 Docker: ~2.3 h for a
90 min match on homeserver, of which players ~1.6 h and ball ~2-4 h on court7).

ETA of the running stage: from its progress file (pipeline/progress.py) when the stage has advanced
since it started (remaining work at the rate seen so far), else the stage rate x video length minus
the time already spent (never below 0: then unknown, None).

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
import statistics

import jsonio
import progress

from .contract import rates_file

RATE_KEEP = 5
MIN_WALL_S = 60.0
# s of wall per s of video; fixed-cost stages as a small rate. The Astra stages: ~4 min per call
# (meta/ASTRA.md), about one call per 2.6 min of play: ~1.5 s per video s.
SEED_RATES = {"proxy": 0.8, "calibrate": 0.02, "activity": 0.06, "astra_overview": 0.1, "players": 1.1,
              "rallies_local": 0.005, "astra_annotate": 1.5, "astra_merge": 0.005, "ball": 2.0, "shots": 1.0,
              "astra_endings": 0.9, "fuse": 0.005, "new": 0.85}


def load_rates() -> dict:
    try:
        r = json.loads(rates_file().read_text()).get("stages")
    except (OSError, ValueError, AttributeError):
        return {}
    return r if isinstance(r, dict) else {}


def rate(stage: str, rates: dict | None = None) -> float | None:
    seen = (rates if rates is not None else load_rates()).get(stage) or []
    return statistics.median(seen) if seen else SEED_RATES.get(stage)


def record_runs(run: dict | None, video_s: float | None) -> None:
    """Add the rates of the stages that completed in a run record (orchestrator/run_record.py)."""
    if not run or not video_s:
        return
    rates = load_rates()
    added = False
    for s in run.get("stages") or []:
        try:
            wall = (dt.datetime.fromisoformat(s["ended_at"]) - dt.datetime.fromisoformat(s["started_at"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            continue
        if s.get("rc") == 0 and wall >= MIN_WALL_S:
            rates[s["stage"]] = (rates.get(s["stage"]) or [])[-(RATE_KEEP - 1):] + [round(wall / video_s, 4)]
            added = True
    if added:
        rates_file().parent.mkdir(parents=True, exist_ok=True)
        jsonio.write_json(rates_file(), {"_doc": "written by the worker only (pipeline/jobs/eta.py): s wall per s "
                                                 "of video, last runs per stage", "stages": rates}, indent=1)


class StageClock:
    """The first progress seen in one stage run, for the rate of advance (in memory, the worker's)."""

    def __init__(self):
        self.key, self.first = None, None

    def observe(self, key, done: float, t: float) -> tuple[float, float]:
        if key != self.key:
            self.key, self.first = key, (done, t)
        return self.first


def live(m: str, stage: str | None, stage_started_at: str | None, video_s: float | None,
         clock: StageClock, now: dt.datetime | None = None) -> dict:
    """{"stage", "stage_started_at", "percent", "done", "total", "unit", "eta_s"} for the running stage."""
    now = now or dt.datetime.now()
    out = {"stage": stage, "stage_started_at": stage_started_at, "percent": None, "done": None, "total": None,
           "unit": None, "eta_s": None, "updated_at": now.isoformat(timespec="seconds")}
    if not stage:
        return out
    started = dt.datetime.fromisoformat(stage_started_at) if stage_started_at else now
    elapsed = max(0.0, (now - started).total_seconds())
    p = progress.read(m, "proxy" if stage == "new" else stage)
    if p and p.get("updated_at", "") >= started.isoformat(timespec="seconds"):
        done, total = float(p["done"]), float(p["total"])
        out.update(percent=round(100 * min(done, total) / total, 1), done=done, total=total, unit=p.get("unit"))
        d0, t0 = clock.observe((stage, stage_started_at), done, now.timestamp())
        # at 100 % a stage may still work after its counted part (players: tracking after the detection
        # chunks): then the rate-based estimate below, not 0
        if d0 < done < total and now.timestamp() > t0:
            out["eta_s"] = round((total - done) / ((done - d0) / (now.timestamp() - t0)))
            return out
    r = rate(stage)
    if r and video_s:
        left = r * video_s - elapsed
        out["eta_s"] = round(left) if left > 0 else None
    return out
