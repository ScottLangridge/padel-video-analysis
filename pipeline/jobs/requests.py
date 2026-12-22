"""Request files: how anyone (the web app, `worker.py submit`, a person) asks the worker for something.

A request is one JSON file in work/_queue/requests/ named <UTC time>-<random>-<kind>.json, written
atomically (jsonio: a dot-named temp file, then a rename), so the worker never reads half a request.
The worker takes them in name order (= submission order), acts, appends the outcome to
work/_queue/requests.jsonl and deletes the file. docs/WORKER.md "Requests" has the fields.

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import secrets
from pathlib import Path

import jsonio
from orchestrator.new_match import MATCH_ID

from .contract import CONFIRM_ITEMS, KINDS, request_log, requests_dir

STAGE_NAME = re.compile(r"^[a-z0-9_]{1,40}$")      # as src/lib/queue.js


def submit(kind: str, *, by: str = "cli", **fields) -> Path:
    """Write a request (any client). Raises ValueError for an invalid one (nothing written)."""
    req = {"kind": kind, **{k: v for k, v in fields.items() if v is not None}, "by": by,
           "at": dt.datetime.now().isoformat(timespec="seconds")}
    err = validate(req)
    if err:
        raise ValueError(err)
    d = requests_dir()
    d.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    p = d / f"{stamp}-{secrets.token_hex(3)}-{kind}.json"
    jsonio.write_json(p, req, indent=1)
    return p


def validate(req) -> str | None:
    """None when `req` is a well-formed request, else what is wrong. The same checks as the web's
    src/lib/queue.js validateRequest (types, MATCH_ID), so nothing malformed reaches the worker's handlers."""
    if not isinstance(req, dict) or req.get("kind") not in KINDS:
        return f"unknown request kind {req.get('kind') if isinstance(req, dict) else req!r}; kinds: {', '.join(KINDS)}"
    missing = [f for f in KINDS[req["kind"]] if not req.get(f)]
    if missing:
        return f"{req['kind']}: missing {', '.join(missing)}"
    for k in ("match", "match_id"):
        if k in req and not (isinstance(req[k], str) and MATCH_ID.match(req[k])):
            return f"bad {k} (must match {MATCH_ID.pattern})"
    for k, limit in (("video", 4096), ("title", 200), ("by", 200)):
        if k in req and not (isinstance(req[k], str) and len(req[k]) <= limit):
            return f"{k} must be a string of at most {limit} characters"
    if "stage" in req and not (isinstance(req["stage"], str) and STAGE_NAME.match(req["stage"])):
        return "retry: bad stage name"
    if req["kind"] == "confirm":
        items = req["items"]
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items) or not set(items) <= set(CONFIRM_ITEMS):
            return f"confirm: items must be a list of {', '.join(CONFIRM_ITEMS)}"
    if req["kind"] == "approve":
        for k in ("calls", "input_tokens"):
            if k in req and (not isinstance(req[k], int) or isinstance(req[k], bool) or req[k] < 0):
                return f"approve: {k} must be a whole number >= 0"
    if "astra" in req and not isinstance(req["astra"], bool):
        return "astra must be true or false"
    return None


def pending() -> list[tuple[Path, dict | None]]:
    """(path, request or None when unreadable), oldest first; temp files (dot names) are not requests."""
    if not requests_dir().is_dir():
        return []
    out = []
    for p in sorted(requests_dir().glob("*.json")):
        if p.name.startswith("."):
            continue
        try:
            out.append((p, json.loads(p.read_text())))
        except (OSError, ValueError):
            out.append((p, None))
    return out


def finish(p: Path, req: dict | None, error: str | None) -> None:
    """Log the outcome of a taken request and delete its file (the worker)."""
    line = {"request": p.name, "req": req, "ok": error is None, "error": error,
            "at": dt.datetime.now().isoformat(timespec="seconds")}
    request_log().parent.mkdir(parents=True, exist_ok=True)
    with open(request_log(), "a") as f:
        f.write(json.dumps(line) + "\n")
    p.unlink(missing_ok=True)
