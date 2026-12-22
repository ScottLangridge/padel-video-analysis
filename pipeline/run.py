#!/usr/bin/env python3
"""Pipeline orchestrator. docs/PIPELINE.md ("Process a new match") is the guide.

  python3 pipeline/run.py new --video /path/match.mp4 [--match-id ID] [--title T] [--resume]
        probe the video, write data/<id>/match_config.json, make the proxies and the calibration
        stills, try to reuse an earlier match's calibration (same camera), print the next steps.
        --resume (the worker): finish an interrupted `new` of the same video, keeping its match_config
  python3 pipeline/run.py calibrate --match ID
        clicked landmarks (web/calibrate.html) or a same-camera match -> guides -> calibrate.py
  python3 pipeline/run.py all --match ID [--no-astra | --yes-astra | --use-approval] [--dry-run]
        every stage that is missing or stale, in order. Before any Astra stage: a cost estimate
        and --yes-astra or an interactive yes. --no-astra runs everything that needs no Astra
        (rallies from the local in-play score; no shots, servers or winners). --use-approval (the
        worker, docs/WORKER.md): the stored approval work/<m>/astra_approval.json must cover the
        calls, else exit 5 before any call
  python3 pipeline/run.py status --match ID [--json]     per-stage state; --json without --match: all
  python3 pipeline/run.py accept --match ID --stage S [--stage S ...]
        record the current fingerprints of the named stages with outputs: their outputs count as
        made from their current inputs. Only with evidence (docs/PIPELINE.md "Fingerprints")
  python3 pipeline/run.py [--match ID] [--stage S ...] [--status] [--dry-run]
        the old interface: stale local stages (never Astra), or the named stages (always rerun)

Caching: a stage is `missing` when an output does not exist, `stale` when the content of an input
differs from the fingerprint recorded when the stage last completed (work/<m>/stage_state.json;
without one, the old rule: an input is newer than its oldest output). Local stages rerun when
stale; Astra stages only run when their output is missing or incomplete (a stale Astra stage is
reported, never re-paid implicitly: name it with --stage). A stage's inputs are the data its code reads plus its code (its scripts and every
pipeline/ module they import, derived); calibrate, players and the Astra stages leave their code
out on purpose (orchestrator/stage_table.py says why): rerun them on purpose with --stage.
The code is in pipeline/orchestrator/ (one module per responsibility; its __init__ lists them); this
file is the CLI. Standard library only (the stages run in $PYTHON or .venv/bin/python).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artefacts import ROOT  # noqa: E402  (the repo root, one definition)
import config as C  # noqa: E402
import match_cli  # noqa: E402
from orchestrator.common import rel  # noqa: E402
from orchestrator.execute import MODE_ALL, MODE_LEGACY, MODE_NO_ASTRA, execute  # noqa: E402
from orchestrator.local_stages import run_calibrate  # noqa: E402
from orchestrator.new_match import cmd_new  # noqa: E402
from orchestrator.report import cmd_status  # noqa: E402
from orchestrator.stage_table import stages  # noqa: E402
from orchestrator.staleness import accept  # noqa: E402


# ============================================================================ CLI
def known_match(a: argparse.Namespace, ap: argparse.ArgumentParser) -> str:
    """The match of `a`, which must have a match_config.json; every --stage must name a stage."""
    m = match_cli.match_arg(a)
    if not C.config_path(m).exists():
        raise SystemExit(f"no {rel(C.config_path(m))}: run `run.py new --video ...` first")
    names = [s["name"] for s in stages(m)]
    for s in a.stage or []:
        if s not in names:
            ap.error(f"unknown stage {s!r}; stages: {', '.join(names)}")
    return m


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(line_buffering=True)     # keep our lines in order with the children's output
    sub = argv[0] if argv and argv[0] in ("new", "all", "status", "calibrate", "accept") else None
    ap = argparse.ArgumentParser(prog=f"run.py {sub or ''}".strip(), description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    if sub:
        argv = argv[1:]
    if sub == "new":
        ap.add_argument("--video", required=True)
        ap.add_argument("--match-id")
        ap.add_argument("--title")
        ap.add_argument("--force", action="store_true", help="rewrite an existing match_config.json")
        ap.add_argument("--no-proxy", action="store_true", help="leave the proxies to `all`")
        ap.add_argument("--resume", action="store_true",
                        help="the match_config exists for this same video (an interrupted `new`): keep it, finish the rest")
        return cmd_new(ap.parse_args(argv))
    match_cli.add_match_arg(ap)
    if sub == "status":
        ap.add_argument("--json", action="store_true", help="machine-readable (GET /api/status)")
        return cmd_status(ap.parse_args(argv))
    if sub == "accept":
        ap.add_argument("--stage", action="append", required=True,
                        help="accept this stage (repeatable; required: docs/PIPELINE.md \"Fingerprints\" says which "
                             "stages a golden pass vouches for)")
        a = ap.parse_args(argv)
        m = known_match(a, ap)
        return accept(m, [st for st in stages(m) if st["name"] in a.stage])
    ap.add_argument("--dry-run", action="store_true", help="print the commands only")
    if sub == "calibrate":
        a = ap.parse_args(argv)
        os.chdir(ROOT)
        return run_calibrate(match_cli.match_arg(a), a.dry_run)
    ap.add_argument("--stage", action="append", help="run this stage (repeatable); always reruns it")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--yes-astra", action="store_true", help="spend Astra credits without asking")
    if sub == "all":
        g.add_argument("--no-astra", action="store_true", help="skip every Astra stage and what needs it")
        g.add_argument("--use-approval", action="store_true",
                       help="unattended: spend only within work/<m>/astra_approval.json, else exit 5 (docs/WORKER.md)")
    else:
        ap.add_argument("--status", action="store_true", help="only report stage freshness")
    a = ap.parse_args(argv)
    m = known_match(a, ap)
    if not sub and a.status:
        a.json = False
        return cmd_status(a)
    mode = MODE_LEGACY if not sub else (MODE_NO_ASTRA if a.no_astra else MODE_ALL)
    kinds = {s["name"]: s["kind"] for s in stages(m)}
    if mode == MODE_NO_ASTRA and any(kinds[s] != "local" for s in a.stage or []):
        ap.error("--no-astra with an Astra stage in --stage: drop one of them")
    return execute(m, a.stage, mode, a.dry_run, a.yes_astra, getattr(a, "use_approval", False))


if __name__ == "__main__":
    sys.exit(main())
