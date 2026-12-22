"""A stored, per-match approval of Astra spending, for unattended runs (`run.py all --use-approval`, which
the worker uses; docs/WORKER.md "Astra approval"). A person's interactive "y" and `--yes-astra` are
unchanged and never read it.

work/<m>/astra_approval.json, written only by the worker (an `approve` request: pipeline/jobs/), read here:

  {"calls": 60, "input_tokens": 3300000,         what the person approved (upper bounds)
   "estimate": {...},                             the estimate shown when they approved (astra_cost.estimate)
   "usage_at_approval": {"calls": 3, "input_tokens": 150000},   astra_cost.paid_usage then
   "approved_at": "2026-12-22T10:00:00", "by": "web"}

The budget left = approved minus what was paid since (astra_cost.paid_usage now minus usage_at_approval:
every paid attempt counts, a cached answer and a failed attempt that left only its attempts.json entry
alike, so a resumed or retried run never spends past the approval). A stage or a run whose
estimate does not fit makes `run.py all --use-approval` stop with NEEDS_APPROVAL (no call made); without
a file it stops the same way. Never run Astra unattended without one.

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import artefacts
import jsonio

from .astra_cost import fmt_tokens, paid_usage

FILE = "astra_approval.json"
NEEDS_APPROVAL = 5          # run.py's exit code: Astra work is due and no approval covers it


def path(m: str) -> Path:
    return artefacts.work_dir(m) / FILE


def load(m: str) -> dict | None:
    try:
        a = json.loads(path(m).read_text())
    except (OSError, ValueError):
        return None
    ok = isinstance(a, dict) and all(isinstance(a.get(k), int) and a[k] >= 0 for k in ("calls", "input_tokens"))
    return a if ok else None


def save(m: str, calls: int, input_tokens: int, estimate: dict | None, by: str) -> dict:
    """Record an approval (replaces any earlier one: the budget restarts from today's usage). The worker
    is the only caller."""
    u = paid_usage(m)
    a = {"_doc": "written by the worker only (pipeline/jobs; orchestrator/astra_approval.py)",
         "calls": int(calls), "input_tokens": int(input_tokens), "estimate": estimate,
         "usage_at_approval": {"calls": u["calls"], "input_tokens": u["input_tokens"]},
         "approved_at": dt.datetime.now().isoformat(timespec="seconds"), "by": by}
    path(m).parent.mkdir(parents=True, exist_ok=True)
    jsonio.write_json(path(m), a, indent=1)
    return a


def drop(m: str) -> bool:
    """Forget the approval (the worker, when the job is done or cancelled: every run asks again, Scott
    2026-12-22). True when there was one."""
    try:
        path(m).unlink()
        return True
    except FileNotFoundError:
        return False


def remaining(m: str, appr: dict, usage: dict | None = None) -> dict:
    """Calls and input tokens still approved (never below 0)."""
    u = usage if usage is not None else paid_usage(m)
    at = appr.get("usage_at_approval") or {}
    return {k: max(0, appr[k] - (u[k] - int(at.get(k, 0)))) for k in ("calls", "input_tokens")}


def check(m: str, calls: int, input_tokens: int) -> tuple[bool, str]:
    """Does the stored approval cover `calls` more calls of ~`input_tokens`? (ok, why)."""
    appr = load(m)
    if appr is None:
        return False, f"no Astra approval for {m} ({artefacts.work_dir(m).name}/{FILE})"
    left = remaining(m, appr)
    if calls <= left["calls"] and input_tokens <= left["input_tokens"]:
        return True, (f"within the approval of {appr.get('approved_at')}: {calls} of {left['calls']} calls, "
                      f"~{fmt_tokens(input_tokens)} of {fmt_tokens(left['input_tokens'])} input tokens left")
    return False, (f"needs {calls} calls / ~{fmt_tokens(input_tokens)} input tokens, the approval of "
                   f"{appr.get('approved_at')} has {left['calls']} calls / {fmt_tokens(left['input_tokens'])} left")
