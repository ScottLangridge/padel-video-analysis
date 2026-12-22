"""Phone push for job state changes (docs/WORKER.md "Notifications"): Pushover, with the credentials the
host's `ntfy` CLI uses (~/.config/ntfy/ntfy.yml, mounted read-only into the worker; never copied into
the repo). One message per state change into needs_you (or a new set of reasons), waiting_credits, done
or failed (due(): no repeat while nothing new happened).

Off with PADEL_NOTIFY=0 (tests set it); the message text is built by message() alone (tested).

Standard library only (a tiny reader for the two keys of ntfy.yml, urllib for the POST).
"""
from __future__ import annotations

import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .contract import DONE, FAILED, NEEDS_YOU, WAITING_CREDITS

NOTIFY_STATES = (NEEDS_YOU, WAITING_CREDITS, DONE, FAILED)
PUSHOVER_URL = "https://api.pushover.net/1/messages.json"
# ntfy's own Pushover application token: ntfy uses it when ntfy.yml names none (ntfy/backends/pushover.py,
# public in ntfy's source; not a credential of ours). ntfy.yml `pushover.api_token` or $PUSHOVER_API_TOKEN win.
NTFY_DEFAULT_APP_TOKEN = "aUnsraBiEZVsmrG89AZp47K3S2dX2a"
APP_URL = "http://homeserver:3000"      # $PADEL_APP_URL overrides it


def enabled() -> bool:
    return os.environ.get("PADEL_NOTIFY", "1").strip().lower() not in ("0", "off", "false", "no", "")


def due(job: dict) -> bool:
    """Is a message due? job["notified"] is the last one sent ({"state", "needs"}; the runner clears it when
    the job runs again). Due on entering a notified state, and in needs_you also when a reason is new (not
    when one was dealt with and others remain: one confirmation must not ping again)."""
    if job["state"] not in NOTIFY_STATES:
        return False
    last = job.get("notified") or {}
    if last.get("state") != job["state"]:
        return True
    return job["state"] == NEEDS_YOU and not {n["id"] for n in job.get("needs") or []} <= set(last.get("needs") or [])


def link(m: str) -> str:
    return f"{os.environ.get('PADEL_APP_URL', APP_URL).rstrip('/')}/?match={urllib.parse.quote(m)}&view=pipeline"


def message(job: dict) -> dict | None:
    """{"title", "message", "url", "url_title", "priority"} for the job's current state, or None."""
    m, st = job["match"], job["state"]
    if st not in NOTIFY_STATES:
        return None
    title = job.get("title") or m
    if st == NEEDS_YOU:
        lines = []
        for n in job.get("needs") or []:
            est = n.get("estimate") or {}
            extra = (f" ({est['calls']} calls, ~{est['input_tokens'] / 1e6:.1f}M tokens)"
                     if est.get("calls") is not None and est.get("input_tokens") is not None else "")
            if n.get("proposal"):
                extra = f" (AI score: {'ok' if n['proposal'].get('ok') else 'check it closely'})"
            lines.append(f"- {n['text']}{extra}")
        head, body, prio = f"{title}: needs you", "\n".join(lines), 0
    elif st == WAITING_CREDITS:
        head, body, prio = f"{title}: waiting for Astra credits", f"Resumes by itself at {job.get('wait_until')}.", -1
    elif st == DONE:
        head, body, prio = f"{title}: done", "Every stage has run.", 0
    else:
        e = job.get("error") or {}
        head = f"{title}: failed at {e.get('stage', job.get('phase'))}"
        body, prio = (e.get("message") or "")[-500:] + (f"\nLog: {e['log']}" if e.get("log") else ""), 0
    return {"title": head[:250], "message": body[:1000] or head, "url": link(m), "url_title": "Open the Pipeline tab",
            "priority": prio}


def credentials(path: Path | None = None) -> tuple[str | None, str]:
    """(user key, app token) from ntfy.yml's `pushover:` block ($NTFY_CONFIG or ~/.config/ntfy/ntfy.yml)."""
    p = path or Path(os.environ.get("NTFY_CONFIG") or Path.home() / ".config" / "ntfy" / "ntfy.yml")
    try:
        text = p.read_text()
    except OSError:
        return None, NTFY_DEFAULT_APP_TOKEN
    block = re.search(r"^pushover:\s*\n((?:[ \t]+.*\n?)*)", text, re.M)
    keys = dict(re.findall(r"^\s+(\w+):\s*['\"]?([^'\"\s#]+)", block.group(1), re.M)) if block else {}
    token = keys.get("api_token") or os.environ.get("PUSHOVER_API_TOKEN") or NTFY_DEFAULT_APP_TOKEN
    return keys.get("user_key"), token


def send(msg: dict, log=print) -> str:
    """POST one message; returns "sent", "disabled" or why it was not sent (never raises)."""
    if not enabled():
        return "disabled"
    user, token = credentials()
    if not user:
        log("notify: no pushover user_key in ntfy.yml: not sent")
        return "no credentials"
    data = urllib.parse.urlencode({"token": token, "user": user, **msg}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(PUSHOVER_URL, data=data), timeout=15) as r:
            return "sent" if r.status == 200 else f"HTTP {r.status}"
    except (urllib.error.URLError, OSError) as e:
        log(f"notify: not sent ({e})")
        return f"error: {e}"


def maybe_notify(job: dict, log=print) -> bool:
    """Send the job's message when due(); True when the job record changed (job["notified"]: save it)."""
    if not due(job):
        return False
    msg = message(job)
    result = send(msg, log)
    log(f"notify {job['match']}: {msg['title']} ({result})")
    job["notified"] = {"state": job["state"], "needs": sorted(n["id"] for n in job.get("needs") or [])}
    return True
