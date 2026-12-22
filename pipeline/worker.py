#!/usr/bin/env python3
"""The unattended pipeline worker and its requests. docs/WORKER.md is the contract and the ops guide.

  python3 pipeline/worker.py serve [--once]
        the long-running worker (compose service `worker`): takes requests from work/_queue/requests/,
        runs one match phase at a time through run.py, writes work/<m>/job.json, notifies the phone.
        --once: stop when nothing is runnable
  python3 pipeline/worker.py submit new --video FILE [--match-id ID] [--title T] [--no-astra]
  python3 pipeline/worker.py submit run --match ID [--no-astra | --astra]
  python3 pipeline/worker.py submit approve --match ID [--calls N] [--input-tokens N]
        approve Astra spending for the match (default: the estimate in its job's needs-you item)
  python3 pipeline/worker.py submit confirm --match ID --item players [--item facts]
  python3 pipeline/worker.py submit retry --match ID [--stage S]
  python3 pipeline/worker.py submit cancel --match ID
  python3 pipeline/worker.py status [--match ID] [--json]
        the job records (and the worker's heartbeat)

Requests are files: anyone may write one (the web app does); the worker acts on them in order.
The code is the pipeline/jobs/ package; this file is the CLI. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jobs import requests, state  # noqa: E402
from jobs.contract import CONFIRM_ITEMS, KINDS, worker_file  # noqa: E402
from jobs.runner import Worker  # noqa: E402


def cmd_submit(a) -> int:
    fields = {"match": a.match, "video": a.video, "match_id": a.match_id, "title": a.title, "stage": a.stage,
              "calls": a.calls, "input_tokens": a.input_tokens, "items": a.item, "astra": a.astra}
    try:
        p = requests.submit(a.kind, by="cli", **fields)
    except ValueError as e:
        raise SystemExit(f"submit: {e}") from None
    print(f"request written: {p}")
    return 0


def cmd_status(a) -> int:
    jobs = [state.load(a.match)] if a.match else state.all_jobs()
    jobs = [j for j in jobs if j]
    try:
        hb = json.loads(worker_file().read_text())
    except (OSError, ValueError):
        hb = None
    if a.json:
        print(json.dumps({"worker": hb, "jobs": jobs}, indent=1))
        return 0
    print(f"worker: {'pid ' + str(hb['pid']) + ', heartbeat ' + hb['heartbeat_at'] if hb else 'no heartbeat file'}")
    for j in jobs:
        live = j.get("live") or {}
        pct = f" {live['percent']:.0f}%" if live.get("percent") is not None else ""
        eta = f" eta {live['eta_s'] / 60:.0f} min" if live.get("eta_s") else ""
        print(f"  {j['match']:28} {j['state']:16} {j['phase']:6} {live.get('stage') or ''}{pct}{eta}")
        for n in j.get("needs") or []:
            print(f"      needs you: {n['text']}")
        if j.get("error"):
            print(f"      error at {j['error']['stage']} (exit {j['error']['rc']}): log {j['error']['log']}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="worker.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the worker")
    s.add_argument("--once", action="store_true", help="stop when nothing is runnable")
    q = sub.add_parser("submit", help="write a request")
    q.add_argument("kind", choices=list(KINDS))
    q.add_argument("--match")
    q.add_argument("--video")
    q.add_argument("--match-id")
    q.add_argument("--title")
    q.add_argument("--stage")
    q.add_argument("--calls", type=int)
    q.add_argument("--input-tokens", type=int)
    q.add_argument("--item", action="append", choices=list(CONFIRM_ITEMS))
    g = q.add_mutually_exclusive_group()
    g.add_argument("--no-astra", dest="astra", action="store_false", default=None, help="free stages only")
    g.add_argument("--astra", dest="astra", action="store_true", default=None)
    t = sub.add_parser("status", help="the job records")
    t.add_argument("--match")
    t.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        return Worker().serve(once=a.once)
    return cmd_submit(a) if a.cmd == "submit" else cmd_status(a)


if __name__ == "__main__":
    sys.exit(main())
